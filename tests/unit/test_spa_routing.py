"""The SPA host must serve Next.js navigation payloads and keep query strings on redirects."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import airfare_management.api.main as api_main

WEB_ROOT = Path(api_main.__file__).resolve().parents[1] / "interface" / "web_dist_next"


@pytest.mark.skipif(not (WEB_ROOT / "reports" / "index.txt").is_file(), reason="Next.js export not built")
def test_rsc_payloads_are_served_as_files_not_the_html_shell(client: TestClient) -> None:
    response = client.get("/reports/index.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == (WEB_ROOT / "reports" / "index.txt").read_text(encoding="utf-8")
    assert not response.text.lstrip().lower().startswith("<!doctype")


@pytest.mark.skipif(not (WEB_ROOT / "reports" / "index.html").is_file(), reason="Next.js export not built")
def test_trailing_slash_redirect_keeps_the_query_string(client: TestClient) -> None:
    response = client.get("/reports?report=ticket-register", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/reports/?report=ticket-register"
    plain = client.get("/reports", follow_redirects=False)
    assert plain.headers["location"] == "/reports/"


def test_static_file_lookup_cannot_escape_the_web_root(client: TestClient) -> None:
    response = client.get("/..%2F..%2Fapi%2Fmain.py")
    assert "def create_app" not in response.text


@pytest.mark.skipif(not (WEB_ROOT / "reports" / "index.html").is_file(), reason="Next.js export not built")
def test_link_prefetch_head_requests_are_allowed(client: TestClient) -> None:
    assert client.head("/reports/").status_code == 200
    assert client.head("/reports/index.txt").status_code == 200
