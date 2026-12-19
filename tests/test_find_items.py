"""The order's lines are found in a customer's text whatever the sentence looks like."""

from __future__ import annotations

import pytest

from delivery_harness.product_template.runtime_lib import find_items

LUNCH = [
    {"item": "lentil soup", "kind": "meal", "price": "7.20", "qty": 2},
    {"item": "meal", "kind": "meal", "price": "11.00", "qty": 4},
    {"item": "brownies", "kind": "side", "price": "3.10", "qty": 1},
    {"item": "salmon pie", "kind": "meal", "price": "13.40", "qty": 1},
    {"item": "garden salad", "kind": "meal", "price": "6.00", "qty": 3},
    {"item": "delivery and packing", "kind": "fee", "price": "5.00", "qty": 1},
]
TEAM = [{"item": "team lunch", "kind": "meal", "price": "8.75", "qty": 12}, {"item": "packing", "kind": "fee", "price": "20.00", "qty": 1}]


def read(text, lines=LUNCH):
    return [([r["item"] for r in f["lines"]], f["quantity"]) for f in find_items(text, lines)]


@pytest.mark.parametrize("text,expected", [
    ("A meal was missing from my box QX-7.", [(["meal"], 1)]),
    ("Missing meal in QX-7, 11.00.", [(["meal"], 1)]),
    ("QX-7 missing the soup. 7.20.", [(["lentil soup"], 1)]),
    ("no soup in QX-7!!", [(["lentil soup"], 1)]),
    ("Refund 3.10 for the missing brownies in QX-7.", [(["brownies"], 1)]),
    ("Please refund the missing salmon from QX-7 (13.40).", [(["salmon pie"], 1)]),
    ("You forgot to put the salmon pie in", [(["salmon pie"], 1)]),
    ("Spoiled samon pie in QX-7, photo attached, but I'd rather have cash.", [(["salmon pie"], 1)]),
    ("The lentil soups never turned up", [(["lentil soup"], None)]),
    ("Two meals missing from QX-7 (2 x 11.00).", [(["meal"], 2)]),
    ("three of the meals did not arrive", [(["meal"], 3)]),
    ("one of the two soups was off", [(["lentil soup"], 1)]),
    ("both soups were off", [(["lentil soup"], 2)]),
    ("soup x2 missing", [(["lentil soup"], 2)]),
    ("3x salads missing", [(["garden salad"], 3)]),
    ("a couple of salads were mouldy", [(["garden salad"], 2)]),
    ("all the salads were mouldy", [(["garden salad"], 3)]),
    ("The meals were missing", [(["meal"], None)]),
    ("One meal (the salmon pie) was missing. 13.40 please.", [(["salmon pie"], 1)]),
    ("the salmon meal was missing", [(["salmon pie"], 1)]),
    ("a meal and the soup were missing", [(["meal"], 1), (["lentil soup"], 1)]),
    ("Missing: soup, 2 salads and the brownies", [(["lentil soup"], 1), (["garden salad"], 2), (["brownies"], 1)]),
    ("Refund the whole box QX-7, 59.00, a meal was missing.", [(["meal"], 1)]),
    ("My box never came.", []),
    ("Box QX-7 was fine, thanks", []),
    ("Where is my refund of 11.00?", []),
    ("the delivery was late", []),
    ("The lasagne was missing", []),
])
def test_one_order_many_wordings(text, expected):
    assert read(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Our team order QT-2 was missing two lunches, 2 x 8.75.", [(["team lunch"], 2)]),
    ("QT-2: four lunches short", [(["team lunch"], 4)]),
    ("Lunches missing in QT-2, 5 of them", [(["team lunch"], 5)]),
    ("The team box came late", []),
    ("a meal was missing", [(["team lunch"], 1)]),
])
def test_a_line_is_found_by_part_of_its_name(text, expected):
    assert read(text, TEAM) == expected


def test_each_item_comes_with_the_words_about_it():
    soup, brownies = find_items("The soup in QX-7 was spoiled, photo attached. And the brownies were missing.", LUNCH)
    assert "spoiled" in soup["clause"] and "missing" not in soup["clause"] and "missing" in brownies["clause"]
    (pie, salad) = find_items("The salmon pie was lovely but the salad was missing", LUNCH)
    assert "lovely" in pie["clause"] and "missing" in salad["clause"]


def test_words_that_fit_several_lines_bring_them_all():
    lines = [{"name": "chicken tagine", "price": "12.50"}, {"name": "chicken korma", "price": "13.00"}]
    assert [r["name"] for r in find_items("my chicken was missing", lines)[0]["lines"]] == ["chicken tagine", "chicken korma"]
    assert [r["name"] for r in find_items("my chicken korma was missing", lines)[0]["lines"]] == ["chicken korma"]


def test_an_order_without_lines_names_nothing():
    assert find_items("A meal was missing", None) == find_items("A meal was missing", []) == find_items("", LUNCH) == []


TARTS = [
    {"item": "chicken tagine", "kind": "meal", "price": "12.50", "qty": 2},
    {"item": "lemon tart", "kind": "extra", "price": "4.00", "qty": 3},
    {"item": "delivery and packing", "kind": "fee", "price": "9.00", "qty": 1},
]


@pytest.mark.parametrize(
    "text,item,quantity",
    [  # wordings the examiner wrote in a rehearsal; a digit of an order id was read as how many
        ("Hi there, box ORD-M5 is missing the tagine (12.50). Thanks!", "chicken tagine", 1),
        ("ORD-5 is missing the tagine", "chicken tagine", 1),
        ("Order #5 is missing the tagine", "chicken tagine", 1),
        ("Box AB5 is missing the tagine", "chicken tagine", 1),
        ("BOX-12-B7 is missing the tagine", "chicken tagine", 1),
        ("ORD-M1 missing the tarts, all three of them.", "lemon tart", 3),
        ("The tarts were missing from ORD-M1, two of them.", "lemon tart", 2),
        ("Two tagines were missing from ORD-M4, 2 x 12.50.", "chicken tagine", 2),
        ("2x lemon tart missing", "lemon tart", 2),
        ("lemon tart x2 missing from ORD-M4", "lemon tart", 2),
        ("The tarts were missing from my box", "lemon tart", None),
        ("We only got two of the three tarts", "lemon tart", 1),
        ("Only one of 2 tagines was in the box", "chicken tagine", 1),
        ("Only two tarts came", "lemon tart", None),
        ("Just one tart was missing", "lemon tart", 1),
        ("Only one of the three tarts was missing", "lemon tart", 1),
        ("Only one of the three tarts was in the box", "lemon tart", 2),
    ],
)
def test_an_order_id_is_never_a_quantity(text: str, item: str, quantity: int | None) -> None:
    (found,) = find_items(text, TARTS)
    assert ([r["item"] for r in found["lines"]], found["quantity"]) == ([item], quantity)
