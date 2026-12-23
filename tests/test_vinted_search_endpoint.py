import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
WORKERS_DIR = ROOT / "workers"
if str(WORKERS_DIR) not in sys.path:
    sys.path.insert(0, str(WORKERS_DIR))

import server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVICE_API_KEY", "secret")
    return TestClient(server.app)


def listing(listing_id):
    return {
        "source": "vinted_uk",
        "listingId": listing_id,
        "url": f"https://www.vinted.co.uk/items/{listing_id}",
        "title": "Patagonia R1",
        "brand": "Patagonia",
        "priceMinor": 2500,
        "currency": "GBP",
        "imageUrl": None,
        "publishedAt": "2026-10-31T09:00:00+00:00",
        "description": "long text",
    }


def test_requires_the_service_key(client):
    assert client.get("/v1/vinted/search", params={"query": "r1"}).status_code == 401
    assert client.get("/v1/vinted/search", params={"query": "r1"}, headers={"x-api-key": "wrong"}).status_code == 401


def test_searches_without_the_personal_watchlist_filters(client, monkeypatch):
    calls = []

    def fake_scrape(**kwargs):
        calls.append(kwargs)
        return {"listings": [listing("7")], "stats": {"pages": 2}}

    monkeypatch.setattr(server, "scrape_vinted_listings_with_stats", fake_scrape)
    response = client.get(
        "/v1/vinted/search", params={"query": "north face", "max_pages": 2}, headers={"x-api-key": "secret"}
    )
    assert response.status_code == 200
    assert response.json() == {
        "listings": [
            {
                "listingId": "7",
                "title": "Patagonia R1",
                "priceMinor": 2500,
                "currency": "GBP",
                "url": "https://www.vinted.co.uk/items/7",
                "imageUrl": None,
                "publishedAt": "2026-10-31T09:00:00+00:00",
            }
        ]
    }
    assert calls[0]["query"] == "north face"
    assert calls[0]["max_pages"] == 2
    assert calls[0]["strict_target_only"] is False
    assert calls[0]["max_price_gbp"] == float("inf")
    assert calls[0]["catalog_only"] is True


def test_rejects_bad_input_before_scraping(client, monkeypatch):
    monkeypatch.setattr(server, "scrape_vinted_listings_with_stats", lambda **_: pytest.fail("scraped"))
    headers = {"x-api-key": "secret"}
    assert client.get("/v1/vinted/search", params={"query": ""}, headers=headers).status_code == 422
    assert client.get("/v1/vinted/search", params={"query": "x", "max_pages": 9}, headers=headers).status_code == 422


def test_reports_scraper_failure_as_bad_gateway(client, monkeypatch):
    def broken(**_):
        raise RuntimeError("blocked")

    monkeypatch.setattr(server, "scrape_vinted_listings_with_stats", broken)
    response = client.get("/v1/vinted/search", params={"query": "x"}, headers={"x-api-key": "secret"})
    assert response.status_code == 502


def test_search_only_mode_starts_no_personal_jobs(monkeypatch):
    monkeypatch.setenv("SEARCH_ONLY", "1")
    started = []
    monkeypatch.setattr(server.BackgroundScheduler, "start", lambda self: started.append(self))
    with TestClient(server.app) as client:
        assert client.get("/health").status_code == 200
    assert started == []
