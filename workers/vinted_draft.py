"""Turn a Vinted listing page into a draft for the owner's account, using Vinted's own ids."""
import json
import re
from typing import Any, Dict, List, Optional

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_decoder = json.JSONDecoder()


def _flight_text(html: str) -> str:
    return "".join(json.loads(f'"{chunk}"') for chunk in _PUSH.findall(html))


def _objects_at(text: str, marker: str, json_starts_at: int) -> List[Any]:
    found = []
    for match in re.finditer(re.escape(marker), text):
        try:
            found.append(_decoder.raw_decode(text, match.start() + json_starts_at)[0])
        except ValueError:
            continue
    return found


def _photo_url(photo: Dict[str, Any]) -> Optional[str]:
    thumbs = [t for t in photo.get("thumbnails") or [] if t.get("url")]
    full = next((t["url"] for t in thumbs if "/f800/" in t["url"]), None)
    return full or (max(thumbs, key=lambda t: t.get("width") or 0)["url"] if thumbs else None)


def item_condition(html: str):
    """Use only an unambiguous structured condition, never seller prose."""
    try:
        statuses = [a.get("data") for a in _objects_at(_flight_text(html), '{"code":"status"', 0)
                    if isinstance(a, dict)]
    except ValueError:
        return None
    values = {data["value"] for data in statuses
              if isinstance(data, dict) and isinstance(data.get("value"), str)}
    return values.pop() if len(values) == 1 else None


def parse_item_page(html: str) -> Dict[str, Any]:
    product = next((p for p in (json.loads(m) for m in _LD.findall(html)) if p.get("@type") == "Product"), None)
    text = _flight_text(html)
    catalog = re.search(r'"catalog_id":"(\d+)"', text)
    if not product:
        # Sold items have no Product block; the tab title and flight data still hold the details.
        title = re.search(r"<title>(.*?) \| Vinted</title>", html, re.S)
        description = next((d for d in _objects_at(text, '"description":', len('"description":')) if isinstance(d, str)), None)
        product = {"name": title.group(1).strip(), "description": description} if title else None
    if not product or not catalog:
        raise ValueError("page has no Vinted item data")
    attributes = {a["code"]: a.get("data") or {} for a in _objects_at(text, '{"code":"', 0) if isinstance(a, dict) and "code" in a}
    photos = next((p for p in _objects_at(text, '"photos":[', len('"photos":')) if p and isinstance(p[0], dict) and "thumbnails" in p[0]), [])
    price = re.search(r'"price":\{"amount":"([0-9.]+)"', text)
    brand = attributes.get("brand", {})
    colours = attributes.get("color", {}).get("value")
    return {
        "title": product.get("name"),
        "description": product.get("description"),
        "catalog_id": int(catalog.group(1)),
        "brand_id": int(brand["id"]) if str(brand.get("id", "")).isdigit() else None,
        "brand": brand.get("value"),
        "size": attributes.get("size", {}).get("value"),
        "condition": attributes.get("status", {}).get("value"),
        "colours": [c.strip() for c in colours.split(",")] if colours else [],
        "photo_urls": [u for u in map(_photo_url, photos) if u],
        "price": price.group(1) if price else None,
        "category_path": next(([c.get("title") for c in b] for b in _objects_at(text, '"breadcrumbs":[', len('"breadcrumbs":'))
                              if b and isinstance(b[0], dict) and "title" in b[0]), []),
    }


def _ids_by_title(options: List[Dict[str, Any]], titles: List[Optional[str]]) -> List[int]:
    lookup = {str(o["title"]).casefold(): o["id"] for o in options}
    return [lookup[t.casefold()] for t in titles if t and t.casefold() in lookup]


def build_draft(item: Dict[str, Any], *, sizes, conditions, colours, photo_ids, temp_uuid) -> Dict[str, Any]:
    attributes = [
        {"code": code, "ids": ids}
        for code, ids in (("condition", _ids_by_title(conditions, [item["condition"]])),
                          ("size", _ids_by_title(sizes, [item["size"]])))
        if ids
    ]
    return {
        "id": None,
        "currency": "GBP",
        "temp_uuid": temp_uuid,
        "title": item["title"],
        "description": item["description"],
        "brand_id": item["brand_id"],
        "brand": item["brand"],
        "catalog_id": item["catalog_id"],
        "isbn": None,
        "imei": None,
        "price": item["price"],
        "package_size_id": None,
        "shipment_prices": {"domestic": None},
        "color_ids": _ids_by_title(colours, item["colours"])[:2],
        "assigned_photos": [{"id": pid, "orientation": 0} for pid in photo_ids],
        "measurement_length": None,
        "measurement_width": None,
        "item_attributes": attributes,
        "manufacturer": None,
        "manufacturer_labelling": None,
    }


REWRITE_PROMPT = """You write Vinted UK listings for a private seller. Rewrite this item's title and description in your own words.

Title (max 80 characters): what buyers search for, in this order where known: brand, model/product line, item type, men's/women's, size, colour. No emojis, no ALL CAPS, no hype words like "rare" unless the original says so.

Description: 3 to 6 short lines, first person, friendly and natural like a real person, British spelling. Use only facts stated in the item details below: condition, size, colour, and any measurements, materials or flaws the original gives.
Rules:
- The Condition field is the truth: state it once, in those words. If the original text disagrees (e.g. says "brand new" when Condition is "Very good"), follow the Condition field and drop the contradicting claim.
- Never add anything not stated: no fit or comfort claims, no feel, warmth, materials, measurements, flaws, wear details, history or reasons for selling.
- Do not copy whole sentences from the original.
- End with one line of 3 to 5 relevant hashtags.

Reply with JSON only: {{"title": "...", "description": "..."}}

Item details:
Brand: {brand}
Size: {size}
Condition: {condition}
Colours: {colours}
Original title: {title}
Original description:
{description}"""


def rewrite_listing(item: Dict[str, Any], complete) -> Dict[str, Any]:
    """Fresh title and description from an LLM; any problem keeps the original text."""
    prompt = REWRITE_PROMPT.format(brand=item.get("brand") or "unknown", size=item.get("size") or "unknown",
                                   condition=item.get("condition") or "unknown",
                                   colours=", ".join(item.get("colours") or []) or "unknown",
                                   title=item.get("title") or "", description=item.get("description") or "")
    try:
        reply = complete(prompt)
        data = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
        title, description = str(data["title"]).strip(), str(data["description"]).strip()
    except Exception:  # noqa: BLE001
        return item
    if not 5 <= len(title) <= 100 or len(description) < 20:
        return item
    return {**item, "title": title, "description": description}
