import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from ebay_draft import ebay_description, ebay_price  # noqa: E402


def test_price_adds_fifteen_percent_for_ebay_fees():
    assert ebay_price("20.00") == "23.00"
    assert ebay_price("9.99") == "11.49"


def test_no_price_stays_blank_for_the_owner_to_set():
    assert ebay_price(None) is None


def test_hashtag_line_is_dropped_because_ebay_does_not_use_them():
    text = "Lovely fleece in very good condition.\nSize M, navy.\n#patagonia #fleece #outdoors"
    assert ebay_description(text) == "Lovely fleece in very good condition.\nSize M, navy."


def test_vinted_conditions_map_to_ebay_condition_buttons():
    from ebay_draft import ebay_condition

    assert ebay_condition("New with tags") == "New with tags"
    assert ebay_condition("New without tags") == "New without tags"
    assert ebay_condition("Very good") == "Pre-owned - Excellent"
    assert ebay_condition("Good") == "Pre-owned - Good"
    assert ebay_condition("Satisfactory") == "Pre-owned - Fair"


def test_unknown_condition_falls_back_to_pre_owned_good():
    from ebay_draft import ebay_condition

    assert ebay_condition(None) == "Pre-owned - Good"


def test_department_follows_the_vinted_category():
    from ebay_draft import ebay_department

    assert ebay_department(["Men", "Clothing", "Jackets"]) == "Men"
    assert ebay_department(["Women", "Clothing"]) == "Women"
    assert ebay_department(["Kids", "Girls clothing", "Outerwear"]) == "Girls"
    assert ebay_department(["Kids", "Boys clothing"]) == "Boys"
    assert ebay_department(["Home", "Textiles"]) is None
    assert ebay_department([]) is None


def test_category_search_names_the_department_so_ebay_picks_the_right_category():
    from ebay_draft import ebay_search_title

    assert ebay_search_title("Patagonia fleece", "Men") == "Men's Patagonia fleece"
    assert ebay_search_title("Patagonia fleece", "Girls") == "Girls' Patagonia fleece"
    assert ebay_search_title("Patagonia fleece", None) == "Patagonia fleece"


def test_specifics_prompt_lists_each_field_with_its_options():
    from ebay_draft import specifics_prompt

    prompt = specifics_prompt({"title": "Fleece", "description": "Warm"}, {"Style": ["Anorak", "Parka"], "Neckline": ["Crew"]})
    assert "Fleece" in prompt and "Warm" in prompt
    assert "Style: Anorak | Parka" in prompt and "Neckline: Crew" in prompt


def test_only_answers_that_are_real_ebay_options_are_used():
    from ebay_draft import pick_specifics

    fields = {"Style": ["Anorak", "Parka"], "Neckline": ["Crew", "V-Neck"], "Material": ["Polyester"]}
    answer = 'Sure:\n```json\n{"Style": "parka", "Neckline": "Boat", "Material": "Polyester", "Extra": "x"}\n```'
    assert pick_specifics(answer, fields) == {"Style": "Parka", "Material": "Polyester"}


def test_an_unreadable_answer_picks_nothing():
    from ebay_draft import pick_specifics

    assert pick_specifics("no idea", {"Style": ["Parka"]}) == {}


def test_specifics_named_in_the_listing_are_picked_without_ai():
    from ebay_draft import keyword_specifics

    item = {"title": "Patagonia Synchilla fleece pullover", "description": "Snap-T, recycled polyester, mock neck."}
    fields = {"Material": ["Cotton", "Polyester", "Recycled Polyester"], "Neckline": ["Crew Neck", "Mock Neck"],
              "Style": ["Anorak", "Parka"]}
    assert keyword_specifics(item, fields) == {"Material": "Recycled Polyester", "Neckline": "Mock Neck"}


def test_keywords_match_whole_words_only():
    from ebay_draft import keyword_specifics

    assert keyword_specifics({"title": "Woollen jumper", "description": ""}, {"Material": ["Wool"]}) == {}
