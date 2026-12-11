"""Vendor memory: a verified bank change can update the vendor (D13).
No LLM calls; both SQLite files live in tmp_path."""

import shutil
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from docsentinel import agent, db, main
from docsentinel.evaluation import decisions_for
from docsentinel.parsing import pdf_to_text
from docsentinel.rules import load_vendors

from .conftest import TODAY
from .test_agent import LABELS, crash_once, fake_extractor, pdf

VERIFIED = "Called the vendor on the number in our records, account confirmed"
LABEL = next(lab for lab in LABELS if lab["file"].endswith("INV-0039.pdf"))
GSTIN = LABEL["fields"]["vendor_gstin"]
NEW_ACCOUNT = LABEL["fields"]["bank_account"]  # the account printed on INV-0039
OLD_ACCOUNT = load_vendors()[GSTIN]["bank_account"]  # the account in vendors.csv


@pytest.fixture
def paths(tmp_path):
    return {
        "db": tmp_path / "docsentinel.db",
        "ckpt": tmp_path / "checkpoints.db",
        "dir": tmp_path,
    }


def graph_for(paths, extractor=fake_extractor):
    return agent.build_graph(
        extractor=extractor,
        checkpointer=agent.open_checkpointer(paths["ckpt"]),
        db_path=paths["db"],
        today=TODAY,
    )


def changes(paths) -> list[dict]:
    return db.vendor_changes(db.connect(paths["db"]))


def pending_ids(paths) -> list[str]:
    return [row["invoice_id"] for row in db.pending_reviews(db.connect(paths["db"]))]


def next_invoice(paths, invoice_id: str, bank_account: str) -> dict:
    """Process a new invoice from the same vendor (new number, so not a
    duplicate) and return its final or paused state."""
    fields = {
        **LABEL["fields"],
        "invoice_number": f"V010-2026-{invoice_id[-4:]}",
        "bank_account": bank_account,
    }
    copy = paths["dir"] / f"{invoice_id}.pdf"
    shutil.copy(pdf("INV-0039"), copy)
    # Like a real invoice, the text shows the values the model returns.
    text = (
        pdf_to_text(copy)
        .replace(LABEL["fields"]["invoice_number"], fields["invoice_number"])
        .replace(NEW_ACCOUNT, bank_account)
    )
    with patch.object(agent, "pdf_to_text", lambda path: text):
        return agent.process_invoice(graph_for(paths, lambda _: fields), copy)


def rules_of(state: dict) -> set[str]:
    return {f["rule"] for f in state["findings"]}


def paused_inv_0039(paths):
    graph = graph_for(paths)
    state = agent.process_invoice(graph, pdf("INV-0039"))
    assert "__interrupt__" in state
    assert rules_of(state) == {"bank_account_changed"}
    return graph


def test_approve_without_flag_does_not_change_vendor(paths):
    graph = paused_inv_0039(paths)
    final = agent.resume_review(graph, "INV-0039", "approve", "asha", "One-off ok")
    assert final["final_decision"] == "approve"
    assert changes(paths) == []
    later = next_invoice(paths, "INV-9001", NEW_ACCOUNT)
    assert "bank_account_changed" in rules_of(later)


def test_approve_with_verified_flag_updates_vendor(paths):
    csv_before = Path("data/vendors.csv").read_bytes()
    graph = paused_inv_0039(paths)
    final = agent.resume_review(
        graph, "INV-0039", "approve", "asha", "Bank changed", True, VERIFIED
    )
    assert final["final_decision"] == "approve"

    [change] = changes(paths)
    assert change["vendor_gstin"] == GSTIN
    assert change["field"] == "bank_account"
    assert change["old_value"] == OLD_ACCOUNT
    assert change["new_value"] == NEW_ACCOUNT  # taken from the invoice
    assert change["approved_by"] == "asha"
    assert change["verification"] == VERIFIED
    assert change["invoice_id"] == "INV-0039"
    assert change["changed_at"].endswith("+05:30")

    new_account = next_invoice(paths, "INV-9001", NEW_ACCOUNT)
    assert rules_of(new_account) == set()
    assert new_account["final_decision"] == "approve"
    old_account = next_invoice(paths, "INV-9002", OLD_ACCOUNT)
    assert rules_of(old_account) == {"bank_account_changed"}

    assert Path("data/vendors.csv").read_bytes() == csv_before  # never edited


@pytest.mark.parametrize("verification", [None, "", "   ", "phoned"])
def test_flag_needs_a_real_verification(paths, verification):
    graph = paused_inv_0039(paths)
    with pytest.raises(ValueError, match="needs --verification"):
        agent.resume_review(
            graph, "INV-0039", "approve", "asha", "ok", True, verification
        )
    assert agent.is_waiting(graph, "INV-0039")
    assert pending_ids(paths) == ["INV-0039"]
    assert changes(paths) == []
    # Refused before resuming: a valid answer still works afterwards.
    final = agent.resume_review(graph, "INV-0039", "reject", "asha", "Not verified")
    assert final["final_decision"] == "reject"
    assert changes(paths) == []


