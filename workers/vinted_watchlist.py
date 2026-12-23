"""Persistent Vinted searches and Telegram menu, shared by both worker hosts."""
import os
import re
from decimal import Decimal, InvalidOperation

import requests

MENU = {'keyboard': [['Add item', 'Watch list'], ['Remove item', 'Cancel']], 'resize_keyboard': True}
TABLE = 'vinted_bot_state'


def handle_message(state, text):
    text = text.strip()
    command = text.lower()
    items = state['items']
    if command == '/jackets':
        from jacket_search import preset
        if 'before_jackets' in state:
            return 'Jacket searches already active. Use /watchlist or /undo_jackets.'
        state['before_jackets'] = items
        state['items'] = preset()
        state['pending'] = None
        return (f"Activated {len(state['items'])} jacket searches for next cycle. "
                "Use /watchlist to review or /undo_jackets to restore your previous list.")
    if command == '/undo_jackets':
        if 'before_jackets' not in state:
            return 'No previous list to restore.'
        state['items'] = state.pop('before_jackets')
        state['pending'] = None
        return 'Previous watch list restored.'
    if command in {'/start', '/help', 'cancel'}:
        state['pending'] = None
        return 'Use Add item to save a search, Watch list to review it, or Remove item to delete it.'
    if command in {'watch list', '/watchlist', 'remove item'}:
        state['pending'] = 'remove' if command == 'remove item' and items else None
        lines = [f"{i}. {w['query']} — £{w['max_price_minor'] / 100:.2f}" for i, w in enumerate(items, 1)]
        return ('\n'.join(lines) + ('\nSend the number to remove, or Cancel.' if state['pending'] else '')) if lines else 'Your watch list is empty. Use Add item.'
    if command in {'add item', '/add'}:
        if len(items) >= 30:
            return 'Your watch list is full (30 searches). Remove an item first.'
        state['pending'] = 'query'
        return 'Send the item or search terms to watch (up to 100 characters).'
    pending = state.get('pending')
    if pending == 'query':
        if not 2 <= len(text) <= 100 or not re.search(r'[a-zA-Z0-9]', text):
            return 'Send search terms between 2 and 100 characters.'
        if any(w['query'].casefold() == text.casefold() for w in items):
            state['pending'] = None
            return 'That search is already on your watch list.'
        state['pending'] = {'query': text}
        return 'What is the maximum price in GBP? For example: 35 or £35.50.'
    if isinstance(pending, dict):
        try:
            price = Decimal(text.removeprefix('£').strip())
            if not price.is_finite() or not 0 < price <= 100000 or price * 100 != (price * 100).to_integral_value():
                raise ValueError()
        except (InvalidOperation, ValueError):
            return 'Enter a valid price in GBP with up to two decimal places, or Cancel.'
        items.append({'query': pending['query'], 'max_price_minor': int(price * 100)})
        state['pending'] = None
        return f"Added {pending['query']} to your watch list. It is being searched now."
    if pending == 'remove':
        if not text.isdigit() or not 1 <= int(text) <= len(items):
            return 'Send a number from the watch list, or Cancel.'
        removed = items.pop(int(text) - 1)
        state['pending'] = None
        return f"Removed {removed['query']}."
    return 'Use Add item, Watch list or Remove item.'


def handle_callback(data, make_draft, make_ebay_draft=None, make_resell=None):
    if not isinstance(data, str) or not re.fullmatch(r'(draft|ebay|resell):\d+', data):
        return None
    kind, item_id = data.split(':', 1)
    if kind in ('ebay', 'resell'):
        try:
            r = (make_resell if kind == 'resell' else make_ebay_draft)(f"https://www.vinted.co.uk/items/{item_id}")
        except Exception as err:  # noqa: BLE001
            return f"eBay draft failed: {str(err)[:200]}"
        return '\n'.join([f"eBay draft saved: {r['title']}", f"{r['photos']} of {r['of_photos']} photos copied",
                          f"Price £{r['price']} (Vinted + 15%)" if r.get('price') else 'Please set a price',
                          *([] if r.get('description_set', True) else ['Please add the description']),
                          *([f"Filled in: {', '.join(f'{k} {v}' for k, v in r['guessed'].items())} (check them)"] if r.get('guessed') else []),
                          *([f"Please set: {', '.join(r['missing'])}"] if r.get('missing') else []),
                          'Check postage, then List it:', r['edit_url'],
                          'Watching the Vinted original: if it sells or goes, the eBay listing is ended; if eBay sells first, you get a link to buy it.',
                          'Keep the title as it is: the sale watch finds the listing by it.'])
    try:
        r = make_draft(f"https://www.vinted.co.uk/items/{data.split(':', 1)[1]}")
    except Exception as err:  # noqa: BLE001
        return f"Draft failed: {str(err)[:200]}"
    todo = [name for name, ok in (('size', r.get('size_set')), ('condition', r.get('condition_set'))) if not ok]
    return '\n'.join([f"Draft saved: {r['title']}", f"{r['photos']} of {r['of_photos']} photos copied",
                      *([f"Please set: {', '.join(todo)}"] if todo else []), 'Set your price, then Upload:', r['edit_url']])


