"""Vérification et mise en cache du paquet de photos de démonstration."""
import hashlib
import json
import re
import shutil
import stat
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Any, TypedDict
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from data.demo.fetch import DownloadUnavailable, IntegrityError, checksum

MAX_IMAGE_PACKAGE_BYTES = 128 * 1024 * 1024
MAX_IMAGE_DOWNLOAD_BYTES = MAX_IMAGE_PACKAGE_BYTES + 1024 * 1024
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
SHA256 = re.compile(r"[a-f0-9]{64}")
INDEXES = {"manifest.jsonl", "products_images.jsonl", "credits.csv", "fallback.json"}


class ImageRef(TypedDict):
    key: str
    width: int
    height: int


@dataclass(frozen=True)
class ImageFile:
    path: Path
    sha256: str

    def payload(self) -> bytes:
        body = self.path.read_bytes()
        if hashlib.sha256(body).hexdigest() != self.sha256:
            raise IntegrityError(f"SHA-256 différent du manifeste : {self.path.name}")
        return body


@dataclass(frozen=True)
class ImagePackage:
    files: dict[str, ImageFile]
    products: dict[str, list[ImageRef]]
    credits: bytes


class _HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str,
    ) -> urllib.request.Request | None:
        if urlsplit(newurl).scheme != "https":
            fp.close()
            raise IntegrityError(f"Paquet images : redirection vers une URL sans HTTPS : {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _image_archive_blocks(url: str) -> Generator[bytes]:
    if not url.startswith("https://"):
        raise IntegrityError(f"Paquet images : le téléchargement exige HTTPS : {url}")
    opener = urllib.request.build_opener(_HTTPSRedirect())
    remaining = MAX_IMAGE_DOWNLOAD_BYTES
    try:
        with opener.open(url, timeout=60) as response:
            while block := response.read(min(64 * 1024, remaining + 1)):
                remaining -= len(block)
                if remaining < 0:
                    raise IntegrityError(f"Paquet images : taille du téléchargement excessive : {url}")
                yield block
    except urllib.error.HTTPError as exc:
        exc.close()
        raise IntegrityError(f"Paquet images : HTTP {exc.code} pour {exc.url}") from exc
    except (urllib.error.URLError, OSError, HTTPException) as exc:
        raise DownloadUnavailable(f"Téléchargement indisponible : {url} ({exc})") from exc


def _download_image_archive(url: str, destination: Path) -> None:
    with closing(_image_archive_blocks(url)) as blocks, destination.open("wb") as target:
        for block in blocks:
            target.write(block)


def _safe_path(name: str, *, directory: bool) -> PurePosixPath:
    raw = name.removesuffix("/") if directory else name
    parts = raw.split("/")
    if any(not part or part in {".", ".."} or "\\" in part or ":" in part or "\0" in part
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise IntegrityError(f"Paquet images : chemin interdit {name!r}")
    if directory and raw in {"images", "fallback"}:
        return PurePosixPath(raw)
    if not directory and (raw in INDEXES or (
        len(parts) == 2 and parts[0] in {"images", "fallback"}
        and parts[1].endswith(".webp") and KEY.fullmatch(parts[1][:-5])
    )):
        return PurePosixPath(raw)
    raise IntegrityError(f"Paquet images : chemin inattendu {name!r}")


def _extract(archive: Path, root: Path) -> None:
    try:
        with ZipFile(archive) as source:
            entries = source.infolist()
            if sum(entry.file_size for entry in entries) > MAX_IMAGE_PACKAGE_BYTES:
                raise IntegrityError("Paquet images : taille décompressée excessive")
            seen: set[str] = set()
            for entry in entries:
                path = _safe_path(entry.orig_filename, directory=entry.is_dir())
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if mode not in {0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG}:
                    raise IntegrityError(f"Paquet images : type de fichier interdit {entry.filename!r}")
                folded = str(path).lower()
                if folded in seen:
                    raise IntegrityError(f"Paquet images : chemin dupliqué {entry.filename!r}")
                seen.add(folded)
            source.extractall(root)  # noqa: S202 -- Chemins, types et taille contrôlés ci-dessus.
    except (BadZipFile, NotImplementedError, RuntimeError, zlib.error) as exc:
        raise IntegrityError("Paquet images : archive ZIP illisible") from exc


def _json_rows(root: Path, filename: str) -> Iterator[dict[str, Any]]:
    try:
        with (root / filename).open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise IntegrityError(f"Paquet images : objet attendu dans {filename}")
                    yield row
    except (OSError, UnicodeError, ValueError) as exc:
        raise IntegrityError(f"Paquet images : index illisible {filename}") from exc


def _web_url(value: object) -> str | None:
    if isinstance(value, str):
        try:
            url = urlsplit(value)
            if url.scheme in {"http", "https"} and url.hostname:
                return value
        except ValueError:
            pass
    return None


def _license_url(name: str) -> str | None:
    if name in {"CC0", "CC0 1.0"}:
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    if name == "Public domain":
        return "https://creativecommons.org/publicdomain/mark/1.0/"
    match = re.fullmatch(r"CC (BY(?:-SA)?) ([0-9]+\.[0-9]+)(?: ([a-z]{2}))?", name)
    if match:
        family, version, country = match.groups()
        suffix = f"{country}/" if country else ""
        return f"https://creativecommons.org/licenses/{family.lower()}/{version}/{suffix}"
    return None


def _read_package(root: Path) -> ImagePackage:
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise IntegrityError("Paquet images : dossier attendu")
    total = 0
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction() or not (path.is_dir() or path.is_file()):
            raise IntegrityError(f"Paquet images : type de fichier interdit {path.name!r}")
        _safe_path(path.relative_to(root).as_posix(), directory=path.is_dir())
        if path.is_file():
            total += path.stat().st_size
    if total > MAX_IMAGE_PACKAGE_BYTES:
        raise IntegrityError("Paquet images : taille excessive")

    files: dict[str, ImageFile] = {}
    refs: dict[str, ImageRef] = {}
    credits = []
    for row in _json_rows(root, "manifest.jsonl"):
        key, digest = row.get("key"), row.get("sha256")
        width, height = row.get("width"), row.get("height")
        if not isinstance(key, str) or not KEY.fullmatch(key) or key in files:
            raise IntegrityError("Paquet images : clé invalide ou dupliquée")
        filename = f"images/{key}.webp"
        if row.get("file") != filename or not isinstance(digest, str) or not SHA256.fullmatch(digest):
            raise IntegrityError(f"Paquet images : chemin ou SHA-256 invalide pour {key}")
        if type(width) is not int or type(height) is not int or not (1 <= width <= 512 and 1 <= height <= 512):
            raise IntegrityError(f"Paquet images : dimensions invalides pour {key}")
        file = root / filename
        if not file.is_file() or checksum(file) != digest:
            raise IntegrityError(f"Paquet images : fichier absent ou SHA-256 incorrect pour {key}")
        title, author, license_name = row.get("title"), row.get("author"), row.get("license")
        if not isinstance(license_name, str) or not license_name.strip():
            raise IntegrityError(f"Paquet images : licence absente pour {key}")
        files[key] = ImageFile(file, digest)
        refs[key] = {"key": key, "width": width, "height": height}
        credits.append({"key": key, "title": title if isinstance(title, str) else "",
                        "author": author if isinstance(author, str) else "", "license": license_name,
                        "license_url": _web_url(row.get("license_url")) or _license_url(license_name),
                        "page_url": _web_url(row.get("page_url")),
                        "modification": "image redimensionnée et recompressée"})
    if {path.name for path in (root / "images").glob("*")} != {f"{key}.webp" for key in files}:
        raise IntegrityError("Paquet images : des fichiers ne figurent pas dans le manifeste")

    products: dict[str, list[ImageRef]] = {}
    for row in _json_rows(root, "products_images.jsonl"):
        product, keys = row.get("_id"), row.get("images")
        if not isinstance(product, str) or not product.startswith("PRD_") or product in products:
            raise IntegrityError("Paquet images : identifiant produit invalide ou dupliqué")
        if not isinstance(keys, list) or len(keys) > 3 or any(
            not isinstance(key, str) or key not in refs for key in keys
        ) or len(keys) != len(set(keys)):
            raise IntegrityError(f"Paquet images : clés invalides pour {product}")
        products[product] = [refs[key] for key in keys]
    return ImagePackage(files, products, json.dumps(credits, ensure_ascii=False).encode("utf-8"))


def prepare_images(
    entry: Mapping[str, str], cache: Path, *, local: Path | None = None,
    download: Callable[[str, Path], None] = _download_image_archive,
) -> ImagePackage | None:
    stored = cache / "images"
    marker = cache / "images.origin"
    url, digest = entry.get("url"), entry.get("sha256")
    if local is not None:
        if not local.is_dir():
            raise IntegrityError(f"MARKET_IMAGES_PACKAGE : dossier introuvable {local}")
        if local.is_symlink() or local.is_junction():
            raise IntegrityError(f"Paquet images : type de dossier interdit {local}")
        local = local.resolve()
        if local.is_relative_to(cache.resolve() / "images"):
            raise IntegrityError("MARKET_IMAGES_PACKAGE doit désigner un dossier hors de data/demo/.cache/images")
    origin = f"local:{local}" if local is not None else digest or ""
    has_marker = marker.is_file() and not marker.is_symlink()
    if origin and has_marker and marker.read_bytes() == origin.encode() and (
        stored.exists() or stored.is_symlink()
    ):
        try:
            return _read_package(stored)
        except (IntegrityError, OSError) as exc:
            raise IntegrityError(f"Cache images corrompu : supprimer data/demo/.cache/images ({exc})") from exc

    marker.unlink(missing_ok=True)
    if stored.is_junction():
        stored.rmdir()
    elif stored.is_symlink() or stored.is_file():
        stored.unlink()
    elif stored.exists():
        shutil.rmtree(stored)

    if local is None and not url:
        return None
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="images-v1-", dir=cache) as directory:
        temporary = Path(directory)
        extracted = temporary / "package"
        if local is not None:
            _read_package(local)
            shutil.copytree(local, extracted, symlinks=True)
        elif url:
            archive = temporary / "images.zip"
            try:
                download(url, archive)
            except DownloadUnavailable:
                return None
            if checksum(archive) != digest:
                raise IntegrityError("Paquet images : SHA-256 du ZIP différent du manifeste")
            _extract(archive, extracted)
        package = _read_package(extracted)
        pending_marker = temporary / marker.name
        pending_marker.write_text(origin, encoding="utf-8")
        extracted.rename(stored)
        pending_marker.replace(marker)
        return ImagePackage(
            {key: ImageFile(stored / entry.path.relative_to(extracted), entry.sha256)
             for key, entry in package.files.items()},
            package.products, package.credits,
        )
