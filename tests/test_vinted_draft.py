import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from vinted_draft import build_draft, parse_item_page  # noqa: E402


def flight(obj):
    """Vinted embeds page data as escaped JSON inside self.__next_f.push scripts."""
    return json.dumps(json.dumps(obj, separators=(",", ":")))[1:-1]


def item_page(**overrides):
    photos = overrides.get("photos", [
        {"id": "p1", "thumbnails": [
            {"type": "thumb70x100", "url": "https://images1.vinted.net/t/p1/70x100/a.webp", "width": 70},
            {"type": "thumb428x624", "url": "https://images1.vinted.net/t/p1/f800/a.webp", "width": 428},
        ]},
        {"id": "p2", "thumbnails": [
            {"type": "thumb428x624", "url": "https://images1.vinted.net/t/p2/f800/b.webp", "width": 428},
        ]},
    ])
    attributes = overrides.get("attributes", [
        {"code": "brand", "data": {"id": "90804", "title": "Brand", "value": "Patagonia"}, "type": "favouritable"},
        {"code": "size", "data": {"id": 515, "title": "Size", "value": "L"}, "type": "faq"},
        {"code": "status", "data": {"id": 50, "title": "Condition", "value": "Very good"}, "type": "faq"},
        {"code": "color", "data": {"title": "Colour", "value": "Grey, Mint"}, "type": "text"},
    ])
    sold = overrides.get("sold", False)
    ld = {"@type": "Product", "name": overrides.get("title", "Patagonia Retro X Vest"),
          "description": overrides.get("description", "Very nice\nSize: L")}
    path = [{"title": t, "url": "/catalog/1"} for t in overrides.get("category_path", ["Men", "Clothing", "Jackets"])]
    data = flight({"breadcrumbs": {"breadcrumbs": path, "catalog_id": overrides.get("catalog_id", "2553"), "item_id": "11"},
                   "gallery": {"item_id": "11", "is_closed": sold, "photos": photos},
                   **({"details": {"description": ld["description"]}} if sold else {}),
                   "attributes": attributes,
                   "make_offer": {"price": {"amount": "45", "currency_code": "GBP"}}})
    if sold:
        return f'<title>{ld["name"]} | Vinted</title><script>self.__next_f.push([1,"{data}"])</script>'
    return (f'<script type="application/ld+json">{json.dumps(ld)}</script>'
            f'<script>self.__next_f.push([1,"{data}"])</script>')


class TestParseItemPage:
    def test_reads_every_field_a_draft_needs(self):
        item = parse_item_page(item_page())
        assert item == {
            "title": "Patagonia Retro X Vest",
            "description": "Very nice\nSize: L",
            "catalog_id": 2553,
            "brand_id": 90804,
            "brand": "Patagonia",
            "size": "L",
            "condition": "Very good",
            "colours": ["Grey", "Mint"],
            "photo_urls": ["https://images1.vinted.net/t/p1/f800/a.webp",
                           "https://images1.vinted.net/t/p2/f800/b.webp"],
            "price": "45",
            "category_path": ["Men", "Clothing", "Jackets"],
        }

    def test_missing_optional_details_are_none(self):
        item = parse_item_page(item_page(attributes=[]))
        assert (item["brand_id"], item["size"], item["condition"], item["colours"]) == (None, None, None, [])

    def test_sold_item_without_product_block_still_parses(self):
        item = parse_item_page(item_page(sold=True))
        assert (item["title"], item["description"], item["catalog_id"]) == (
            "Patagonia Retro X Vest", "Very nice\nSize: L", 2553)

    def test_page_without_item_data_is_rejected(self):
        try:
            parse_item_page("<html>blocked</html>")
        except ValueError as err:
            assert "item" in str(err)
        else:
            raise AssertionError("expected ValueError")


SIZES = [{"id": 208, "title": "M"}, {"id": 209, "title": "L"}]
CONDITIONS = [{"id": 2, "title": "Very good"}, {"id": 3, "title": "Good"}]
COLOURS = [{"id": 3, "title": "Grey"}, {"id": 30, "title": "Mint"}, {"id": 1, "title": "Black"}]


class TestBuildDraft:
    def test_copies_details_using_vinted_ids(self):
        item = parse_item_page(item_page())
        draft = build_draft(item, sizes=SIZES, conditions=CONDITIONS, colours=COLOURS,
                            photo_ids=[71, 72], temp_uuid="t-1")
        assert draft["title"] == "Patagonia Retro X Vest"
        assert draft["description"] == "Very nice\nSize: L"
        assert (draft["catalog_id"], draft["brand_id"], draft["brand"]) == (2553, 90804, "Patagonia")
        assert draft["color_ids"] == [3, 30]
        assert draft["item_attributes"] == [{"code": "condition", "ids": [2]}, {"code": "size", "ids": [209]}]
        assert draft["assigned_photos"] == [{"id": 71, "orientation": 0}, {"id": 72, "orientation": 0}]
        assert (draft["currency"], draft["temp_uuid"], draft["price"]) == ("GBP", "t-1", "45")

    def test_unknown_size_condition_and_colour_are_left_for_the_owner(self):
        item = {**parse_item_page(item_page()), "size": "14 UK", "condition": None, "colours": ["Sparkly"]}
        draft = build_draft(item, sizes=SIZES, conditions=CONDITIONS, colours=COLOURS,
                            photo_ids=[], temp_uuid="t-2")
        assert draft["item_attributes"] == []
        assert draft["color_ids"] == []


from vinted_draft import rewrite_listing  # noqa: E402


class TestRewriteListing:
    item = {"title": "Patagonia Retro X Vest", "description": "Very nice\nSize: L", "brand": "Patagonia",
            "size": "L", "condition": "Very good", "colours": ["Grey", "Mint"], "catalog_id": 2553}

    def test_uses_the_rewritten_title_and_description(self):
        prompts = []
        def complete(prompt):
            prompts.append(prompt)
            return '```json\n{"title": "Patagonia Retro-X Fleece Gilet Men\'s L Grey Mint", "description": "Lovely warm Retro-X gilet.\\nSize L, very good condition."}\n```'
        out = rewrite_listing(self.item, complete)
        assert out["title"] == "Patagonia Retro-X Fleece Gilet Men's L Grey Mint"
        assert out["description"].startswith("Lovely warm")
        assert out["catalog_id"] == 2553
        assert "Very nice" in prompts[0] and "Very good" in prompts[0]

    def test_keeps_the_original_when_the_rewrite_is_unusable(self):
        for bad in ["not json", '{"title": ""}', '{"title": "' + "x" * 120 + '", "description": "ok"}']:
            assert rewrite_listing(self.item, lambda p: bad) == self.item
        def down(prompt):
            raise RuntimeError("rate limited")
        assert rewrite_listing(self.item, down) == self.item
