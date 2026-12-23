import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from listing_sync import ebay_rows_for, plan, remember, vinted_sold  # noqa: E402

URL = "https://www.vinted.co.uk/items/555-patagonia-fleece"


def paired(**extra):
    pairs = remember({}, "/draft", URL, {"id": 9001, "title": "Patagonia fleece M"})
    pairs = remember(pairs, "/ebay-draft", URL, {"id": "77", "title": "Patagonia fleece M"})
    return {"555": {**pairs["555"], **extra}}


def vinted(state="active", **extra):
    item = {"id": 9001, "is_draft": False, "is_closed": False, "is_reserved": False, "is_hidden": False,
            "item_closing_action": None}
    if state == "sold":
        item.update(is_closed=True, item_closing_action="sold")
    return {**item, **extra}


def ebay(item_id="123456789012", text="Patagonia fleece M\nV555\n£46.00"):
    return {"item_id": item_id, "text": text}


def test_both_drafts_of_one_source_item_are_linked_without_changing_the_old_pairs():
    before = {}
    pairs = remember(before, "/draft", URL, {"id": 9001, "title": "T"})
    pairs = remember(pairs, "/ebay-draft", URL, {"id": "77", "title": "T"})
    assert before == {}
    assert pairs["555"] == {"vinted_id": 9001, "ebay_draft_id": "77", "ebay_title": "T", "sku": "V555"}


def test_only_a_sold_vinted_item_counts_as_sold_never_a_reserved_one():
    assert vinted_sold(vinted("sold"))
    assert not vinted_sold(vinted(is_reserved=True))
    assert not vinted_sold(vinted(is_closed=True, item_closing_action="deleted"))


def test_sold_on_vinted_ends_the_live_ebay_copy():
    assert plan(paired(), [vinted("sold")], active=[ebay()], sold=[]) == [("end_ebay", "555", "123456789012")]


def test_sold_on_ebay_hides_the_live_vinted_copy():
    assert plan(paired(), [vinted()], active=[], sold=[ebay()]) == [("hide_vinted", "555", 9001)]


def test_nothing_happens_while_both_are_still_for_sale_or_only_reserved():
    assert plan(paired(), [vinted(is_reserved=True)], active=[ebay()], sold=[]) == []


def test_sold_on_both_only_tells_the_owner():
    assert plan(paired(), [vinted("sold")], active=[], sold=[ebay()]) == [("both_sold", "555", None)]


def test_a_finished_or_half_made_pair_is_left_alone():
    assert plan(paired(done="ebay ended"), [vinted("sold")], active=[ebay()], sold=[]) == []
    half = {"555": {k: v for k, v in paired()["555"].items() if k == "vinted_id"}}
    assert plan(half, [vinted("sold")], active=[ebay()], sold=[]) == []


def test_an_unpublished_or_already_hidden_vinted_copy_is_not_touched():
    assert plan(paired(), [vinted(is_draft=True)], active=[], sold=[ebay()]) == []
    assert plan(paired(), [vinted(is_hidden=True)], active=[], sold=[ebay()]) == []


def test_ebay_rows_match_by_custom_label_or_title_but_never_another_item():
    pair = paired()["555"]
    assert ebay_rows_for(pair, [ebay(text="Other\nV5550")], paired()) == []
    assert ebay_rows_for(pair, [ebay(text="Something\nV555\n£1")], paired()) == [ebay(text="Something\nV555\n£1")]
    assert ebay_rows_for(pair, [ebay(text="Patagonia fleece M\n£46")], paired()) == [ebay(text="Patagonia fleece M\n£46")]


def test_a_title_shared_by_two_open_pairs_is_not_enough_to_act_on():
    pairs = {**paired(), "666": {**paired()["555"], "sku": "V666", "vinted_id": 9002, "ebay_draft_id": "78"}}
    assert ebay_rows_for(pairs["555"], [ebay(text="Patagonia fleece M\n£46")], pairs) == []


def test_an_ebay_sale_still_awaiting_payment_or_cancelled_is_not_a_sale():
    assert plan(paired(), [vinted()], active=[], sold=[ebay(text="V555\nAwaiting payment")]) == []
    assert plan(paired(), [vinted()], active=[], sold=[ebay(text="V555\nCancelled")]) == []


