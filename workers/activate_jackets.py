"""One-time migration of the original watch list. No Telegram polling."""
from datetime import datetime, timezone
import json
import os

from jacket_search import preset
from supabase_backup import SupabaseClient
from vinted_watchlist import TABLE, handle_message


def activate(client):
    def read():
        return client.select(TABLE, {'id': 'eq.1', 'select': 'state'})[0]['state']

    state = read()
    if state['items'] == preset() and 'before_jackets' in state:
        return 'Preset already active'
    expected = {'patagonia ' + term for term in (
        'r1', 'r2', 'r3', 'torrentshell jacket', 'h2no', 'goretex', 'ski jacket',
        'synchilla', 'better sweater', 'retro-x', 'micro puff', 'nano puff', 'jacket')}
    expected.update({'barbour jacket bedale', 'barbour jacket beaufort', 'barbour jacket ashby'})
    limits = {q: (4500 if 'bedale' in q else 4000 if 'barbour' in q else 5000) for q in expected}
    actual = {w['query'].casefold().strip(): w['max_price_minor'] for w in state['items']}
    if state.get('pending') or 'before_jackets' in state or actual != limits or len(state['items']) != len(expected):
        raise ValueError('Watch list has edits or pending changes')
    original = json.dumps(state, separators=(',', ':'))
    handle_message(state, '/jackets')
    client.update(TABLE, {'id': 'eq.1', 'state': 'eq.' + original}, {'state': state})
    saved = read()
    if saved['items'] != preset() or saved.get('before_jackets') != state['before_jackets']:
        raise ValueError('Concurrent change or verification failed')
    return 'Verified 29 searches and 16 backed up'


def main():
    client = SupabaseClient(os.environ['SUPABASE_URL'], os.environ['SUPABASE_SERVICE_ROLE_KEY'])
    try:
        result = activate(client)
    except Exception as exc:
        print(f'::error::Watch list migration stopped ({type(exc).__name__})')
        return 1
    print(f'::notice::{result}')
    rows = client.select('runs', {'kind': 'eq.vinted', 'order': 'started_at.desc',
                                  'select': 'started_at', 'limit': '1'})
    recent = rows and (datetime.now(timezone.utc) - datetime.fromisoformat(rows[0]['started_at'])).total_seconds() < 3600
    print('::notice::Recent Vinted run' if recent else '::warning::No Vinted run recorded in last hour')
    return 0
