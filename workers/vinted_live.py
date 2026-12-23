"""Near-instant Vinted alerts: one open Chrome, a few quick catalogue reads every SCAN_SECONDS.

Each scan reads one broad search per group of watches sharing a first word
("patagonia", "barbour"), plus one exact watch search in turn as a safety net.
Alerts go out as soon as a listing is found. server.py restarts this process
when it ends or Vinted refuses it.
"""
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from supabase_backup import normalize_listing, run_supabase, screen_listing
from vinted_draft import item_condition, parse_item_page
from vinted_scraper import (
    VintedScraper, _og_image, build_search_url, decode_embedded_items, define_criteria_query,
    extract_upload_age_minutes, is_barbour,
)
from vinted_watchlist import configured_state, screen_watch, watch_conditions

SCAN_SECONDS = 15
ALERT_WINDOW_MINUTES = 60
RETRY_SECONDS = 60
SITE = "https://www.vinted.co.uk"
FETCH_SCRIPT = """
const done = arguments[1];
fetch(arguments[0], {credentials: 'include'})
  .then(async r => done([r.status, await r.text()]))
  .catch(e => done([0, String(e)]));
"""


class VintedBlocked(RuntimeError):
    """Vinted refused a page or sent one without listings: back off."""


def _search(query: str, watches: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"query": query, "watches": watches, "conditions": watch_conditions(watches[0]),
            "max_price_minor": max(w["max_price_minor"] for w in watches)}


