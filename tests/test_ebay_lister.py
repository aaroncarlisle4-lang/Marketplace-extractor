import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from ebay_lister import uploads_received  # noqa: E402


def _sent(request_id, file_id):
    return {"method": "Network.requestWillBeSent", "params": {"requestId": request_id, "request": {
        "url": f"https://mach-100.ebay.com/ws/eBayISAPI.dll?EpsBasic&fileId={file_id}&fId=1&ar=/lstng"}}}


def _answered(request_id, status=200):
    return {"method": "Network.responseReceived", "params": {"requestId": request_id, "response": {"status": status}}}


def test_a_photo_counts_only_once_ebay_has_answered_its_upload():
    assert uploads_received([_sent("a", 0), _sent("b", 1), _answered("a")]) == 1


def test_a_retried_photo_counts_once_and_failed_answers_do_not_count():
    events = [_sent("a", 0), _answered("a", 500), _sent("b", 0), _answered("b"), _sent("c", 0), _answered("c"),
              _sent("x", 9), _answered("x", 500)]
    assert uploads_received(events) == 1


def test_other_page_requests_are_ignored():
    other = {"method": "Network.requestWillBeSent", "params": {"requestId": "z", "request": {"url": "https://www.ebay.co.uk/gh/x"}}}
    assert uploads_received([other, _answered("z")]) == 0