def run_sync(monkeypatch, tmp_path, live, vinted_items, active=(), sold=()):
    import contextlib
    import threading
    import types

    import ebay_lister
    import listing_sync
    from listing_sync import save_pairs, sync_once

    done, sent = [], []
    monkeypatch.setattr(listing_sync, "_ebay_tab", contextlib.nullcontext)
    monkeypatch.setattr(listing_sync, "_vinted_items", lambda seller: vinted_items)
    monkeypatch.setattr(listing_sync, "_ebay_rows", lambda tab, url: list(active if "active" in url else sold))
    monkeypatch.setattr(listing_sync, "_end_ebay", lambda tab, item_id: done.append(("end", item_id)))
    monkeypatch.setattr(listing_sync, "_hide_vinted", lambda seller, item_id: done.append(("hide", item_id)))
    seller = types.SimpleNamespace(_ebay_lock=threading.Lock(), _telegram=sent.append)
    path = str(tmp_path / "pairs.json")
    if not (tmp_path / "pairs.json").exists():
        save_pairs(paired(), path)
    sync_once(seller, live=live, pairs_file=path)
    return done, sent, listing_sync.load_pairs(path)


def test_test_mode_never_delists_and_tells_the_owner_only_once(monkeypatch, tmp_path):
    for expected_messages in (1, 0):
        done, sent, pairs = run_sync(monkeypatch, tmp_path, False, [vinted("sold")], active=[ebay()])
        assert (done, len(sent)) == ([], expected_messages)
    assert not pairs["555"].get("done")


def test_live_mode_ends_the_ebay_copy_once_and_tells_the_owner(monkeypatch, tmp_path):
    done, sent, pairs = run_sync(monkeypatch, tmp_path, True, [vinted("sold")], active=[ebay()])
    assert done == [("end", "123456789012")]
    assert "ended" in sent[0] and pairs["555"]["done"]
    assert run_sync(monkeypatch, tmp_path, True, [vinted("sold")], active=[ebay()])[0] == []


def test_live_mode_hides_the_vinted_copy_after_an_ebay_sale(monkeypatch, tmp_path):
    done, sent, _ = run_sync(monkeypatch, tmp_path, True, [vinted()], sold=[ebay()])
    assert done == [("hide", 9001)] and "hidden" in sent[0]


def test_no_open_pairs_means_no_account_calls(monkeypatch, tmp_path):
    import listing_sync

    monkeypatch.setattr(listing_sync, "_vinted_items", lambda seller: (_ for _ in ()).throw(AssertionError("called")))
    assert listing_sync.sync_once(None, pairs_file=str(tmp_path / "none.json")) == []


PARENT = "https://www.vinted.co.uk/items/777-north-face-jacket"


def resold(**extra):
    pairs = remember({}, "/resell-draft", PARENT, {"id": "88", "title": "North Face jacket L"})
    return {k: {**p, **extra} for k, p in pairs.items()}


def test_a_resell_draft_is_linked_to_its_vinted_parent_apart_from_own_pairs():
    pairs = remember(paired(), "/resell-draft", URL, {"id": "88", "title": "T"})
    assert pairs["555"]["vinted_id"] == 9001
    assert pairs["r555"] == {"kind": "resell", "parent_url": URL, "ebay_draft_id": "88", "ebay_title": "T", "sku": "V555"}


def test_parent_status_reads_the_parent_item_not_the_similar_items_on_its_page():
    from listing_sync import parent_status

    page = ('{"id":111,"is_closed":false,"item_closing_action":null}'
            '{"id":777,"title":"x","is_closed":true,"item_closing_action":"sold"}')
    assert parent_status(200, page, "777") == "sold"
    assert parent_status(200, page.replace('true,"item_closing_action":"sold"', 'false,"item_closing_action":null'), "777") == "active"
    assert parent_status(200, page.replace('"sold"', '"deleted"'), "777") == "gone"
    assert parent_status(404, "", "777") == "gone"


def test_parent_status_refuses_to_guess():
    import pytest
    from listing_sync import parent_status

    for status, page in ((200, "<html>no data</html>"), (403, ""), (500, "")):
        with pytest.raises(RuntimeError):
            parent_status(status, page, "777")


