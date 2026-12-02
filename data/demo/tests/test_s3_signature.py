from datetime import UTC, datetime

import pytest

from data.demo.s3 import sign_request

# Identifiants d'exemple publics AWS, réservés à ces vecteurs.
# https://docs.aws.amazon.com/AmazonS3/latest/developerguide/sig-v4-header-based-auth.html
ACCESS = "AKIAIOSFODNN7EXAMPLE"  # gitleaks:allow
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # noqa: S105 -- gitleaks:allow


@pytest.mark.parametrize(("method", "path", "query", "extra", "body", "target", "signature"), [
    ("GET", "/test.txt", (), {"Range": "bytes=0-9"}, b"", "/test.txt",
     "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"),
    ("PUT", "/test$file.text", (), {"Date": "Fri, 24 May 2013 00:00:00 GMT",
                                   "x-amz-storage-class": "REDUCED_REDUNDANCY"},
     b"Welcome to Amazon S3.", "/test%24file.text",
     "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"),
    ("GET", "/", (("lifecycle", ""),), {}, b"", "/?lifecycle",
     "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
    ("GET", "/", (("prefix", "J"), ("max-keys", "2")), {}, b"", "/?max-keys=2&prefix=J",
     "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
])
def test_s3_documented_authorization_vectors(method, path, query, extra, body, target, signature):
    actual_target, headers = sign_request(
        method, path, query=query, headers={"Host": "examplebucket.s3.amazonaws.com", **extra}, body=body,
        access_key=ACCESS, secret_key=SECRET, now=datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert actual_target == target
    assert headers["authorization"].endswith(",Signature=" + signature)
