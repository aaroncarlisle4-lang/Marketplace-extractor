"""Rules for automatic Vinted offers: 15% under asking, at most 5 a day, one per item."""
import re
from decimal import ROUND_DOWN, Decimal

DAILY_LIMIT = 5


def offer_price(asking: str) -> str:
    return str((Decimal(asking) * Decimal('0.85')).quantize(Decimal('0.01'), rounding=ROUND_DOWN))


def claim_offer(log, item_id, today, limit=DAILY_LIMIT):
    """Returns (new log, None) when an offer may be sent, else (log, reason)."""
    if item_id in log.get('items', []):
        return log, 'already offered on this item'
    count = log.get('count', 0) if log.get('day') == today else 0
    if count >= limit:
        return log, f'daily limit of {limit} offers reached'
    return {'day': today, 'count': count + 1, 'items': [*log.get('items', []), item_id]}, None


def seller_id(html: str, me: int) -> int:
    members = {int(m) for m in re.findall(r'/member/(\d+)', html)} - {int(me)}
    if len(members) != 1:
        raise RuntimeError(f'could not tell the seller from {len(members)} members on the item page')
    return members.pop()


def send_offer(*, item_id, asking, html, me, submit, log, today):
    """Offer 15% under asking on one item. Returns (new log, result for the Telegram reply)."""
    new_log, reason = claim_offer(log, item_id, today)
    if reason:
        return log, {'skipped': reason}
    price = offer_price(asking)
    submit(seller_id(html, me), price)
    return new_log, {'offered': price, 'asking': asking, 'left': DAILY_LIMIT - new_log['count']}