def test_parent_sold_or_gone_on_vinted_ends_the_ebay_child():
    for state in ("sold", "gone"):
        assert plan(resold(), [], active=[ebay(text="North Face jacket L\n£50")], sold=[], parents={"r777": state}) == [
            ("end_ebay", "r777", "123456789012")]


def test_parent_still_for_sale_leaves_the_child_alone():
    assert plan(resold(), [], active=[ebay(text="North Face jacket L")], sold=[], parents={"r777": "active"}) == []


def test_child_sold_on_ebay_tells_the_owner_to_buy_the_parent():
    assert plan(resold(), [], active=[], sold=[ebay(text="North Face jacket L")], parents={"r777": "active"}) == [
        ("buy_on_vinted", "r777", PARENT)]


def test_live_sync_reports_buy_on_vinted_without_buying(monkeypatch, tmp_path):
    import listing_sync

    monkeypatch.setattr(listing_sync, "_parent_states", lambda seller, pairs: {"r777": "active"})
    listing_sync.save_pairs(resold(), str(tmp_path / "pairs.json"))
    done, sent, pairs = run_sync(monkeypatch, tmp_path, True, [], sold=[ebay(text="North Face jacket L")])
    assert done == [] and PARENT in sent[0] and "Sold on eBay" in sent[0] and pairs["r777"]["done"]


def _my_ebay_row(item_id, title, status):
    """Row text as My eBay really shows it (captured from the Unsold page on 2026-12-15)."""
    return {"item_id": item_id, "text": f"{title}\n{title}\nItem number: {item_id}\n£999.00 Buy It Now\nOr Best Offer\n"
                                        f"+ postage (buyer pays £11.95)\n{status}\n0\nviews\n0\nwatchers"}


def test_a_sale_in_my_ebays_real_row_format_tells_the_owner_to_buy_the_parent():
    pairs = remember({}, "/resell-draft", URL, {"id": "77", "title": "TEST LISTING Patagonia fleece blue medium"})
    sold = [_my_ebay_row("198870951881", "TEST LISTING Patagonia fleece blue medium", "Sold 15 Dec")]
    assert plan(pairs, [], [], sold) == [("buy_on_vinted", "r555", URL)]


def test_the_ebay_item_number_is_learned_once_the_listing_is_live():
    from listing_sync import learn_item_ids

    pairs = paired()
    learned = learn_item_ids(pairs, [ebay("198870951881", "Patagonia fleece M\n£46.00")])
    assert learned["555"]["ebay_item_id"] == "198870951881"
    assert "ebay_item_id" not in pairs["555"]
    assert learn_item_ids(learned, []) == learned


def test_after_learning_the_number_a_renamed_listing_is_still_matched():
    pair = paired(ebay_item_id="198870951881")["555"]
    renamed = ebay("198870951881", "Vintage Patagonia fleece, owner edited the title\n£40.00")
    assert ebay_rows_for(pair, [renamed, ebay("111111111111", "Other")], {"555": pair}) == [renamed]


def test_heartbeat_is_sent_once_a_day_from_nine():
    from datetime import datetime

    from listing_sync import heartbeat_due

    assert not heartbeat_due(datetime(2026, 12, 16, 8, 59), None)
    assert heartbeat_due(datetime(2026, 12, 16, 9, 0), None)
    assert not heartbeat_due(datetime(2026, 12, 16, 15, 0), "2026-12-16")
    assert heartbeat_due(datetime(2026, 12, 17, 9, 5), "2026-12-16")


def test_every_ebay_draft_from_an_alert_also_watches_its_vinted_original():
    pairs = remember({}, "/ebay-draft", URL, {"id": "77", "title": "Patagonia fleece M"})
    assert pairs["r555"] == {"kind": "resell", "parent_url": URL, "ebay_draft_id": "77",
                             "ebay_title": "Patagonia fleece M", "sku": "V555"}


