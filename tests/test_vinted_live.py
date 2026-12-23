import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "workers"))

import vinted_live
from vinted_live import LiveScan, VintedBlocked, broad_searches


def watch(query, price=5000):
    return {"query": query, "max_price_minor": price}


def catalogue(*items):
    rows = [{"id": i, "productItem": {"id": i, "title": title, "url": f"/items/{i}-x",
                                      "price": {"amount": price, "currencyCode": "GBP"}}}
            for i, title, price in items]
    escaped = json.dumps(json.dumps(rows, separators=(",", ":")))[2:-2]
    return '\\"items\\":{\\"items\\":[' + escaped + '],\\"pagination\\":{}'


def item_page(age):
    return f'<span itemProp="upload_date"><span class="x">{age}</span></span>'


class Site:
    """Fake Vinted: same catalogue for every search, one page per item."""

    def __init__(self, items, ages):
        self.items, self.ages, self.read_urls = items, ages, []

    def read(self, url):
        self.read_urls.append(url)
        if "/catalog?" in url:
            return None if self.items is None else catalogue(*self.items)
        return self.ages.get(int(url.split("/items/")[1].split("-")[0]))

    def item_reads(self):
        return [u for u in self.read_urls if "/items/" in u]


def scanner(site, result=None):
    alerts = []

    def alert(listings):
        alerts.extend(listings)
        return result or {"notify": {"sent": 1, "failed": 0}}

    return LiveScan(site.read, alert), alerts


def test_watches_sharing_a_first_word_become_one_search_at_the_highest_price():
    searches = broad_searches([watch("patagonia synchilla", 3500), watch("Patagonia jacket", 5000),
                               watch("barbour bedale", 4500), watch("barbour ashby", 4000), watch("nike shoes", 2050)])
    assert [(s["query"], s["max_price_minor"]) for s in searches] == [
        ("patagonia", 5000), ("barbour", 4500), ("nike shoes", 2050)]
    assert "good condition" in searches[0]["conditions"]
    assert "good condition" not in searches[1]["conditions"]


def test_search_is_newest_first_with_price_rounded_up():
    url = vinted_live.search_url(broad_searches([watch("nike shoes", 2050)])[0])
    assert "search_text=nike%20shoes" in url and "order=newest_first" in url
    assert "price_to=21&currency=GBP" in url


def test_new_match_is_alerted_once_with_its_age():
    site = Site([(100, "Patagonia jacket", "20.0")], {100: item_page("2 minutes ago")})
    scan, alerts = scanner(site)
    watches = [watch("patagonia jacket")]
    scan.scan(watches)
    scan.scan(watches)
    assert [a["listingId"] for a in alerts] == ["100"]
    assert alerts[0]["publishedAt"] and alerts[0]["_watches"] == watches
    assert len(site.item_reads()) == 1


def test_listings_no_watch_wants_are_never_opened():
    site = Site([(100, "Patagonia hat", "20.0"), (101, "Patagonia synchilla", "45.0")], {})
    scan, alerts = scanner(site)
    scan.scan([watch("patagonia jacket"), watch("patagonia synchilla", 3500)])
    assert alerts == [] and site.item_reads() == []


def test_hour_old_listing_is_not_alerted_and_older_ids_are_not_opened():
    site = Site([(100, "Patagonia jacket", "20.0"), (99, "Patagonia jacket", "20.0")],
                {100: item_page("an hour ago"), 99: item_page("2 hours ago")})
    scan, alerts = scanner(site)
    scan.scan([watch("patagonia jacket")])
    assert alerts == [] and len(site.item_reads()) == 1


@pytest.mark.parametrize("result", [{"error": "supabase down"}, {"notify": {"sent": 0, "failed": 1}}])
def test_failed_alert_is_tried_again_after_a_minute(result, monkeypatch):
    site = Site([(100, "Patagonia jacket", "20.0")], {100: item_page("just now")})
    scan, alerts = scanner(site, result)
    scan.scan([watch("patagonia jacket")])
    scan.scan([watch("patagonia jacket")])
    assert len(alerts) == 1
    later = vinted_live.time.time() + 61
    monkeypatch.setattr(vinted_live.time, "time", lambda: later)
    scan.scan([watch("patagonia jacket")])
    assert len(alerts) == 2


