import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'workers'))
from vinted_watchlist import handle_callback, handle_message, screen_watch, watch_conditions


class WatchlistTests(unittest.TestCase):
    def setUp(self):
        self.state = {'items': [], 'pending': None, 'offset': 0}

    def message(self, text):
        return handle_message(self.state, text)

    def test_add_list_remove_and_empty_stays_empty(self):
        self.message('Add item')
        self.message('Nike air max')
        self.assertIn('price', self.message('Nike air max').lower())
        self.message('£35.50')
        self.assertEqual(self.state['items'][0]['max_price_minor'], 3550)
        self.assertIn('Nike air max', self.message('Watch list'))
        self.message('Remove item')
        self.message('1')
        self.assertEqual(self.state['items'], [])

    def test_invalid_price_cancel_and_duplicates(self):
        self.message('Add item')
        self.message('Nike shoes')
        for invalid in ['0', '-1', 'nan', '5.001', 'abc']:
            self.message(invalid)
            self.assertEqual(self.state['items'], [])
        self.message('Cancel')
        self.assertIsNone(self.state['pending'])
        self.state['items'] = [{'query': 'Nike shoes', 'max_price_minor': 2000}]
        self.message('Add item')
        self.message('NIKE SHOES')
        self.assertIsNone(self.state['pending'])

    def test_custom_screen_requires_all_words_price_currency_and_freshness(self):
        watch = {'query': 'Nike air max', 'max_price_minor': 4000}
        listing = {'title': 'Nike Air Max shoes', 'priceMinor': 3500, 'currency': 'GBP', 'publishedAtMs': 990000}
        self.assertTrue(screen_watch(listing, watch, 1000000)['eligibleForNotify'])
        for changes in [{'title': 'Nike trainers'}, {'priceMinor': 4500}, {'currency': 'EUR'}, {'publishedAtMs': 0}]:
            self.assertFalse(screen_watch({**listing, **changes}, watch, 4000000)['eligibleForNotify'])

    def test_custom_watches_search_only_new_or_very_good_condition(self):
        self.assertEqual(watch_conditions({'query': 'barbour bedale', 'max_price_minor': 4000}),
                         ['new with tags', 'new without tags', 'very good condition'])

    def test_non_barbour_custom_watches_still_allow_good_condition(self):
        self.assertIn('good condition', watch_conditions({'query': 'Patagonia jacket', 'max_price_minor': 5000}))

    def test_legacy_watches_still_allow_good_condition(self):
        self.assertIn('good condition', watch_conditions({'query': 'patagonia r1', 'max_price_minor': 2000, 'legacy': True}))


if __name__ == '__main__':
    unittest.main()


class PersistenceTests(unittest.TestCase):
    def test_empty_saved_list_is_not_reseeded(self):
        from unittest.mock import Mock
        from vinted_watchlist import load_state
        client = Mock()
        client.select.return_value = [{'state': {'items': [], 'pending': None, 'offset': 12}}]
        self.assertEqual(load_state(client, [{'query': 'patagonia'}])['items'], [])

    def test_only_configured_chat_can_change_list_and_offset_is_saved(self):
        from unittest.mock import Mock, patch
        from vinted_watchlist import poll_updates
        state = {'items': [], 'pending': None, 'offset': 0}
        response = Mock(ok=True)
        response.json.return_value = {'ok': True, 'result': [
            {'update_id': 10, 'message': {'chat': {'id': 999}, 'text': 'Remove item'}},
            {'update_id': 11, 'message': {'chat': {'id': 123}, 'text': 'Add item'}},
        ]}
        sent = Mock(ok=True)
        sent.json.return_value = {'ok': True}
        client = Mock()
        with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'fake', 'TELEGRAM_CHAT_ID': '123'}), patch('vinted_watchlist.requests.post', side_effect=[response, sent]) as post:
            poll_updates(client, state)
        self.assertEqual(state['pending'], 'query')
        self.assertEqual(state['offset'], 12)
        self.assertEqual(post.call_count, 2)
        self.assertIn('Send the item', post.call_args.kwargs['json']['text'])
        self.assertEqual(client.update.call_count, 2)

    def test_cycle_uses_saved_queries_and_price_and_skips_empty_list(self):
        from unittest.mock import patch
        import run_cycle
        for items in [[], [{'query': 'Nike shoes', 'max_price_minor': 3550}]]:
            with patch.dict('os.environ', {'SUPABASE_URL': 'fake', 'SUPABASE_SERVICE_ROLE_KEY': 'fake', 'VINTED_POLL_TELEGRAM': '0'}), patch('vinted_watchlist.configured_state', return_value=(None, {'items': items})), patch.object(run_cycle, 'scrape_vinted_listings_with_stats', return_value={'listings': [], 'stats': {}}) as scrape, patch('builtins.print'):
                self.assertEqual(run_cycle.main(), 0)
                self.assertEqual(scrape.call_count, len(items))
                if items:
                    self.assertEqual(scrape.call_args.kwargs['query'], 'Nike shoes')
                    self.assertEqual(scrape.call_args.kwargs['max_price_gbp'], 36)
                    self.assertFalse(scrape.call_args.kwargs['strict_target_only'])

    def test_menu_is_processed_between_searches_without_changing_current_cycle(self):
        from unittest.mock import patch
        import run_cycle
        state = {'items': [{'query': 'patagonia r1', 'max_price_minor': 5000}, {'query': 'patagonia r2', 'max_price_minor': 5000}]}
        responses = []
        def poll(client, current):
            if len(responses) == 1:
                responses.append(handle_message(current, 'Watch list'))
                current['items'].clear()
            else:
                responses.append('polled')
        with patch.dict('os.environ', {'SUPABASE_URL': 'fake', 'SUPABASE_SERVICE_ROLE_KEY': 'fake', 'VINTED_POLL_TELEGRAM': '1'}), patch('vinted_watchlist.configured_state', return_value=(None, state)), patch('vinted_watchlist.poll_updates', side_effect=poll), patch.object(run_cycle, 'scrape_vinted_listings_with_stats', return_value={'listings': [], 'stats': {}}) as scrape, patch('builtins.print'):
            run_cycle.main()
        self.assertEqual(len(responses), 3)
        self.assertIn('patagonia r1', responses[1])
        self.assertIn('patagonia r2', responses[1])
        self.assertEqual(scrape.call_count, 2)