def test_flag_with_reject_is_refused(paths):
    graph = paused_inv_0039(paths)
    with pytest.raises(ValueError, match="only allowed with --approve"):
        agent.resume_review(graph, "INV-0039", "reject", "asha", "no", True, VERIFIED)
    assert agent.is_waiting(graph, "INV-0039")
    assert pending_ids(paths) == ["INV-0039"]
    assert changes(paths) == []
    # Refused before resuming: a valid answer still works afterwards.
    final = agent.resume_review(graph, "INV-0039", "reject", "asha", "Not verified")
    assert final["final_decision"] == "reject"
    assert changes(paths) == []


def test_flag_without_bank_change_finding_is_refused(paths):
    graph = graph_for(paths)
    state = agent.process_invoice(graph, pdf("INV-0001"))
    assert rules_of(state) == {"unknown_vendor"}
    with pytest.raises(ValueError, match="flagged bank_account_changed"):
        agent.resume_review(graph, "INV-0001", "approve", "asha", "ok", True, VERIFIED)
    assert agent.is_waiting(graph, "INV-0001")
    assert changes(paths) == []
    # Approving an unknown vendor approves only that invoice (D13).
    agent.resume_review(graph, "INV-0001", "approve", "asha", "Known supplier")
    assert changes(paths) == []
    assert state["invoice"]["vendor_gstin"] not in load_vendors()


def test_crash_after_vendor_change_gives_one_row(paths, monkeypatch):
    graph = paused_inv_0039(paths)
    # record writes the vendor change, then crashes saving the decision.
    crash_once(monkeypatch, "save_decision")
    with pytest.raises(sqlite3.OperationalError):
        agent.resume_review(graph, "INV-0039", "approve", "asha", "ok", True, VERIFIED)
    assert len(changes(paths)) == 1
    final = agent.process_invoice(graph_for(paths), pdf("INV-0039"))  # retry
    assert final["final_decision"] == "approve"
    [change] = changes(paths)
    assert change["old_value"] == OLD_ACCOUNT  # not overwritten by the retry


def test_vendor_changes_is_append_only(paths):
    graph = paused_inv_0039(paths)
    agent.resume_review(graph, "INV-0039", "approve", "asha", "ok", True, VERIFIED)
    conn = db.connect(paths["db"])
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE vendor_changes SET new_value = '1'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM vendor_changes")
    assert len(changes(paths)) == 1


def test_evaluation_ignores_vendor_memory(paths):
    extracted = {lab["file"]: lab["fields"] for lab in LABELS}
    before = decisions_for(LABELS, extracted, load_vendors(), TODAY)
    graph = paused_inv_0039(paths)
    agent.resume_review(graph, "INV-0039", "approve", "asha", "ok", True, VERIFIED)
    assert len(changes(paths)) == 1
    after = decisions_for(LABELS, extracted, load_vendors(), TODAY)
    assert after == before
    assert after["invoices/INV-0039.pdf"]["found"] == {"bank_account_changed"}
    # The evaluation code never reads the vendor memory.
    for path in ("src/docsentinel/evaluation.py", "evals/run_evals.py"):
        source = Path(path).read_text(encoding="utf-8")
        assert "vendor_changes" not in source
        assert "effective_vendors" not in source


def run_cli(monkeypatch, capsys, *args: str) -> str:
    monkeypatch.setattr(sys, "argv", ["docsentinel", *args])
    main()
    return capsys.readouterr().out


def test_vendor_history_and_history_show_the_change(paths, monkeypatch, capsys):
    graph = paused_inv_0039(paths)
    agent.resume_review(graph, "INV-0039", "approve", "asha", "ok", True, VERIFIED)
    out = run_cli(
        monkeypatch, capsys, "vendor-history", GSTIN, "--db", str(paths["db"])
    )
    assert f"{OLD_ACCOUNT} -> {NEW_ACCOUNT}" in out
    assert "approved by asha on invoice INV-0039" in out
    assert VERIFIED in out
    out = run_cli(monkeypatch, capsys, "history", "INV-0039", "--db", str(paths["db"]))
    assert "Vendor data: UPDATED by this review" in out


def test_history_says_when_vendor_was_not_changed(paths, monkeypatch, capsys):
    graph = paused_inv_0039(paths)
    agent.resume_review(graph, "INV-0039", "approve", "asha", "ok")
    out = run_cli(monkeypatch, capsys, "history", "INV-0039", "--db", str(paths["db"]))
    assert "Vendor data: not changed by this review" in out