def barbour_page(condition="Very good", description="Lovely jacket", category="Jackets", age="2 minutes ago"):
    flight = json.dumps({"breadcrumbs": [{"title": "Men", "url": "/a"}, {"title": category, "url": "/b"}],
                         "catalog_id": "12"}, separators=(",", ":"))
    status = json.dumps([{"code": "status", "data": {"value": condition}}], separators=(",", ":"))
    product = json.dumps({"@type": "Product", "name": "x", "description": description})
    return (item_page(age) + f'<script type="application/ld+json">{product}</script>'
            f'<script>self.__next_f.push([1,{json.dumps(flight + status)}])</script>')


BEDALE = [{"query": "barbour bedale", "max_price_minor": 4500, "jackets": True}]


def test_barbour_is_checked_against_the_item_page_before_alerting():
    # The title never says "jacket"; the page's category does.
    site = Site([(100, "Barbour Bedale", "40.0")], {100: barbour_page()})
    scan, alerts = scanner(site)
    scan.scan(BEDALE)
    [alert] = alerts
    assert (alert["condition"], alert["description"], alert["category"]) == ("Very good", "Lovely jacket", "Men Jackets")


@pytest.mark.parametrize("page", [
    barbour_page(condition="Good"), barbour_page(description="Small hole in the sleeve"),
    barbour_page(description="Lovely. " * 100 + "Torn lining"),  # beyond the 500 characters stored
    barbour_page(category="Hats"), item_page("2 minutes ago")])
def test_barbour_failing_the_item_page_check_is_not_alerted_or_reopened(page):
    site = Site([(100, "Barbour Bedale jacket", "40.0")], {100: page})
    scan, alerts = scanner(site)
    scan.scan(BEDALE)
    scan.scan(BEDALE)
    assert alerts == [] and len(site.item_reads()) == 1


def test_deleted_listing_is_skipped_and_not_reopened():
    site = Site([(100, "Patagonia jacket", "20.0")], {})
    scan, alerts = scanner(site)
    scan.scan([watch("patagonia jacket")])
    scan.scan([watch("patagonia jacket")])
    assert alerts == [] and len(site.item_reads()) == 1


def test_each_scan_also_runs_one_exact_search_in_turn():
    site = Site([], {})
    scan, _ = scanner(site)
    watches = [watch("patagonia r1"), watch("patagonia r2")]
    for _ in range(3):
        scan.scan(watches)
    exact = [u.split("search_text=")[1].split("&")[0] for u in site.read_urls if "%20" in u]
    assert exact == ["patagonia%20r1", "patagonia%20r2", "patagonia%20r1"]


def test_empty_watch_list_reads_nothing():
    site = Site([], {})
    scanner(site)[0].scan([])
    assert site.read_urls == []


def test_no_readable_search_counts_as_blocked():
    with pytest.raises(VintedBlocked):
        scanner(Site(None, {}))[0].scan([watch("patagonia r1")])


class FakeDriver:
    def __init__(self, answer):
        self.answer = answer

    def execute_async_script(self, _script, _url):
        return self.answer


@pytest.mark.parametrize("answer,expected", [([200, "page"], "page"), ([404, "gone"], None), ([410, "gone"], None)])
def test_read_page(answer, expected):
    assert vinted_live.read_page(FakeDriver(answer), "u") == expected


@pytest.mark.parametrize("status", [0, 403, 429, 500])
def test_read_page_refused(status):
    with pytest.raises(VintedBlocked, match=str(status)):
        vinted_live.read_page(FakeDriver([status, "no"]), "u")


def test_retry_wait_grows_after_quick_failures_and_resets_after_a_long_run():
    pytest.importorskip("apscheduler")
    pytest.importorskip("fastapi")
    from server import retry_wait
    assert retry_wait(failures=0) == 1
    assert [retry_wait(failures=n) for n in (1, 2, 3, 9)] == [30, 60, 120, 600]


def test_page_is_reloaded_before_every_scan_so_chrome_memory_stays_flat(monkeypatch):
    now, steps = [0.0], []
    monkeypatch.setattr(vinted_live.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(vinted_live.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))

    class Driver:
        def get(self, url):
            steps.append(url)

    class Live:
        def scan(self, watches):
            steps.append(watches)

    vinted_live.keep_scanning(Driver(), Live(), lambda: ["w"], ends=30)
    assert steps == ["https://www.vinted.co.uk/robots.txt", ["w"]] * 2
