"""Unit + Red Team: attachment storage_key unique when SHA256 matches (Ticket+Leave same PDF)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

from airfare_management.api import main as api_main
from airfare_management.infrastructure.schema import new_id


def test_unique_storage_keys_for_identical_bytes(tmp_path: Path) -> None:
    content = b"%PDF-1.4 identical twin\n%%EOF\n"
    digest = hashlib.sha256(content).hexdigest()
    k1 = api_main._write_attachment_blob(tmp_path, digest, content)
    k2 = api_main._write_attachment_blob(tmp_path, digest, content)
    assert k1 != k2
    assert digest in k1 and digest in k2
    # Shared content-addressed blob written once
    blob = tmp_path / digest[:2] / digest
    assert blob.is_file()
    assert blob.read_bytes() == content


def test_unique_key_format_includes_uuid() -> None:
    digest = "ab" + "c" * 62
    k = api_main._unique_attachment_storage_key(digest)
    assert k.startswith("ab/")
    assert digest in k
    assert "-" in k
    # second call differs
    assert api_main._unique_attachment_storage_key(digest) != k


def test_new_id_available() -> None:
    a, b = new_id(), new_id()
    assert a != b
    assert len(a) == 36
