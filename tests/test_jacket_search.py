import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'workers'))
from jacket_search import preset, typo_search
from vinted_watchlist import handle_message, screen_watch
from supabase_backup import format_alert
import pytest


@pytest.fixture(autouse=True)
def all_jacket_rules(monkeypatch):
    monkeypatch.setenv('VINTED_JACKET_RULES', 'all')


def test_only_barbour_rules_apply_unless_all_are_switched_on(monkeypatch):
    monkeypatch.delenv('VINTED_JACKET_RULES')
    assert 'Est. profit' not in next(results('Patagonia down sweater jacket'))
    assert 'Est. profit' not in next(results('Barbour Bedale wax jacket'))
    assert not list(results('Barbour Bedale wax jacket', condition='Good'))
    assert not list(results('Barbour vintage Bedale jacket'))


def results(title, price=3000, **fields):
    fields.setdefault('condition', 'Very good')
    listing = dict(title=title, priceMinor=price, currency='GBP', publishedAtMs=990000,
                   source='vinted_uk', url='https://example.org/item', **fields)
    for watch in preset():
        match = screen_watch(listing, watch, 1000000)
        if match['eligibleForNotify']:
            yield format_alert(listing, match)


def test_swap_and_restore():
    old = [{'query': 'custom', 'max_price_minor': 550, 'legacy': True}]
    state = dict(items=old, pending='remove', offset=90)
    handle_message(state, '/jackets')
    assert len(state['items']) == 18
    assert state['pending'] is None
    assert typo_search(state['items'])['query'] in ('patigonia', 'patagona', 'barbor', 'babour')
    handle_message(state, '/jackets')
    handle_message(state, '/undo_jackets')
    assert state == dict(items=old, pending=None, offset=90)


@pytest.mark.parametrize('title', [
    'Patagonia H2NO', 'Patigonia H2N0', 'Patagonia ski jacket',
    'Patagonia jacket', 'Patagonia nano-puff puffer', 'Patagonia MicroPuff padded jacket',
    'Barbor Bedale wax coat', 'Patagonia Retro-X fleece',
])
def test_include(title):
    assert 'Est. profit' in next(results(title))


@pytest.mark.parametrize('title', [
    'Patagonia vintage fleece jacket', 'Patagonia vintage Synchilla',
    'Patagonia puffer jacket', 'Patagonia down sweater jacket', 'Patagonia DAS parka jacket',
    'Patagonia Better Sweater jacket', 'Barbour vintage Bedale', 'Barbour Spey gilet',
    'Patagonia ski jacket kids', 'Barbour Bedale hood only', 'Patagonia H2NO damaged',
    'Patagonia nano puff vest', 'Barbour wax bag',
])
def test_exclude(title):
    assert not list(results(title))


def test_recognition_and_limits():
    assert '£55.00' in next(results('Barbour Bedale coat', 3500, description='olive'))
    assert not list(results('Barbour Bedale wax jacket', 4501))
    assert not list(results('Patagonia Synchilla jacket', 3501))
    assert not list(results('Patagonia H2NO jacket', 5001))

    assert not list(results('Patagonia nanopuff jacket', 4501))
    assert 'H2NO' in next(results('Patagonia H2NO jacket', description='no damage'))
    assert not list(results('Barbour Bedale hood'))


def test_cycle_keeps_primary_searches_and_deduplicates(monkeypatch):
    import run_cycle
    import vinted_watchlist
    state = {'items': [], 'offset': 1}
    handle_message(state, '/jackets')
    monkeypatch.setattr(run_cycle, 'require_env', lambda key: None)
    monkeypatch.setenv('VINTED_POLL_TELEGRAM', '0')
    monkeypatch.setattr(vinted_watchlist, 'configured_state', lambda: (None, state))
    calls, captured = [], []

    def scrape(**config):
        calls.append(config['query'])
        assert not config['strict_target_only']
        listing = dict(source='vinted_uk', listingId='1', title='Patagonia H2NO jacket',
                       currency='GBP', priceMinor=4000, publishedAtMs=990000)
        return {'listings': [listing], 'stats': {}}

    def store(kind, listings, **kwargs):
        captured.extend(listings)
        return {}

    monkeypatch.setattr(run_cycle, 'scrape_vinted_listings_with_stats', scrape)
    monkeypatch.setattr(run_cycle, 'run_supabase', store)
    assert run_cycle.main() == 0
    assert len(calls) == 19
    assert {'patagonia h2no', 'patagonia ski jacket', 'patagonia jacket'} <= set(calls)
    assert len(captured) == 1
    assert len(captured[0]['_watches']) == 18
    assert not {'barbour wax', 'barbour waxed', 'barbour cropped'}.intersection(calls)
    assert screen_watch(captured[0], state['items'][0], 1000000)['eligibleForNotify']


