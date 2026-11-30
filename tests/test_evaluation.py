"""Tests for the scoring code used by evals/run_evals.py (no LLM needed)."""

import copy
import json

from docsentinel.evaluation import compare_fields, decisions_for
from docsentinel.rules import load_vendors

from .conftest import TODAY


def first_label() -> dict:
    with open("data/labels.jsonl", encoding="utf-8") as f:
        return json.loads(f.readline())


def test_identical_invoice_scores_every_field_right():
    want = first_label()["fields"]
    assert all(compare_fields(copy.deepcopy(want), want).values())


def test_small_rounding_is_ok_but_wrong_total_is_not():
    want = first_label()["fields"]
    got = copy.deepcopy(want)
    got["taxable_value"] += 0.004
    got["total"] += 1
    result = compare_fields(got, want)
    assert result["taxable_value"]
    assert not result["total"]


def test_extra_spaces_are_ignored_but_wrong_gstin_is_not():
    want = first_label()["fields"]
    got = copy.deepcopy(want)
    got["vendor_name"] = "  " + want["vendor_name"].replace(" ", "  ")
    got["vendor_gstin"] = want["vendor_gstin"][:-1] + "X"
    result = compare_fields(got, want)
    assert result["vendor_name"]
    assert not result["vendor_gstin"]


def test_missing_line_item_is_wrong():
    want = first_label()["fields"]
    got = copy.deepcopy(want)
    got["line_items"] = got["line_items"][:-1]
    assert not compare_fields(got, want)["line_items"]


def test_failed_extraction_gets_error_decision():
    label = first_label()
    result = decisions_for([label], {label["file"]: None}, load_vendors(), TODAY)
    assert result[label["file"]]["decision"] == "error"
