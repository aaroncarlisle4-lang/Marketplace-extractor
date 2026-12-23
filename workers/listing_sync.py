"""Keep the Vinted and eBay copies of one item in sync: when one sells, take the other down.

Pairs are recorded when the Telegram buttons make the drafts (vinted_seller's handler calls remember()).
Every few minutes sync_once() reads the owner's own accounts and acts only on a certain sale:
Vinted item closed as 'sold', or an eBay row on the Sold listings page that is not awaiting payment.
Until LISTING_SYNC_LIVE=1 it only tells the owner what it would do.
"""
import json
import os
import re
import time
from contextlib import contextmanager

PAIRS_FILE = "/data/listing-pairs.json"
VINTED_USER = "122912121"
# This account has no Seller Hub (/sh/lst redirects to /sh/landing), so read My eBay.
EBAY_ACTIVE = "https://www.ebay.co.uk/mys/active"
EBAY_SOLD = "https://www.ebay.co.uk/mys/sold"
_NOT_A_SALE = re.compile(r"awaiting payment|cancell?ed|cancellation", re.I)  # status words only: paid rows carry a "Cancel order" button
_ROWS = """[...new Map([...document.querySelectorAll('a[href*="/itm/"]')]
  .map(a => [a, a.closest('div.columns, tr')]).filter(([a, r]) => r)
  .map(([a, r]) => [r, {item_id: (a.href.match(/\\/itm\\/(?:[^/?]+\\/)?(\\d{9,})/) || [])[1], text: r.innerText}])).values()]
  .filter(row => row.item_id)"""


def remember(pairs, path, listing_url, result):
    source_id = re.search(r"/items/(\d+)", listing_url).group(1)
    if path in ("/resell-draft", "/ebay-draft"):  # parent: someone else's Vinted item; child: the owner's eBay copy
        pairs = {**pairs, f"r{source_id}": {"kind": "resell", "parent_url": listing_url, "ebay_draft_id": result["id"],
                                            "ebay_title": result["title"][:80], "sku": f"V{source_id}"}}
        if path == "/resell-draft":
            return pairs
    pair = dict(pairs.get(source_id, {}), sku=f"V{source_id}")
    if path == "/draft":
        pair["vinted_id"] = result["id"]
    else:
        pair.update(ebay_draft_id=result["id"], ebay_title=result["title"][:80])
    return {**pairs, source_id: pair}


def vinted_sold(item):
    return bool(item.get("is_closed")) and item.get("item_closing_action") == "sold"


def _open(pairs):
    return {k: p for k, p in pairs.items() if not p.get("done") and p.get("ebay_draft_id")
            and (p.get("vinted_id") or p.get("kind") == "resell")}


def parent_status(status, html, item_id):
    """'gone' (deleted, or closed for any reason), 'sold', or 'active'; raises rather than guess."""
    if status == 404:
        return "gone"
    if status != 200:
        raise RuntimeError(f"Vinted item {item_id} answered {status}")
    for found in re.finditer(rf'\\?"id\\?":{item_id}\b', html):
        state = re.search(r'\\?"is_closed\\?":(true|false),\\?"item_closing_action\\?":\\?"?(\w+)',
                          html[found.end():found.end() + 4000])
        if state:
            closed, action = state.groups()
            return "active" if closed == "false" else ("sold" if action == "sold" else "gone")
    raise RuntimeError(f"Vinted item {item_id}: no status on its page")


def ebay_rows_for(pair, rows, pairs):
    """Custom label first; the title only when no other open pair has the same one."""
    sku = re.compile(rf"(?<![\w]){re.escape(pair['sku'])}(?![\w])")
    title = pair.get("ebay_title")
    # Two watches on one eBay draft (own copy + Vinted original) are still one listing.
    title_unique = title and len({p["ebay_draft_id"] for p in _open(pairs).values() if p.get("ebay_title") == title}) == 1
    return [r for r in rows if (pair.get("ebay_item_id") and r["item_id"] == pair["ebay_item_id"])
            or sku.search(r["text"]) or (title_unique and title in r["text"].splitlines())]