def test_menu_conflict_does_not_stop_saved_searches(monkeypatch):
    from unittest.mock import Mock
    import run_cycle
    import vinted_watchlist as menu
    monkeypatch.setenv('VINTED_POLL_TELEGRAM', '1')
    monkeypatch.setattr(run_cycle, 'require_env', lambda key: None)
    monkeypatch.setattr(menu, 'configured_state', lambda: (None, {'items': preset()}))
    poll = Mock(side_effect=menu.PollConflict('conflict'))
    monkeypatch.setattr(menu, 'poll_updates', poll)
    scrape = Mock(return_value={'listings': [], 'stats': {}})
    monkeypatch.setattr(run_cycle, 'scrape_vinted_listings_with_stats', scrape)
    assert run_cycle.main() == 0
    assert scrape.call_count == 19
    poll.assert_called_once()
    poll.side_effect = menu.PollError('authorization')
    with pytest.raises(menu.PollError):
        run_cycle.main()


@pytest.mark.parametrize('condition', ['Very good', ' VERY  GOOD condition ', 'New without tags',
                                       'New with tags', '1', '2', '6'])
def test_barbour_minimum(condition):
    assert list(results('Barbour Bedale jacket', condition=condition))


@pytest.mark.parametrize('condition', [None, '', 'Good', 'Good condition', 'Satisfactory',
                                       '3', '4', '12', 'Like new', 'not very good'])
def test_barbour_below_minimum(condition):
    assert not list(results('Barbour Bedale jacket very good', condition=condition))
    assert not list(results('Babour Spey jacket', condition=condition))
    assert list(results('Patagonia H2NO jacket', condition=condition))


def test_search_statuses_and_item_page():
    from vinted_scraper import search_conditions, define_criteria_query
    from vinted_draft import item_condition
    import json
    for query in ['Barbour Ashby', 'barbor', 'babour']:
        params = define_criteria_query(condition=search_conditions(query))
        assert 'status[]=3' not in params
        assert all(f'status[]={i}' in params for i in [1, 2, 6])
    assert 'good condition' in search_conditions('patagonia jacket')
    status = '{"code":"status","data":{"value":"Very good"}}'
    assert item_condition('self.__next_f.push([1,' + json.dumps(status) + '])') == 'Very good'
    assert item_condition('Very good condition') is None


@pytest.mark.parametrize('title, fields', [
    ('Barbour waxed bucket hats', {}),
    ('Barbour Bedale wool scarves', {'category': 'Jackets'}),
    ('Barbour Bedale jacket replacement hood', {}),
    ('Barbour wax jacket', {'description': 'Looks like a Bedale'}),
    ('Barbour International hoodie', {}),
    ('Barbour International jacket', {}),
    ('Barbour Bedale jacket', {'category': 'Hats'}),
    ('Barbour Bedale jacket', {'description': 'No holes, minor staining'}),
    ('Barbour Beaufort jacket', {'description': 'Missing zip pull and needs rewaxing'}),
])
def test_barbour_requires_named_outerwear_without_defects(title, fields):
    assert not list(results(title, **fields))
    listing = dict(title=title, condition='Very good', currency='GBP', priceMinor=3000,
                   publishedAtMs=990000, **fields)
    manual = {'query': 'barbour', 'max_price_minor': 5000}
    assert not screen_watch(listing, manual, 1000000)['isMatch']


def test_barbour_modelled_outerwear_with_condition_evidence():
    assert list(results('Barbour Bedale jacket with detachable hood', description='No holes or tears'))
    assert list(results('Barbour Ashby', category='Jackets'))
    assert list(results('Barbour Beaufort wax jacket', price=4000))
    assert not list(results('Barbour Beaufort wax jacket', price=4001))
    assert not list(results('Barbour Spey wax jacket'))
    assert not list(results('Barbour International wax jacket'))
