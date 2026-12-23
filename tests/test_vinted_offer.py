import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'workers'))
from vinted_offer import claim_offer, offer_price, seller_id
from vinted_watchlist import screen_watch


def test_offer_is_fifteen_percent_under_asking_rounded_down_to_the_penny():
    assert offer_price('40.00') == '34.00'
    assert offer_price('25.99') == '22.09'


def test_five_offers_a_day_then_none_until_tomorrow():
    log = {}
    for n in range(5):
        log, reason = claim_offer(log, f'item{n}', '2026-12-16')
        assert reason is None
    _, reason = claim_offer(log, 'item5', '2026-12-16')
    assert reason == 'daily limit of 5 offers reached'
    _, reason = claim_offer(log, 'item5', '2026-12-17')
    assert reason is None


def test_never_offers_twice_on_the_same_item():
    log, _ = claim_offer({}, 'item1', '2026-12-16')
    _, reason = claim_offer(log, 'item1', '2026-12-17')
    assert reason == 'already offered on this item'


def test_seller_is_the_member_on_the_item_page_who_is_not_me():
    html = '<a href="/member/122912121">me</a><a href="/member/145730366-jo">seller</a>'
    assert seller_id(html, me=122912121) == 145730366


def test_custom_watch_matches_ask_for_an_automatic_offer_but_misses_do_not():
    watch = {'query': 'barbour bedale', 'max_price_minor': 4000}
    listing = {'title': 'Barbour Bedale jacket', 'priceMinor': 3500, 'currency': 'GBP', 'publishedAtMs': 990000,
               'condition': 'Very good'}
    assert screen_watch(listing, watch, 1000000)['autoOffer'] is True
    assert screen_watch({**listing, 'priceMinor': 4500}, watch, 1000000)['autoOffer'] is False


def test_offer_reply_says_what_was_offered_and_how_many_are_left():
    from vinted_watchlist import offer_reply
    assert offer_reply({'offered': '34.00', 'asking': '40.00', 'left': 4}) == '💸 Offered £34.00 (asking £40.00, 15% off). 4 offers left today.'
    assert offer_reply({'skipped': 'daily limit of 5 offers reached'}) == 'No offer sent: daily limit of 5 offers reached.'


def test_send_offer_submits_15_percent_under_to_the_seller():
    from vinted_offer import send_offer
    submitted = []
    html = '<a href="/member/1">me</a><a href="/member/2">seller</a>'
    log, result = send_offer(item_id='555', asking='40.00', html=html, me=1,
                             submit=lambda seller, price: submitted.append((seller, price)), log={}, today='2026-12-16')
    assert submitted == [(2, '34.00')]
    assert result == {'offered': '34.00', 'asking': '40.00', 'left': 4}
    assert log['items'] == ['555']


def test_send_offer_over_the_daily_limit_calls_nothing():
    from vinted_offer import send_offer
    full = {'day': '2026-12-16', 'count': 5, 'items': []}
    log, result = send_offer(item_id='555', asking='40.00', html='', me=1,
                             submit=lambda *a: (_ for _ in ()).throw(AssertionError('called Vinted')), log=full, today='2026-12-16')
    assert result == {'skipped': 'daily limit of 5 offers reached'} and log == full


def test_only_barbour_watches_make_automatic_offers():
    watch = {'query': 'Patagonia jacket', 'max_price_minor': 5000}
    listing = {'title': 'Patagonia jacket', 'priceMinor': 3500, 'currency': 'GBP', 'publishedAtMs': 990000}
    assert screen_watch(listing, watch, 1000000)['autoOffer'] is False