def request_draft(url, path='/draft'):
    response = requests.post(f'http://127.0.0.1:7070{path}', json={'url': url}, timeout=600)
    body = response.json()
    if not response.ok:
        raise RuntimeError(body.get('error') or f'seller service {response.status_code}')
    return body


def offer_reply(result):
    if result.get('skipped'):
        return f"No offer sent: {result['skipped']}."
    return f"💸 Offered £{result['offered']} (asking £{result['asking']}, 15% off). {result['left']} offers left today."


def auto_offer(listing_url):
    try:
        return offer_reply(request_draft(listing_url, '/offer'))
    except Exception as err:  # noqa: BLE001 - the alert is already out; just say the offer failed
        return f'Offer failed: {str(err)[:200]}'


_drafting = set()


def _draft_in_background(base, chat_id, data):
    import threading

    if data in _drafting:
        return None  # a repeat tap would queue a duplicate draft behind the first
    _drafting.add(data)

    def work():
        try:
            print(f'draft button: {data}', flush=True)
            reply = handle_callback(data, request_draft, lambda url: request_draft(url, '/ebay-draft'),
                                   lambda url: request_draft(url, '/resell-draft'))
            if reply:
                sent = requests.post(base + 'sendMessage', json={'chat_id': chat_id, 'text': reply}, timeout=15)
                print(f'draft reply sent: {sent.status_code}', flush=True)
        except Exception as err:  # noqa: BLE001
            print(f'draft button failed: {err!r}', flush=True)
        finally:
            _drafting.discard(data)
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def _is_barbour(watch):
    return 'barbour' in watch['query'].casefold()


def watch_conditions(watch):
    if not _is_barbour(watch):
        return ['new with tags', 'new without tags', 'very good condition', 'good condition']
    return ['new with tags', 'new without tags', 'very good condition']


def screen_watch(listing, watch, now_ms):
    from supabase_backup import _age_minutes, _freshness
    blob = ' '.join(str(listing.get(k) or '') for k in ['title', 'brand', 'description']).casefold()
    words = re.findall(r'\w+', watch['query'].casefold())
    listing_words = set(re.findall(r'\w+', blob))
    age = _age_minutes(listing.get('publishedAtMs'), now_ms)
    price = listing.get('priceMinor')
    from jacket_search import BARBOUR, barbour_model, evaluate, estimate
    from vinted_scraper import barbour_condition_ok, is_barbour
    barbour_query = is_barbour(watch['query'])
    # The owner chose only the Barbour rules; 'all' also turns on the Patagonia exclusions and profit estimates.
    all_rules = os.getenv('VINTED_JACKET_RULES') == 'all'
    use_rules = watch.get('jackets') and (barbour_query or all_rules)
    jacket = evaluate(listing, watch) if use_rules else None
    relevant = bool(jacket) if use_rules else bool(words) and all(w in listing_words for w in words)
    barbour_listing = is_barbour(listing.get('brand')) or is_barbour(listing.get('title'))
    if relevant and (barbour_query or barbour_listing):
        relevant = barbour_condition_ok(listing.get('condition'))
        if watch.get('jackets'):
            relevant = relevant and barbour_query  # The preset already validates the jacket model.
        else:
            model = barbour_model(listing)
            relevant = relevant and bool(model) and isinstance(price, (int, float)) and price <= BARBOUR[model] * 100
    match = (relevant
             and listing.get('currency') == 'GBP' and isinstance(price, (int, float))
             and 0 <= price <= watch['max_price_minor'] and age < 1440)
    return {'isMatch': match, 'eligibleForNotify': match and age < 60, 'autoOffer': match and _is_barbour(watch),
            'ageMinutes': age, 'freshnessBucket': _freshness(age, 10),
            **({'estimate': estimate(jacket[0], price)} if jacket and match and all_rules else {}),
            'score': (jacket[1] if jacket else 60) if match else 0, 'reasons': [] if match else ['watch_filters_not_met']}


