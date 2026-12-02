"""Signature S3 SigV4 (corps intégral, région us-east-1)."""
import hashlib
import hmac
from collections.abc import Mapping, Sequence
from datetime import datetime
from urllib.parse import quote

REGION = "us-east-1"
ALGORITHM = "AWS4-HMAC-SHA256"


def sign_request(
    method: str, path: str, *, query: Sequence[tuple[str, str]] = (), headers: Mapping[str, str],
    body: bytes, access_key: str, secret_key: str, now: datetime,
) -> tuple[str, dict[str, str]]:
    uri = quote(path, safe="/")
    parameters = sorted((quote(key, safe=""), quote(value, safe="")) for key, value in query)
    canonical_query = "&".join(f"{key}={value}" for key, value in parameters)
    wire_query = "&".join(f"{key}={value}" if value else key for key, value in parameters)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    date = stamp[:8]
    digest = hashlib.sha256(body).hexdigest()
    signed = {key.lower(): " ".join(value.split()) for key, value in headers.items()}
    signed.update({"x-amz-date": stamp, "x-amz-content-sha256": digest})
    names = sorted(signed)
    header_names = ";".join(names)
    canonical_headers = "".join(f"{key}:{signed[key]}\n" for key in names)
    canonical = "\n".join((method, uri, canonical_query, canonical_headers, header_names, digest))
    scope = f"{date}/{REGION}/s3/aws4_request"
    to_sign = "\n".join((ALGORITHM, stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    key = f"AWS4{secret_key}".encode()
    for part in (date, REGION, "s3", "aws4_request"):
        key = hmac.digest(key, part.encode(), "sha256")
    signature = hmac.digest(key, to_sign.encode(), "sha256").hex()
    signed["authorization"] = (
        f"{ALGORITHM} Credential={access_key}/{scope},SignedHeaders={header_names},Signature={signature}"
    )
    return (f"{uri}?{wire_query}" if wire_query else uri), signed
