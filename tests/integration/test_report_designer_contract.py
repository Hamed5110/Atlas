"""Report designer payloads the Reports screen sends: any catalog dataset, calendar layout."""

from __future__ import annotations

from typing import get_args

import pytest
from fastapi.testclient import TestClient

from airfare_management.api.schemas.report import ReportName

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("dataset", get_args(ReportName))
def test_designer_saves_and_runs_a_template_for_every_catalog_dataset(
    client: TestClient, admin_headers: dict[str, str], dataset: str
) -> None:
    """The dataset dropdown lists the whole catalog, so each entry must save and run."""
    created = client.post(
        "/v1/report-templates",
        headers=admin_headers,
        json={
            "code": f"custom_{dataset.replace('-', '_')}",
            "title": f"Custom {dataset}",
            "dataset": dataset,
            "definition": {"title": f"Custom {dataset}", "dataset": dataset},
        },
    )
    assert created.status_code == 201, created.text
    ran = client.get(
        f"/v1/report-templates/{created.json()['id']}/run",
        headers=admin_headers,
        params={"format": "json"},
    )
    assert ran.status_code == 200, ran.text
    assert ran.json()["dataset"] == dataset


def test_unknown_dataset_is_rejected(client: TestClient, admin_headers: dict[str, str]) -> None:
    """Datasets outside the catalog still fail validation."""
    response = client.post(
        "/v1/report-templates",
        headers=admin_headers,
        json={"code": "custom_bad", "title": "Bad", "dataset": "no-such-report"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("layout", ["standard", "grouped", "summary", "calendar"])
def test_saved_report_layout_accepts_every_view(
    client: TestClient, admin_headers: dict[str, str], layout: str
) -> None:
    """Calendar reports save their layout as ``calendar:N:N``."""
    response = client.put(
        "/v1/preferences/me",
        headers=admin_headers,
        json={"preference_key": "report.view.tt-calendar", "value": f"{layout}:0:1"},
    )
    assert response.status_code == 200, response.text
