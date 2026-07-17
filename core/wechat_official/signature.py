"""Signature verification required by the WeChat plaintext callback protocol."""

from __future__ import annotations

import hashlib
import hmac


def verify_signature(token: str, signature: str, timestamp: str, nonce: str) -> bool:
    if not all((token, signature, timestamp, nonce)):
        return False
    material = "".join(sorted((token, timestamp, nonce))).encode("utf-8")
    expected = hashlib.sha1(material).hexdigest()
    return hmac.compare_digest(expected, signature)
