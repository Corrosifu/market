import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from data.demo.fetch import IntegrityError, checksum
from data.demo.image_package import prepare_images


@pytest.fixture
def image_package(tmp_path: Path) -> Path:
    root = tmp_path / "package"
    (root / "images").mkdir(parents=True)
    (root / "fallback").mkdir()
    (root / "fallback" / "ignored.webp").write_bytes(b"fallback")
    (root / "fallback.json").write_text("{}", encoding="utf-8")
    (root / "credits.csv").write_text("key", encoding="utf-8")
    rows = []
    for key in ("toy_0", "toy_1"):
        body = key.encode()
        path = f"images/{key}.webp"
        (root / path).write_bytes(body)
        rows.append({"key": key, "file": path, "sha256": hashlib.sha256(body).hexdigest(),
                     "width": 20, "height": 30, "title": "Jouet", "author": "Auteur",
                     "license": "CC BY 4.0", "page_url": "javascript:alert(1)"})
    (root / "manifest.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    (root / "products_images.jsonl").write_text(
        json.dumps({"_id": "PRD_z", "images": ["toy_1", "toy_0"]}), encoding="utf-8",
    )
    return root


def assert_mapping_and_credits(package):
    assert package is not None
    assert package.products["PRD_z"] == [{"key": "toy_1", "width": 20, "height": 30},
                                         {"key": "toy_0", "width": 20, "height": 30}]
    assert set(package.files) == {"toy_0", "toy_1"}
    credit = json.loads(package.credits)[0]
    assert credit["license_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert credit["page_url"] is None
    assert credit["modification"] == "image redimensionnée et recompressée"


@pytest.mark.parametrize("defect", ["checksum", "extra", "reference", "path"])
def test_invalid_local_package_is_refused(image_package, tmp_path, defect):
    if defect == "checksum":
        (image_package / "images/toy_0.webp").write_bytes(b"corruption")
    elif defect == "extra":
        (image_package / "images/unlisted.webp").touch()
    elif defect == "reference":
        (image_package / "products_images.jsonl").write_text(
            '{"_id":"PRD_z","images":["unknown"]}', encoding="utf-8",
        )
    else:
        manifest = image_package / "manifest.jsonl"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("images/toy_0", "../toy_0"),
                            encoding="utf-8")
    with pytest.raises(IntegrityError):
        prepare_images({}, tmp_path / "cache", local=image_package)


def test_cache_follows_the_requested_archive_or_local_origin(image_package, tmp_path):
    archive = tmp_path / "source.zip"
    with ZipFile(archive, "w") as package:
        for path in image_package.rglob("*"):
            package.write(path, path.relative_to(image_package))
    entry = {"url": "https://example.invalid/images.zip", "sha256": checksum(archive)}
    cache = tmp_path / "cache"
    downloads = []

    def download(_url, destination):
        downloads.append(_url)
        destination.write_bytes(archive.read_bytes())

    assert_mapping_and_credits(prepare_images(entry, cache, download=download))
    assert_mapping_and_credits(prepare_images(entry, cache, download=download))
    assert downloads == [entry["url"]]
    with archive.open("ab") as stream:
        stream.write(b"second archive with the same package")
    entry["sha256"] = checksum(archive)
    assert_mapping_and_credits(prepare_images(entry, cache, download=download))
    assert downloads == [entry["url"]] * 2
    (cache / "images/images/toy_0.webp").write_bytes(b"corruption")
    with pytest.raises(IntegrityError, match=r"supprimer data/demo/\.cache/images"):
        prepare_images(entry, cache, download=download)

    assert_mapping_and_credits(prepare_images(entry, cache, local=image_package))
    (cache / "images/images/toy_0.webp").write_bytes(b"corruption")
    with pytest.raises(IntegrityError, match=r"supprimer data/demo/\.cache/images"):
        prepare_images(entry, cache, local=image_package)
    other = image_package.rename(tmp_path / "other-package")
    assert_mapping_and_credits(prepare_images(entry, cache, local=other))
    assert prepare_images({}, cache) is None
    assert not (cache / "images").exists()


@pytest.mark.parametrize(("defect", "message"), [
    ("digest", "SHA-256 du ZIP différent du manifeste"),
    ("oversize", "taille décompressée excessive"),
    ("traversal", "chemin interdit"),
    ("windows-path", "chemin interdit"),
    ("nul-path", "chemin interdit"),
])
def test_rejected_archive_never_becomes_cached(image_package, tmp_path, monkeypatch, defect, message):
    photo = image_package / "images/toy_1.webp"
    photo.unlink()
    manifest = image_package / "manifest.jsonl"
    manifest.write_text(manifest.read_text(encoding="utf-8").splitlines()[0], encoding="utf-8")
    (image_package / "products_images.jsonl").write_text(
        '{"_id":"PRD_z","images":["toy_0"]}', encoding="utf-8",
    )
    archive = tmp_path / "source.zip"
    with ZipFile(archive, "w") as package:
        for path in image_package.rglob("*"):
            package.write(path, path.relative_to(image_package))
        if defect == "traversal":
            package.writestr("../escaped", "payload")
        if defect in {"windows-path", "nul-path"}:
            package.writestr("images/toy.webp", "payload")
    if defect == "windows-path":
        archive.write_bytes(archive.read_bytes().replace(b"images/toy.webp", b"images\\toy.webp"))
    if defect == "nul-path":
        archive.write_bytes(archive.read_bytes().replace(b"images/toy.webp", b"images/toy\0webp"))
    if defect == "oversize":
        monkeypatch.setattr("data.demo.image_package.MAX_IMAGE_PACKAGE_BYTES", 1)
    entry = {"url": "https://example.invalid/images.zip",
             "sha256": "0" * 64 if defect == "digest" else checksum(archive)}
    cache = tmp_path / "cache"
    with pytest.raises(IntegrityError, match=message):
        prepare_images(entry, cache, download=lambda _, target: target.write_bytes(archive.read_bytes()))
    assert not (cache / "images").exists()
    assert not (cache / "escaped").exists()