def load_state(client, defaults):
    seed = {'items': defaults, 'pending': None, 'offset': 0}
    client.insert_if_absent(TABLE, {'id': 1, 'state': seed}, on_conflict='id')
    return client.select(TABLE, {'id': 'eq.1', 'select': 'state'})[0]['state']


class PollError(RuntimeError):
    """Safe to show in the GitHub Actions summary without raw Telegram data."""


class PollConflict(PollError):
    """Another Telegram consumer owns this bot's updates."""


def poll_updates(client, state):
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    chat_id = os.getenv('TELEGRAM_CHAT_ID')
    if not token or not chat_id:
        return
    base = f'https://api.telegram.org/bot{token}/'
    # Telegram request URLs contain the token. Only expose fixed diagnostics.
    try:
        response = requests.post(base + 'getUpdates', json={
            'offset': state['offset'], 'timeout': 0,
            'allowed_updates': ['message', 'callback_query'],
        }, timeout=15)
        payload = response.json()
    except (requests.RequestException, ValueError):
        raise PollError('Telegram watch-list polling failed (network or invalid response)') from None
    if not response.ok or not payload.get('ok'):
        code = response.status_code
        reason = {401: 'unauthorized bot token', 404: 'unknown bot endpoint',
                  403: 'forbidden', 429: 'rate limited'}.get(code, 'request rejected')
        if code == 409:
            detail = str(payload.get('description', '')).lower()
            reason = 'active webhook' if 'webhook' in detail else 'polling conflict'
        error = PollConflict if code == 409 else PollError
        raise error(f'Telegram watch-list polling failed (HTTP {code}, {reason})')
    for update in payload['result']:
        callback = update.get('callback_query')
        if callback:
            print(f"callback from chat {callback.get('message', {}).get('chat', {}).get('id')}: {callback.get('data')}", flush=True)
            state['offset'] = update['update_id'] + 1
            client.update(TABLE, {'id': 'eq.1'}, {'state': state})
            if str(callback.get('message', {}).get('chat', {}).get('id')) == str(chat_id):
                requests.post(base + 'answerCallbackQuery', json={'callback_query_id': callback['id'], 'text': 'Making the draft… about a minute'}, timeout=15)
                _draft_in_background(base, chat_id, callback.get('data'))
            continue
        message = update.get('message', {})
        text = message.get('text')
        allowed = str(message.get('chat', {}).get('id')) == str(chat_id)
        reply = handle_message(state, text) if allowed and isinstance(text, str) else None
        state['offset'] = update['update_id'] + 1
        client.update(TABLE, {'id': 'eq.1'}, {'state': state})
        if reply:
            result = requests.post(base + 'sendMessage', json={'chat_id': chat_id, 'text': reply, 'reply_markup': MENU}, timeout=15)
            if not result.ok or not result.json().get('ok'):
                raise RuntimeError('Telegram watch-list reply failed')


def configured_state():
    from supabase_backup import SupabaseClient
    from run_cycle import DEFAULT_VINTED_QUERIES, VINTED_MAX_PRICE_MINOR, MAX_PRICE_GBP, parse_list_env
    client = SupabaseClient(os.environ['SUPABASE_URL'].strip(), os.environ['SUPABASE_SERVICE_ROLE_KEY'].strip())
    queries = parse_list_env(os.getenv('VINTED_QUERIES'))
    if not queries:
        queries = [os.environ['VINTED_QUERY']] if os.getenv('VINTED_QUERY') else DEFAULT_VINTED_QUERIES
    defaults = [{'query': q, 'max_price_minor': VINTED_MAX_PRICE_MINOR if 'patagonia' in q.lower() else MAX_PRICE_GBP * 100, 'legacy': True} for q in queries]
    return client, load_state(client, defaults)


def poll_configured():
    client, state = configured_state()
    poll_updates(client, state)
