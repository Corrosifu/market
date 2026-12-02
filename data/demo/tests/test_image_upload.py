import hashlib
import hmac
import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from data.demo.errors import DatasetError
from data.demo.image_package import ImageFile, ImagePackage
from data.demo.image_upload import upload_images

USER = "test-user"
SIGNING_FIXTURE = "local fixture"
BUCKET = "/product-images"


@pytest.fixture
def package(tmp_path: Path) -> ImagePackage:
    image = tmp_path / "toy.webp"
    image.write_bytes(b"synthetic image")
    return ImagePackage({"toy": ImageFile(image, hashlib.sha256(image.read_bytes()).hexdigest())}, {}, b"[]")


class FakeS3(ThreadingHTTPServer):
    exists = False
    refuse_auth = False
    refuse_object = ""
    drop_path = ""
    policy: dict | None = None

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.objects: dict[str, tuple[bytes, str, str]] = {}
        self.puts: list[str] = []
        self.policy_puts = 0


class Handler(BaseHTTPRequestHandler):
    server: FakeS3

    def authorized(self, body: bytes) -> bool:
        if self.server.refuse_auth:
            return False
        digest = hashlib.sha256(body).hexdigest()
        date = self.headers["x-amz-date"]
        scope = f"{date[:8]}/us-east-1/s3/aws4_request"
        names = ["host", "x-amz-content-sha256", "x-amz-date"]
        if self.command == "PUT" and self.path != BUCKET:
            names.insert(0, "content-type")
            if self.path != BUCKET + "?policy":
                names.append("x-amz-meta-sha256")
        headers = "".join(f"{name}:{self.headers[name]}\n" for name in names)
        path, _, query = self.path.partition("?")
        headers_list = ";".join(names)
        canonical = "\n".join((self.command, path, "policy=" if query else "", headers, headers_list, digest))
        to_sign = "\n".join(("AWS4-HMAC-SHA256", date, scope, hashlib.sha256(canonical.encode()).hexdigest()))
        key = ("AWS4" + SIGNING_FIXTURE).encode()
        for value in (date[:8], "us-east-1", "s3", "aws4_request"):
            key = hmac.new(key, value.encode(), "sha256").digest()
        signature = hmac.new(key, to_sign.encode(), "sha256").hexdigest()
        expected = f"AWS4-HMAC-SHA256 Credential={USER}/{scope},SignedHeaders={headers_list},Signature={signature}"
        return (
            self.headers["Host"] == f"127.0.0.1:{self.server.server_port}"
            and self.headers["x-amz-content-sha256"] == digest
            and self.headers["Authorization"] == expected
        )

    def reply(self, status: int, digest: str | None = None) -> None:
        self.send_response(status)
        if digest:
            self.send_header("x-amz-meta-sha256", digest)
        self.end_headers()

    def do_HEAD(self) -> None:
        if not self.authorized(b""):
            self.reply(403)
        elif self.path == BUCKET:
            self.reply(200 if self.server.exists else 404)
        elif self.path in self.server.objects:
            self.reply(200, self.server.objects[self.path][2])
        else:
            self.reply(404)

    def do_PUT(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if not self.authorized(body):
            self.reply(403)
        elif self.path == self.server.drop_path:
            self.close_connection = True
        elif self.path == BUCKET:
            self.server.exists = True
            self.server.puts.append(self.path)
            self.reply(200)
        elif self.path == self.server.refuse_object:
            self.reply(500)
        elif self.path == BUCKET + "?policy":
            self.server.policy = json.loads(body)
            self.server.policy_puts += 1
            self.reply(204)
        else:
            self.server.objects[self.path] = (body, self.headers["Content-Type"], self.headers["x-amz-meta-sha256"])
            self.server.puts.append(self.path)
            self.reply(200)


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeS3]:
    with FakeS3() as server:
        monkeypatch.setenv("MARKET_IMAGES_MINIO_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("MINIO_ROOT_USER", USER)
        monkeypatch.setenv("MINIO_ROOT_PASSWORD", SIGNING_FIXTURE)
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def test_upload_authenticates_limits_policy_and_reuses_identical_objects(s3, package, monkeypatch, tmp_path):
    missing_settings = tmp_path / "unused"
    assert upload_images(package, missing_settings) == (2, 0, 0)
    assert s3.puts == [BUCKET, BUCKET + "/toy.webp", BUCKET + "/credits.json"]
    assert s3.policy == {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"AWS": ["*"]}, "Action": ["s3:GetObject"],
         "Resource": ["arn:aws:s3:::product-images/*"]},
    ]}
    assert s3.policy_puts == 1
    assert s3.objects[BUCKET + "/toy.webp"] == (b"synthetic image", "image/webp", package.files["toy"].sha256)
    assert s3.objects[BUCKET + "/credits.json"][:2] == (b"[]", "application/json")
    defaults = tmp_path / "defaults"
    defaults.write_text(f"MINIO_ROOT_USER=ignored\nMINIO_ROOT_PASSWORD='{SIGNING_FIXTURE}'\n", encoding="utf-8")
    monkeypatch.delenv("MINIO_ROOT_PASSWORD")
    assert upload_images(package, defaults) == (0, 2, 0)
    s3.objects[BUCKET + "/toy.webp"] = (b"old", "image/webp", hashlib.sha256(b"old").hexdigest())
    assert upload_images(package, defaults) == (1, 1, 0)
    assert s3.puts.count(BUCKET + "/toy.webp") == 2


def test_initial_connection_refusal_skips_upload_without_reading_configuration(
    monkeypatch, package, tmp_path,
):
    with FakeS3() as server:
        # Réserver un port avec un serveur, puis fermer sa socket avant la tentative du client.
        port = server.server_port
    monkeypatch.setenv("MARKET_IMAGES_MINIO_URL", f"http://127.0.0.1:{port}")
    assert upload_images(package, tmp_path) == (0, 0, 2)


@pytest.mark.parametrize("failure", ["auth", "http", "connection"])
def test_upload_errors_are_explicit_and_partial_uploads_can_resume(s3, package, tmp_path, failure):
    if failure == "auth":
        s3.refuse_auth = True
        with pytest.raises(DatasetError, match="HTTP 403"):
            upload_images(package, tmp_path / "unused")
        assert not s3.puts
    else:
        if failure == "http":
            s3.refuse_object = BUCKET + "/credits.json"
        else:
            s3.drop_path = BUCKET + "/credits.json"
        with pytest.raises(DatasetError, match="MinIO"):
            upload_images(package, tmp_path / "unused")
        assert s3.puts == [BUCKET, BUCKET + "/toy.webp"]
        assert s3.policy is None
        s3.refuse_object = s3.drop_path = ""
        assert upload_images(package, tmp_path / "unused") == (1, 1, 0)
