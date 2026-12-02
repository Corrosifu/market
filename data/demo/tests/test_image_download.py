import re
from email.message import Message
from io import BytesIO
from urllib.error import URLError
from urllib.request import HTTPSHandler
from urllib.response import addinfourl

import pytest

from data.demo.fetch import IntegrityError
from data.demo.image_package import prepare_images

URL = "https://example.invalid/images.zip"
ENTRY = {"url": URL, "sha256": "0" * 64}


def response(url, status, body, location=None):
    headers = Message()
    if location:
        headers["Location"] = location
    result = addinfourl(body, headers, url, status)
    result.msg = "test response"
    return result


@pytest.mark.parametrize(("status", "redirect", "message"), [
    (404, None, rf"HTTP 404.*{re.escape(URL)}"),
    (503, None, rf"HTTP 503.*{re.escape(URL)}"),
    (302, "http://example.invalid/images.zip", r"redirection.*HTTPS"),
    (302, "https://example.invalid/asset.zip", r"HTTP 404.*https://example\.invalid/asset\.zip"),
])
def test_image_download_reports_http_errors_and_rejects_non_https_redirects(
    monkeypatch, tmp_path, status, redirect, message,
):
    requests = []

    def open_https(self, request):
        requests.append(request.full_url)
        if request.full_url == URL:
            return response(URL, status, BytesIO(), redirect)
        return response(request.full_url, 404, BytesIO())

    def open_http(self, request):
        pytest.fail(f"HTTP contacté : {request.full_url}")

    monkeypatch.setattr(HTTPSHandler, "https_open", open_https)
    monkeypatch.setattr("urllib.request.HTTPHandler.http_open", open_http)
    with pytest.raises(IntegrityError, match=message):
        prepare_images(ENTRY, tmp_path)
    assert requests == ([URL, redirect] if redirect and redirect.startswith("https://") else [URL])
    assert not (tmp_path / "images").exists()


def test_image_download_reads_bounded_blocks_and_stops_at_the_limit(monkeypatch, tmp_path):
    reads = []

    class Body(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 64 * 1024
            reads.append(size)
            return super().read(size)

    body = Body(b"x" * (512 * 1024))
    monkeypatch.setattr("data.demo.image_package.MAX_IMAGE_DOWNLOAD_BYTES", 96 * 1024, raising=False)
    monkeypatch.setattr(HTTPSHandler, "https_open", lambda self, request: response(URL, 200, body))
    with pytest.raises(IntegrityError, match="taille du téléchargement"):
        prepare_images(ENTRY, tmp_path)
    assert len(reads) == 2
    assert not (tmp_path / "images").exists()


def test_absent_or_unavailable_image_download_is_optional(monkeypatch, tmp_path):
    def offline(self, request):
        raise URLError("DNS indisponible")

    monkeypatch.setattr(HTTPSHandler, "https_open", offline)
    assert prepare_images({}, tmp_path) is None
    assert prepare_images(ENTRY, tmp_path) is None
