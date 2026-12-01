"""Encrypt secrets at rest (biometric DB passwords) without extra deps.

Uses AES-like stream obfuscation via SHA-256 keystream derived from jwt_secret.
Not a substitute for HSM/KMS in regulated production — rotate jwt_secret carefully.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from airfare_management.config import get_settings


def _key() -> bytes:
    return hashlib.sha256(get_settings().jwt_secret.encode("utf-8")).digest()


def encrypt_secret(plaintext: str) -> str:
    data = plaintext.encode("utf-8")
    key = _key()
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        block = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha256).digest()
        for b in block:
            if len(out) >= len(data):
                break
            out.append(data[len(out)] ^ b)
        counter += 1
    return "v1:" + base64.urlsafe_b64encode(bytes(out)).decode("ascii")


def decrypt_secret(token: str) -> str:
    raw = token
    if raw.startswith("v1:"):
        raw = raw[3:]
    data = base64.urlsafe_b64decode(raw.encode("ascii"))
    key = _key()
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        block = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha256).digest()
        for b in block:
            if len(out) >= len(data):
                break
            out.append(data[len(out)] ^ b)
        counter += 1
    return bytes(out).decode("utf-8")
