"""Tests for the public demo logic (no Streamlit, no model, no network)."""

import json
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from docsentinel import demo
from docsentinel.demo import DemoError, Session
from docsentinel.schemas import Invoice

LABELS = [
    json.loads(line)
    for line in Path("data/labels.jsonl").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
FIELDS = {Path(x["file"]).stem: x["fields"] for x in LABELS}
RECORDED = {"model": "fake", "prompt_version": "v2", "note": "", "invoices": FIELDS}


@pytest.fixture
def session(tmp_path):
    s = Session(RECORDED, folder=tmp_path / "visit")
    s.folder.mkdir()
    yield s
    s.close()


def test_recorded_file_is_complete_and_valid():
    data = demo.load_recorded()
    assert len(data["invoices"]) == 100
    for invoice_id, fields in data["invoices"].items():
        assert invoice_id.startswith("INV-")
        assert isinstance(fields, dict)
    valid = 0
    for fields in data["invoices"].values():
        try:
            Invoice(**fields)
        except ValidationError:  # a model mistake is allowed, the rules handle it
            continue
        valid += 1
    assert valid >= 90


def test_build_recorded_skips_failed_answers(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "INV-0001.json").write_text(
        json.dumps({"fields": {"total": 1}, "error": None}), encoding="utf-8"
    )
    (cache / "INV-0002.json").write_text(
        json.dumps({"fields": None, "error": "boom"}), encoding="utf-8"
    )
    (cache / "INV-0003.json").write_text(
        json.dumps({"fields": {"total": 3}, "error": "late failure"}), encoding="utf-8"
    )
    out = tmp_path / "out.json"
    assert demo.build_recorded(cache, out) == 1
    saved = demo.load_recorded(out)
    assert list(saved["invoices"]) == ["INV-0001"]
    assert saved["prompt_version"] == "v2"


def test_clean_removes_escape_codes_everywhere():
    hostile = "\x1b[31mred\x1b[0m" + chr(0x200B)
    assert demo.clean(hostile) == "red"
    assert demo.clean({"a": [hostile]}) == {"a": ["red"]}
    assert demo.clean(5) == 5


def test_summarize_cleans_invoice_text():
    state = {
        "invoice_id": "INV-0001",
        "decision": "review",
        "final_decision": "approved",
        "invoice": {"vendor_name": "\x1b[31mEvil\x1b[0m"},
        "findings": [{"rule": "r", "severity": "review", "message": "\x1b[1mhi"}],
    }
    result = demo.summarize(state)
    assert result["fields"]["vendor_name"] == "Evil"
    assert result["findings"][0]["message"] == "hi"
    assert result["waiting"] is False
    state["__interrupt__"] = [object()]
    waiting = demo.summarize(state)
    assert waiting["waiting"] is True
    assert waiting["final_decision"] is None


def test_invoice_text_and_image():
    text = demo.invoice_text("INV-0003")
    assert "INV" in text or "Invoice" in text or len(text) > 50
    assert demo.page_image("INV-0003").startswith(b"\x89PNG")


@pytest.mark.parametrize("bad", ["../x", "INV-1", "inv-0003", "INV-0003.pdf", ""])
def test_bad_ids_are_refused(bad):
    with pytest.raises(DemoError):
        demo.invoice_text(bad)


def test_missing_pdf_is_refused():
    with pytest.raises(DemoError):
        demo.invoice_text("INV-9999")


def test_remove_old_folders(tmp_path):
    old = tmp_path / f"{demo.FOLDER_PREFIX}old"
    new = tmp_path / f"{demo.FOLDER_PREFIX}new"
    other = tmp_path / "keep-me"
    for folder in (old, new, other):
        folder.mkdir()
    os.utime(old, (1, 1))
    os.utime(other, (1, 1))
    demo.remove_old_folders(3600, base=tmp_path)
    assert not old.exists()
    assert new.exists()
    assert other.exists()


def _first_with(problem):
    for item in LABELS:
        if item["problem"] == problem:
            return Path(item["file"]).stem
    raise AssertionError(problem)


def test_clean_invoice_goes_through_and_is_approved(session):
    result = session.run(_first_with(None))
    assert result["waiting"] is False
    assert result["final_decision"] == "approve"
    assert session.pending() == []
    assert [row["invoice_id"] for row in session.history()] == [result["invoice_id"]]


def test_bank_change_waits_for_a_person(session):
    invoice_id = _first_with("bank_account_changed")
    result = session.run(invoice_id)
    assert result["waiting"] is True
    assert "bank_account_changed" in [f["rule"] for f in result["findings"]]
    assert [row["invoice_id"] for row in session.pending()] == [invoice_id]


def test_verified_bank_change_is_saved_once(session):
    invoice_id = _first_with("bank_account_changed")
    session.run(invoice_id)
    result = session.review(
        invoice_id,
        "approve",
        "Reviewer",
        "Checked with the vendor.",
        update_vendor_bank=True,
        verification="Called the vendor on the number in our records.",
    )
    assert result["waiting"] is False
    assert len(result["vendor_changes"]) == 1


def test_review_needs_name_note_and_verification(session):
    invoice_id = _first_with("bank_account_changed")
    session.run(invoice_id)
    with pytest.raises(DemoError):
        session.review(invoice_id, "approve", "", "note")
    with pytest.raises(DemoError):
        session.review(invoice_id, "approve", "x" * 31, "note")
    with pytest.raises(DemoError):
        session.review(invoice_id, "approve", "Name", "n" * 201)
    with pytest.raises(DemoError):
        session.review(invoice_id, "maybe", "Name", "note")
    with pytest.raises(DemoError):
        session.review(invoice_id, "approve", "Name", "note", update_vendor_bank=True)


def test_run_limit_and_unknown_invoice(tmp_path):
    s = Session(RECORDED, max_runs=1, folder=tmp_path / "visit")
    s.folder.mkdir()
    try:
        s.run(_first_with(None))
        with pytest.raises(DemoError, match="Limit reached"):
            s.run(sorted(FIELDS)[5])
        with pytest.raises(DemoError):
            s.run("INV-9999")
    finally:
        s.close()


def test_close_removes_the_private_folder(tmp_path):
    s = Session(RECORDED, folder=tmp_path / "visit")
    s.folder.mkdir()
    s.close()
    assert not s.folder.exists()