def test_two_watches_on_the_same_ebay_draft_still_match_it_by_title():
    pairs = paired()
    pairs = remember(pairs, "/ebay-draft", URL, {"id": "77", "title": "Patagonia fleece M"})
    row = ebay("198870951881", "Patagonia fleece M\n£46.00")
    assert ebay_rows_for(pairs["r555"], [row], pairs) == [row]
    assert ebay_rows_for(pairs["555"], [row], pairs) == [row]


def test_vinted_originals_are_only_checked_once_their_ebay_copy_is_live(monkeypatch, tmp_path):
    import listing_sync

    asked = []
    monkeypatch.setattr(listing_sync, "_parent_states", lambda seller, pairs: asked.append(sorted(pairs)) or {})
    listing_sync.save_pairs({**resold(), **remember({}, "/resell-draft", URL, {"id": "99", "title": "Unlisted draft"})},
                            str(tmp_path / "pairs.json"))
    run_sync(monkeypatch, tmp_path, True, [], active=[ebay(text="North Face jacket L")])
    assert asked == [["r777"]]


def test_no_vinted_page_is_opened_while_no_ebay_copy_is_live(monkeypatch, tmp_path):
    import listing_sync

    monkeypatch.setattr(listing_sync, "_parent_states", lambda seller, pairs: pytest.fail("Vinted page opened"))
    listing_sync.save_pairs(resold(), str(tmp_path / "pairs.json"))
    assert run_sync(monkeypatch, tmp_path, True, [])[0] == []


def test_a_paid_sale_row_with_a_cancel_order_button_is_still_a_sale():
    pairs = remember({}, "/resell-draft", URL, {"id": "77", "title": "TEST LISTING Patagonia fleece blue medium"})
    row = _my_ebay_row("198870951881", "TEST LISTING Patagonia fleece blue medium", "Paid 16 Dec\nPost by 18 Dec\nCancel order\nMore actions")
    assert plan(pairs, [], [], [row]) == [("buy_on_vinted", "r555", URL)]


def test_a_cancelled_or_unpaid_sale_is_still_ignored():
    pairs = remember({}, "/resell-draft", URL, {"id": "77", "title": "T"})
    for status in ("Cancelled", "Order cancelled", "Cancellation requested", "Awaiting payment", "Canceled"):
        assert plan(pairs, [], [], [_my_ebay_row("1", "T", status)]) == [], status


def test_a_live_listing_missing_from_active_twice_is_reported_once():
    from listing_sync import vanished

    pairs = {k: {**p, "ebay_item_id": "198870951881"} for k, p in resold().items()}
    pairs, tell = vanished(pairs, active=[], sold=[])
    assert tell == []  # one missed read could be a page glitch
    pairs, tell = vanished(pairs, active=[], sold=[])
    assert tell == ["r777"]
    assert vanished(pairs, active=[], sold=[])[1] == []


def test_a_listing_seen_again_resets_and_one_never_live_is_ignored():
    from listing_sync import vanished

    pairs = {k: {**p, "ebay_item_id": "198870951881"} for k, p in resold().items()}
    pairs, _ = vanished(pairs, active=[], sold=[])
    pairs, tell = vanished(pairs, active=[ebay("198870951881", "North Face jacket L")], sold=[])
    assert tell == [] and not pairs["r777"].get("missing")
    assert vanished(resold(), active=[], sold=[])[1] == []


def test_sync_keeps_running_when_a_pass_and_its_warning_both_fail(monkeypatch):
    import types

    import listing_sync

    passes = []

    def failing_pass(seller):
        passes.append(1)
        if len(passes) == 3:
            raise KeyboardInterrupt  # ends the test loop
        raise RuntimeError("Chrome not up yet")

    def broken_telegram(text):
        raise OSError("no network")

    monkeypatch.setattr(listing_sync, "sync_once", failing_pass)
    monkeypatch.setattr(listing_sync.time, "sleep", lambda s: None)
    with pytest.raises(KeyboardInterrupt):
        listing_sync.sync_forever(types.SimpleNamespace(_telegram=broken_telegram))
    assert len(passes) == 3


def test_a_failure_while_the_phone_is_offline_says_so_in_plain_words():
    from listing_sync import _why

    assert "phone's Tailscale is offline" in _why(RuntimeError("page"), link_up=lambda: False)
    assert "page odd" in _why(RuntimeError("page odd"), link_up=lambda: True)
