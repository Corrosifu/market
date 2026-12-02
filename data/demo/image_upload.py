"""Publication des photos dans le compartiment public, réservé à la lecture par objet."""
import hashlib
import json
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException, HTTPMessage
from pathlib import Path
from urllib.parse import urlsplit

from data.demo.errors import DatasetError
from data.demo.image_package import ImagePackage
from data.demo.local_settings import local_settings
from data.demo.s3 import sign_request

BUCKET = "/product-images"
POLICY = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"AWS": ["*"]},
        "Action": ["s3:GetObject"],
        "Resource": ["arn:aws:s3:::product-images/*"],
    }],
}


def _endpoint() -> str:
    value = os.getenv("MARKET_IMAGES_MINIO_URL", "http://127.0.0.1:9000")
    message = "MARKET_IMAGES_MINIO_URL doit désigner MinIO en HTTP sur la boucle locale."
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise DatasetError(message) from None
    if (
        url.scheme != "http" or port == 0 or url.path not in {"", "/"} or url.query or url.fragment
        or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?", url.netloc.lower())
    ):
        raise DatasetError(message)
    return url.netloc


class _S3:
    def __init__(self, connection: HTTPConnection, host: str, access: str, secret: str) -> None:
        self.connection = connection
        self.host = host
        self.access = access
        self.secret = secret

    def request(
        self, method: str, path: str, expected: set[int], *, body: bytes = b"",
        content_type: str | None = None, digest: str | None = None, policy: bool = False,
    ) -> tuple[int, HTTPMessage]:
        headers = {"Host": self.host}
        if content_type is not None:
            headers["Content-Type"] = content_type
        if digest is not None:
            headers["x-amz-meta-sha256"] = digest
        target, headers = sign_request(
            method, path, query=(("policy", ""),) if policy else (), headers=headers, body=body,
            access_key=self.access, secret_key=self.secret, now=datetime.now(UTC),
        )
        self.connection.request(method, target, body=body if method == "PUT" else None, headers=headers)
        with self.connection.getresponse() as response:
            if response.status not in expected:
                raise DatasetError(f"MinIO : {method} {target} refusé (HTTP {response.status})")
            response.read()
            return response.status, response.headers

    def upload(self, path: str, content_type: str, digest: str, payload: Callable[[], bytes]) -> bool:
        status, headers = self.request("HEAD", path, {200, 404})
        if status == 200 and headers.get("x-amz-meta-sha256") == digest:
            return False
        self.request("PUT", path, {200}, content_type=content_type, digest=digest, body=payload())
        return True

    def publish(self, package: ImagePackage) -> tuple[int, int, int]:
        status, _ = self.request("HEAD", BUCKET, {200, 404})
        if status == 404:
            self.request("PUT", BUCKET, {200})
        sent = sum(
            self.upload(f"{BUCKET}/{key}.webp", "image/webp", file.sha256, file.payload)
            for key, file in package.files.items()
        )
        sent += self.upload(
            f"{BUCKET}/credits.json", "application/json", hashlib.sha256(package.credits).hexdigest(),
            lambda: package.credits,
        )
        self.request("PUT", BUCKET, {204}, body=json.dumps(POLICY).encode(),
                     content_type="application/json", policy=True)
        return sent, len(package.files) + 1 - sent, 0


def upload_images(package: ImagePackage, dotenv: Path) -> tuple[int, int, int]:
    host = _endpoint()
    connection = HTTPConnection(host, timeout=5)
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            print("Images : MinIO injoignable, envoi ignoré.")
            return 0, 0, len(package.files) + 1
        settings = local_settings(("MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD"), dotenv)
        access = settings.get("MINIO_ROOT_USER") or "minio-local"
        secret = settings.get("MINIO_ROOT_PASSWORD")
        if not secret:
            raise DatasetError("MinIO : renseignez MINIO_ROOT_PASSWORD.")
        return _S3(connection, host, access, secret).publish(package)
    except DatasetError:
        raise
    except (OSError, HTTPException, ValueError):
        # Les erreurs HTTP de bas niveau peuvent inclure des valeurs d'en-tête.
        raise DatasetError("MinIO : envoi interrompu ou configuration invalide.") from None
    finally:
        connection.close()