class DraftButtonTests(unittest.TestCase):
    def test_tap_makes_draft_from_the_listing_and_reports_it(self):
        seen = []
        def make(url):
            seen.append(url)
            return {"edit_url": "https://www.vinted.co.uk/items/9/edit", "title": "Patagonia fleece",
                    "photos": 5, "of_photos": 5, "size_set": True, "condition_set": True}
        reply = handle_callback("draft:123", make)
        self.assertEqual(seen, ["https://www.vinted.co.uk/items/123"])
        self.assertIn("Patagonia fleece", reply)
        self.assertIn("https://www.vinted.co.uk/items/9/edit", reply)

    def test_missing_details_are_named_so_they_can_be_set(self):
        reply = handle_callback("draft:5", lambda url: {"edit_url": "u", "title": "t", "photos": 3,
                                                       "of_photos": 4, "size_set": False, "condition_set": True})
        self.assertIn("size", reply.lower())
        self.assertIn("3 of 4 photos", reply)

    def test_failure_is_reported_and_unknown_buttons_ignored(self):
        def boom(url):
            raise RuntimeError("session expired")
        self.assertIn("session expired", handle_callback("draft:7", boom))
        self.assertIsNone(handle_callback("other:1", boom))

    def test_ebay_tap_makes_an_ebay_draft_from_the_vinted_listing(self):
        seen = []
        def make_ebay(url):
            seen.append(url)
            return {"edit_url": "https://www.ebay.co.uk/lstng?draftId=77", "title": "Patagonia fleece",
                    "photos": 4, "of_photos": 5, "price": "23.00"}
        reply = handle_callback("ebay:123", lambda url: self.fail("Vinted drafter used"), make_ebay)
        self.assertEqual(seen, ["https://www.vinted.co.uk/items/123"])
        self.assertIn("eBay draft saved: Patagonia fleece", reply)
        self.assertIn("4 of 5 photos", reply)
        self.assertIn("£23.00", reply)
        self.assertIn("https://www.ebay.co.uk/lstng?draftId=77", reply)
        self.assertIn("Watching the Vinted original", reply)
        self.assertIn("Keep the title", reply)

    def test_ebay_reply_names_ai_picked_and_still_missing_details(self):
        draft = {"title": "Fleece", "photos": 1, "of_photos": 1, "price": "23.00", "edit_url": "u",
                 "guessed": {"Style": "Parka", "Neckline": "Crew"}, "missing": ["Outer Shell Material"]}
        reply = handle_callback("ebay:1", lambda url: None, lambda url: draft)
        self.assertIn("Filled in: Style Parka, Neckline Crew (check them)", reply)
        self.assertIn("Please set: Outer Shell Material", reply)

    def test_ebay_failure_is_reported(self):
        def boom(url):
            raise RuntimeError("eBay signed out")
        self.assertIn("eBay draft failed: eBay signed out", handle_callback("ebay:7", boom, boom))


class RepeatTapTests(unittest.TestCase):
    def test_second_tap_while_the_same_draft_is_being_made_does_not_start_another(self):
        import threading
        from unittest import mock

        import vinted_watchlist

        release, calls = threading.Event(), []

        def slow_draft(url):
            calls.append(url)
            release.wait(5)
            return {"edit_url": "u", "title": "t", "photos": 1, "of_photos": 1,
                    "size_set": True, "condition_set": True}

        with mock.patch.object(vinted_watchlist, 'request_draft', slow_draft), \
                mock.patch.object(vinted_watchlist.requests, 'post') as post:
            first = vinted_watchlist._draft_in_background('b/', 1, 'draft:42')
            second = vinted_watchlist._draft_in_background('b/', 1, 'draft:42')
            release.set()
            first.join(5)
            if second:
                second.join(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(post.call_count, 1)


def test_resell_button_makes_an_ebay_draft_linked_to_the_vinted_original():
    from vinted_watchlist import handle_callback

    asked = []
    reply = handle_callback("resell:123", None, None, lambda url: asked.append(url) or {
        "title": "Jacket", "photos": 3, "of_photos": 3, "price": "46.00", "edit_url": "https://ebay/x"})
    assert asked == ["https://www.vinted.co.uk/items/123"]
    assert "Jacket" in reply and "https://ebay/x" in reply and "Vinted original" in reply


class PollDiagnosticTests(unittest.TestCase):
    def test_poll_errors_do_not_leak_response_details(self):
        from unittest.mock import Mock, patch
        from vinted_watchlist import poll_updates
        for code, detail, reason in [(401, '', 'unauthorized'), (409, 'webhook', 'active webhook'),
                                     (409, 'other getUpdates', 'polling conflict')]:
            response = Mock(ok=False, status_code=code)
            response.json.return_value = {'description': detail + ' sensitive'}
            with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'sensitive', 'TELEGRAM_CHAT_ID': '1'}), \
                    patch('vinted_watchlist.requests.post', return_value=response), \
                    self.assertRaisesRegex(RuntimeError, reason) as error:
                poll_updates(Mock(), {'offset': 0})
            self.assertNotIn('sensitive', str(error.exception))
