import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from vinted_seller import check_session  # noqa: E402


def test_warns_once_when_signing_back_in_fails_and_again_after_a_later_sign_out():
    sent, attempts = [], []
    warned = False
    for signed_in in (True, False, False, True, False):
        warned = check_session(signed_in, warned, sent.append, lambda: attempts.append(1) or False)
    assert (len(sent), len(attempts)) == (2, 2)
    assert "phone" in sent[0].lower()


def test_signs_back_in_quietly_when_it_works():
    sent = []
    assert check_session(False, False, sent.append, lambda: True) is False
    assert sent == []


def test_rewrite_keeps_trying_the_next_model_until_one_writes_the_text(monkeypatch):
    from vinted_seller import _complete

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    tried = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "new text"}}]}

    def post(url, **kwargs):
        tried.append(kwargs["json"]["model"])
        if len(tried) < 3:
            raise TimeoutError("busy")
        return Reply()

    assert _complete("p", post=post) == "new text"
    assert len(tried) == 3


def test_photos_are_fetched_together_but_kept_in_listing_order():
    import threading
    import time as t

    from vinted_seller import _fetch_all

    running, peak, lock = [0], [0], threading.Lock()

    def fetch(url):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        t.sleep(0.05)
        with lock:
            running[0] -= 1
        return url.upper()

    assert _fetch_all(["a", "b", "c", "d"], fetch) == ["A", "B", "C", "D"]
    assert peak[0] > 1


def test_both_drafts_of_one_item_share_a_single_ai_rewrite():
    from vinted_seller import shared_rewrite

    calls = []

    def rewrite(item):
        calls.append(item["title"])
        return {**item, "title": "New"}

    item = {"title": "Old"}
    first = shared_rewrite("https://www.vinted.co.uk/items/1", item, rewrite).result()
    second = shared_rewrite("https://www.vinted.co.uk/items/1", item, rewrite).result()
    assert first["title"] == second["title"] == "New"
    assert calls == ["Old"]


def test_a_model_that_stalls_past_its_time_limit_is_skipped(monkeypatch):
    import time as t

    from vinted_seller import _complete

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    tried = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "fast text"}}]}

    def post(url, **kwargs):
        tried.append(kwargs["json"]["model"])
        if len(tried) == 1:
            t.sleep(2)  # free models can keep the connection open long past any read timeout
        return Reply()

    started = t.monotonic()
    assert _complete("p", post=post, limit=0.2) == "fast text"
    assert t.monotonic() - started < 1.5