def learn_item_ids(pairs, active):
    """Remember each live listing's eBay item number (found by title once), so later title edits do not lose it."""
    learned = dict(pairs)
    for key, pair in _open(pairs).items():
        rows = [] if pair.get("ebay_item_id") else ebay_rows_for(pair, active, pairs)
        if len(rows) == 1:
            learned[key] = {**pair, "ebay_item_id": rows[0]["item_id"]}
    return learned


def vanished(pairs, active, sold):
    """Safety net that does not rely on reading the Sold page: a live listing missing from Active on two reads in a row."""
    out, tell = dict(pairs), []
    for key, pair in _open(pairs).items():
        if not pair.get("ebay_item_id") or pair.get("told_vanished"):
            continue
        if any(r["item_id"] == pair["ebay_item_id"] for r in active):
            out[key] = {k: v for k, v in pair.items() if k != "missing"}
            continue
        missing = pair.get("missing", 0) + 1
        out[key] = {**pair, "missing": missing}
        if missing >= 2:
            out[key]["told_vanished"] = True
            tell.append(key)
    return out, tell


UNLINKED = []  # live eBay listings no watch could match (e.g. the title was edited), shown in the daily message


def heartbeat_due(now, last_day):
    return now.hour >= 9 and now.date().isoformat() != last_day


def plan(pairs, vinted_items, active, sold, parents=None):
    by_id = {i["id"]: i for i in vinted_items}
    actions = []
    for source_id, pair in _open(pairs).items():
        if pair.get("kind") == "resell":
            if [r for r in ebay_rows_for(pair, sold, pairs) if not _NOT_A_SALE.search(r["text"])]:
                actions.append(("buy_on_vinted", source_id, pair["parent_url"]))
            elif (parents or {}).get(source_id) in ("sold", "gone"):
                actions += [("end_ebay", source_id, r["item_id"]) for r in ebay_rows_for(pair, active, pairs)[:1]]
            continue
        item = by_id.get(pair["vinted_id"])
        sold_on_ebay = [r for r in ebay_rows_for(pair, sold, pairs) if not _NOT_A_SALE.search(r["text"])]
        sold_on_vinted = item is not None and vinted_sold(item)
        if sold_on_vinted and sold_on_ebay:
            actions.append(("both_sold", source_id, None))
        elif sold_on_vinted:
            actions += [("end_ebay", source_id, r["item_id"]) for r in ebay_rows_for(pair, active, pairs)[:1]]
        elif sold_on_ebay and item and not (item.get("is_draft") or item.get("is_hidden") or item.get("is_closed")):
            actions.append(("hide_vinted", source_id, pair["vinted_id"]))
    return actions


def load_pairs(path=PAIRS_FILE):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_pairs(pairs, path=PAIRS_FILE):
    with open(path + ".tmp", "w") as f:
        json.dump(pairs, f, indent=1)
    os.replace(path + ".tmp", path)


# ---- the owner's accounts (signed-in Chromes in the seller container) ----

@contextmanager
def _vinted_tab(seller):
    """Own tab, so the drafter's first tab is never moved; closed afterwards."""
    with seller._lock:
        driver = seller._driver()
        driver.switch_to.new_window("tab")
        try:
            driver.get("https://www.vinted.co.uk/")  # API calls 401 until the page renews the access token
            seller._pause(3, 5)
            yield driver
        finally:
            driver.close()
            driver.switch_to.window(driver.window_handles[0])


def _vinted_items(seller):
    items, page = [], 1
    with _vinted_tab(seller) as driver:
        while page <= 5:
            data = seller._call(driver, "GET", f"{seller.API}/wardrobe/{VINTED_USER}/items?page={page}&per_page=96&order=relevance")
            items += data["items"]
            if page >= (data.get("pagination") or {}).get("total_pages", 1):
                return items
            page += 1
            seller._pause()
    return items


def _parent_states(seller, pairs):
    states = {}
    with _vinted_tab(seller) as driver:
        for key, pair in _open(pairs).items():
            if pair.get("kind") == "resell":
                item_id = re.search(r"/items/(\d+)", pair["parent_url"]).group(1)
                status, html = driver.execute_async_script(
                    "const [u, done] = arguments; fetch(u).then(async r => done([r.status, await r.text()])).catch(e => done([0, String(e)]));",
                    f"https://www.vinted.co.uk/items/{item_id}")
                states[key] = parent_status(status, html, item_id)
                seller._pause()
    return states


