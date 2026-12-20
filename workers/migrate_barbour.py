"""Apply the owner's three-model Barbour selection to the saved watchlist."""
import json

from jacket_search import BARBOUR, normalize
from vinted_watchlist import TABLE


def migrate(client, state):
    searches = [w for w in state['items'] if 'barbour' not in normalize(w['query']).split()]
    barbour = [
        {'query': f'barbour {model}', 'max_price_minor': limit * 100, 'jackets': True}
        for model, limit in BARBOUR.items()
    ]
    items = searches + barbour
    if len(items) > 30:
        raise ValueError('Watch list would exceed 30 searches')
    if items != state['items']:
        original = json.dumps(state, separators=(',', ':'))
        client.update(TABLE, {'id': 'eq.1', 'state': 'eq.' + original}, {'state': {**state, 'items': items}})
    saved = client.select(TABLE, {'id': 'eq.1', 'select': 'state'})[0]['state']
    if saved['items'] != items:
        raise ValueError('Concurrent watch list update')
    return saved, len(searches)