def broad_searches(watches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for watch in watches:
        key = (watch["query"].split()[0].casefold(), tuple(watch_conditions(watch)))
        groups.setdefault(key, []).append(watch)
    return [_search(key[0] if len(group) > 1 else group[0]["query"], group) for key, group in groups.items()]


def search_url(search: Dict[str, Any]) -> str:
    criteria = define_criteria_query(order=["most recent first"], condition=search["conditions"])
    pounds = (search["max_price_minor"] + 99) // 100
    return f"{build_search_url(search['query'], criteria, 1)}&price_to={pounds}&currency=GBP"


def read_page(driver: Any, url: str) -> Optional[str]:
    """Page HTML, or None when the listing is gone."""
    status, body = driver.execute_async_script(FETCH_SCRIPT, url)
    if status in (404, 410):
        return None
    if status != 200:
        raise VintedBlocked(f"Vinted answered {status} for {url}")
    return body


def _worth_opening(listing: Dict[str, Any], watch: Dict[str, Any]) -> bool:
    """Barbour rules need the item page (condition, description, category), so only title and price count here."""
    named = f"{listing['title']} {listing.get('brand') or ''}".casefold()
    return all(word in named for word in watch["query"].casefold().split()) and (
        listing.get("priceMinor") or 0) <= watch["max_price_minor"]


def _wanted_by(record: Dict[str, Any], watches: List[Dict[str, Any]], opened: bool = False) -> List[Dict[str, Any]]:
    listing = normalize_listing(record)
    if listing is None:
        return []
    listing["description"] = record.get("description")  # in full: normalising cuts it at 500 characters
    now_ms = int(time.time() * 1000)

    def wants(watch: Dict[str, Any]) -> bool:
        if is_barbour(watch["query"]) and not opened:
            return _worth_opening(listing, watch)
        screen = screen_listing(listing, now_ms) if watch.get("legacy") else screen_watch(listing, watch, now_ms)
        return screen["isMatch"]

    return [w for w in watches if wants(w)]


def _page_details(html: str) -> Dict[str, Any]:
    try:
        item = parse_item_page(html)
    except ValueError:
        return {}  # unconfirmed, so the Barbour rules reject it
    return {"condition": item_condition(html), "description": item["description"],
            "category": " ".join(filter(None, item["category_path"])) or "clothes"}


class LiveScan:
    def __init__(self, read: Callable[[str], Optional[str]], alert: Callable[[List[Dict[str, Any]]], Dict[str, Any]]):
        self.read, self.alert = read, alert
        self.skip_until: Dict[str, float] = {}  # listing id -> when it may be tried again
        self.stale_id = 0  # ids rise with creation time, so everything at or below this is too old
        self.turn = 0

    def scan(self, watches: List[Dict[str, Any]]) -> None:
        if not watches:
            return
        exact = watches[self.turn % len(watches)]
        self.turn += 1
        readable = 0
        for search in [*broad_searches(watches), _search(exact["query"], [exact])]:
            items = decode_embedded_items(self.read(search_url(search)) or "")
            if items is None:
                continue
            readable += 1
            self._alert_new(items, search["watches"])
        if not readable:
            raise VintedBlocked("no Vinted search page had listings data")

    def _alert_new(self, items: List[Dict[str, Any]], watches: List[Dict[str, Any]]) -> None:
        records = [r for r in map(lambda i: VintedScraper._record_from_embedded_item(_PARSER, i), items) if r]
        for record in sorted(records, key=lambda r: int(r["listingId"]), reverse=True):
            listing_id = record["listingId"]
            if int(listing_id) <= self.stale_id:
                return
            wanted_by = [] if time.time() < self.skip_until.get(listing_id, 0) else _wanted_by(record, watches)
            if not wanted_by:
                continue
            html = self.read(record["url"]) or ""
            age = extract_upload_age_minutes(html)
            if age is None:
                print(f"live: no upload time for {listing_id}, skipped", flush=True)
                self.skip_until[listing_id] = float("inf")
                continue
            if age >= ALERT_WINDOW_MINUTES:
                self.stale_id = int(listing_id)
                return
            if any(is_barbour(w["query"]) for w in wanted_by):
                record = {**record, "condition": None, **_page_details(html)}
                wanted_by = _wanted_by(record, wanted_by, opened=True)
                if not wanted_by:
                    print(f"live: {listing_id} fails the Barbour rules (condition {record['condition']})", flush=True)
                    self.skip_until[listing_id] = float("inf")
                    continue
            published = datetime.fromtimestamp(time.time() - age * 60, timezone.utc).isoformat()
            result = self.alert([{**record, "publishedAt": published, "_watches": wanted_by,
                                  "imageUrl": record.get("imageUrl") or _og_image(html)}])
            notify = result.get("notify") or {}
            print(f"live: {listing_id} listed {age} min ago, sent={notify.get('sent', 0)} error={result.get('error')}",
                  flush=True)
            failed = result.get("error") or notify.get("failed")
            self.skip_until[listing_id] = time.time() + RETRY_SECONDS if failed else float("inf")


_PARSER = VintedScraper.__new__(VintedScraper)  # record parsing only, no Chrome


def keep_scanning(driver: Any, live: LiveScan, watches: Callable[[], List[Dict[str, Any]]], ends: float) -> None:
    while time.monotonic() < ends:
        started = time.monotonic()
        # A light page on the same site. Chrome keeps every page read (4 MB each) until
        # it is reloaded, and the tab crashes after about 70.
        driver.get(f"{SITE}/robots.txt")
        live.scan(watches())
        time.sleep(max(1, SCAN_SECONDS - (time.monotonic() - started)))


def main() -> int:
    ends = time.monotonic() + max(60, int(os.getenv("SUBPROCESS_TIMEOUT_SECONDS", "150")) - 120)
    disable_notify = os.getenv("DISABLE_NOTIFY", "0").strip().lower() in {"1", "true", "yes", "on"}
    scraper = VintedScraper(page_load_timeout_seconds=int(os.getenv("PAGE_LOAD_TIMEOUT_SECONDS", "20")))
    try:
        driver = scraper.driver
        driver.set_script_timeout(20)
        scraper._extract_embedded_items(f"{SITE}/catalog")  # picks up Vinted's visitor cookies
        live = LiveScan(lambda url: read_page(driver, url),
                        lambda listings: run_supabase("vinted", listings, disable_notify=disable_notify))
        keep_scanning(driver, live, lambda: configured_state()[1]["items"], ends)
    finally:
        scraper.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