def _hide_vinted(seller, item_id):
    with _vinted_tab(seller) as driver:
        seller._call(driver, "PUT", f"{seller.API}/items/{item_id}/is_hidden", {"is_hidden": True})


@contextmanager
def _ebay_tab():
    """Own raw-CDP tab on the eBay Chrome (never chromedriver); closed afterwards."""
    import itertools
    import urllib.request

    import ebay_lister
    import websocket

    req = urllib.request.Request(f"{ebay_lister.CDP}/json/new?about:blank", method="PUT")
    target = json.load(urllib.request.urlopen(req, timeout=10))
    tab = ebay_lister._Tab.__new__(ebay_lister._Tab)
    tab.ws, tab.ids = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=90, suppress_origin=True), itertools.count(1)
    try:
        yield tab
    finally:
        tab.ws.close()
        urllib.request.urlopen(f"{ebay_lister.CDP}/json/close/{target['id']}", timeout=10)


def _ebay_rows(tab, url):
    tab.go(url)
    tab.wait_for("document.readyState === 'complete' && location.pathname.startsWith('/mys/')", 45)
    time.sleep(3)
    return tab.eval(_ROWS) or []


def _end_ebay(tab, item_id):
    """My eBay > Active: More options > End listing > confirm; then check the listing has left the Active list."""
    row = f"[...document.querySelectorAll('a[href*=\"/itm/{item_id}\"]')][0]?.closest('div.columns, tr')"
    listed = f"!!document.querySelector('a[href*=\"/itm/{item_id}\"]')"
    _ebay_rows(tab, EBAY_ACTIVE)
    tab.click(f"[...({row})?.querySelectorAll('button') || []].find(b => (b.getAttribute('aria-label') || '').startsWith('More options'))")
    time.sleep(2)
    tab.click(f"[...({row})?.querySelectorAll('button') || []].find(b => b.innerText.trim() === 'End listing')")
    time.sleep(3)
    tab.wait_for("/are you sure you want to end this listing/i.test(document.body.innerText)", 10)
    tab.click(f"(() => {{ const r = {row}; return [...document.querySelectorAll('button')]"
              ".find(b => b.offsetParent && b.innerText.trim() === 'End listing' && !(r && r.contains(b))); })()")
    for _ in range(3):
        time.sleep(5)
        _ebay_rows(tab, EBAY_ACTIVE)
        if not tab.eval(listed):
            return
    tab.snapshot("/data/ebay-end-fail.png")
    raise RuntimeError(f"eBay listing {item_id} still shows as active after ending it")


