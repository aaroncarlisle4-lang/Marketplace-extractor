"""eBay draft details derived from a Vinted listing."""
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

EBAY_MARKUP = Decimal("1.15")  # covers eBay's fees on top of the Vinted price


def ebay_price(vinted_price: Optional[str]) -> Optional[str]:
    if not vinted_price:
        return None
    return str((Decimal(vinted_price) * EBAY_MARKUP).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def ebay_description(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not re.fullmatch(r"\s*(#\w+\s*)+", line)).strip()


_CONDITIONS = {"new with tags": "New with tags", "new without tags": "New without tags",
               "very good": "Pre-owned - Excellent", "good": "Pre-owned - Good", "satisfactory": "Pre-owned - Fair"}


def ebay_condition(vinted_condition: Optional[str]) -> str:
    return _CONDITIONS.get((vinted_condition or "").strip().casefold(), "Pre-owned - Good")


_DEPARTMENTS = {"men": "Men", "women": "Women", "girls clothing": "Girls", "boys clothing": "Boys"}
_POSSESSIVE = {"Men": "Men's", "Women": "Women's", "Girls": "Girls'", "Boys": "Boys'"}


def ebay_department(category_path):
    """eBay Department from Vinted's breadcrumbs: Men / Women, or Girls / Boys under Kids."""
    for crumb in category_path[:2]:
        if crumb.casefold() in _DEPARTMENTS:
            return _DEPARTMENTS[crumb.casefold()]
    return None


def ebay_search_title(title, department):
    """eBay picks its category from this text; without the department it often files men's and kids' items under Women."""
    return f"{_POSSESSIVE[department]} {title}" if department else title


def specifics_prompt(item, fields):
    options = "\n".join(f"{name}: {' | '.join(values)}" for name, values in fields.items())
    return ("Pick eBay item specifics for this second-hand clothing listing. For each field choose exactly one of "
            "its options, or leave the field out if the listing gives no clue.\n"
            "Reply with only a JSON object of field to option.\n\n"
            f"Title: {item['title']}\nDescription: {item['description']}\n\nFields:\n{options}")


def pick_specifics(answer, fields):
    """Keep only answers that are one of eBay's own options (matched case-insensitively)."""
    import json

    match = re.search(r"\{.*\}", answer or "", re.S)
    try:
        chosen = json.loads(match.group(0)) if match else {}
    except ValueError:
        return {}
    picked = {}
    for name, value in chosen.items() if isinstance(chosen, dict) else []:
        option = next((o for o in fields.get(name, []) if isinstance(value, str) and o.casefold() == value.strip().casefold()), None)
        if option:
            picked[name] = option
    return picked


def keyword_specifics(item, fields):
    """Options the listing names word for word (the longest wins, so 'Recycled Polyester' beats 'Polyester')."""
    text = f"{item.get('title') or ''} {item.get('description') or ''}".casefold()
    picked = {}
    for name, options in fields.items():
        named = [o for o in options if re.search(rf"(?<!\w){re.escape(o.casefold())}(?!\w)", text)]
        if named:
            picked[name] = max(named, key=len)
    return picked
