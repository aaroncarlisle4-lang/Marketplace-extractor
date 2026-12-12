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