def sync_once(seller, live=None, pairs_file=PAIRS_FILE):
    pairs = load_pairs(pairs_file)
    if not _open(pairs):
        return []  # nothing to watch: no account calls at all
    live = os.getenv("LISTING_SYNC_LIVE") == "1" if live is None else live
    with seller._ebay_lock, _ebay_tab() as tab:
        active, sold = _ebay_rows(tab, EBAY_ACTIVE), _ebay_rows(tab, EBAY_SOLD)
    if learn_item_ids(pairs, active) != pairs:
        pairs = learn_item_ids(pairs, active)
        save_pairs(pairs, pairs_file)
    linked = {r["item_id"] for p in _open(pairs).values() for r in ebay_rows_for(p, active, pairs)}
    baseline_file = os.path.join(os.path.dirname(pairs_file), "ebay-baseline.json")
    if not os.path.exists(baseline_file):  # listings that were live before the bot existed are not its business
        save_pairs({r["item_id"]: True for r in active}, baseline_file)
    baseline = load_pairs(baseline_file)
    UNLINKED[:] = [r["text"].splitlines()[0] for r in active if r["item_id"] not in linked and r["item_id"] not in baseline]
    watching = _open(pairs).values()
    vinted_items = _vinted_items(seller) if any(p.get("kind") != "resell" for p in watching) else []
    # Only originals whose eBay copy is live matter; checking every unpublished draft would hammer Vinted.
    listed = {k: p for k, p in _open(pairs).items() if p.get("kind") == "resell" and ebay_rows_for(p, active, pairs)}
    parents = _parent_states(seller, listed) if listed else {}
    with seller._ebay_lock, _ebay_tab() as tab:
        actions = plan(pairs, vinted_items, active, sold, parents)
        acted = {source_id for _, source_id, _ in actions}
        checked, tell = vanished(pairs, active, sold)
        if checked != pairs:
            pairs = checked
            save_pairs(pairs, pairs_file)
        told = set()
        for key in (k for k in tell if k not in acted):
            pair = pairs[key]
            if pair["ebay_item_id"] in told:
                continue
            told.add(pair["ebay_item_id"])
            buy = f" If it sold, buy it now on Vinted: {pair['parent_url']}" if pair.get("kind") == "resell" else " If it sold, check its Vinted copy."
            seller._telegram(f"Your eBay listing {pair['ebay_item_id']} ({pair.get('ebay_title', '')}) is no longer live.{buy}")
        for kind, source_id, target in actions:
            title = pairs[source_id].get("ebay_title", source_id)
            if kind == "both_sold":
                seller._telegram(f"Sold on BOTH Vinted and eBay: {title}. Cancel one of the orders.")
                done = "sold on both"
            elif kind == "buy_on_vinted":  # notify only: never buys
                seller._telegram(f"Sold on eBay: {title} — buy it now on Vinted: {target}")
                done = "owner told to buy on Vinted"
            elif not live:
                if pairs[source_id].get("told") != kind:
                    seller._telegram(f"Sync (test mode) would {'end eBay ' if kind == 'end_ebay' else 'hide Vinted '}{target}: {title}")
                    pairs = {**pairs, source_id: {**pairs[source_id], "told": kind}}
                    save_pairs(pairs, pairs_file)
                continue
            elif kind == "end_ebay":
                _end_ebay(tab, target)
                why = "The Vinted original sold or was removed" if pairs[source_id].get("kind") == "resell" else "Sold on Vinted"
                seller._telegram(f"{why}, so the eBay listing {target} was ended: {title}")
                done = f"ebay {target} ended"
            else:
                _hide_vinted(seller, target)
                seller._telegram(f"Sold on eBay, so the Vinted listing {target} was hidden: {title}")
                done = f"vinted {target} hidden"
            pairs = {**pairs, source_id: {**pairs[source_id], "done": done}}
            save_pairs(pairs, pairs_file)
    return actions


def phone_link_up(get=None):
    """eBay is only ever reached through the owner's phone (Tailscale exit node on proxy 1056)."""
    import requests

    try:
        (get or requests.get)("https://www.ebay.co.uk/robots.txt", proxies={"https": "http://127.0.0.1:1056"}, timeout=20)
        return True
    except Exception:  # noqa: BLE001
        return False


def _why(err, link_up=phone_link_up):
    if not link_up():
        return ("your phone's Tailscale is offline, so eBay can't be reached. Open Tailscale on the phone and switch it on "
                "(set its battery use to Unrestricted so Android doesn't stop it).")
    return f"{str(err)[:200]}. Tell Claude if this repeats."


def sync_forever(seller, every_seconds=300, startup_delay=90):
    """Never returns: a failure (or a failed warning about it) must not stop future checks."""
    from datetime import datetime

    def tell(text):
        try:
            seller._telegram(text)
        except Exception as err:  # noqa: BLE001
            print(f"listing sync could not send Telegram: {err}", flush=True)

    time.sleep(startup_delay)  # let the eBay and Vinted Chromes start first
    failing, last_heartbeat = False, None
    while True:
        try:
            sync_once(seller)
            failing = False
            if heartbeat_due(datetime.now(), last_heartbeat):  # silence would otherwise look the same as a broken sync
                last_heartbeat = datetime.now().date().isoformat()
                unlinked = f"\nLive eBay listings NOT watched (title changed?): {'; '.join(UNLINKED)}" if UNLINKED else ""
                tell(f"Vinted/eBay sync OK: watching {len(_open(load_pairs()))} item(s).{unlinked}")
        except Exception as err:  # noqa: BLE001
            print(f"listing sync failed: {err}", flush=True)
            if not failing:
                tell(f"Vinted/eBay sync failed: {_why(err)} It keeps retrying.")
            failing = True
        time.sleep(every_seconds)
