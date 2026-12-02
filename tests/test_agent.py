"""The LangGraph workflow. A fake extractor returns the labelled fields, so no
test calls an LLM. Both SQLite files live in tmp_path."""

import json
import sqlite3

import pytest

from docsentinel import agent, db

from .conftest import TODAY

with open("data/labels.jsonl", encoding="utf-8") as f:
    LABELS = [json.loads(line) for line in f]


def fake_extractor(text: str) -> dict:
    """Return the label fields of the invoice whose number is in the text."""
    for label in LABELS:
        if label["fields"]["invoice_number"] in text:
            return label["fields"]
    raise AssertionError("invoice not found in labels")


def pdf(invoice_id: str) -> str:
    return f"data/invoices/{invoice_id}.pdf"


@pytest.fixture
def paths(tmp_path):
    return {"db": tmp_path / "docsentinel.db", "ckpt": tmp_path / "checkpoints.db"}


@pytest.fixture
def make_graph(paths):
    """Build a graph; each call opens a NEW checkpointer, like a restart."""

    def build():
        return agent.build_graph(
            extractor=fake_extractor,
            checkpointer=agent.open_checkpointer(paths["ckpt"]),
            db_path=paths["db"],
            today=TODAY,
        )

    return build


def pending_ids(paths) -> list[str]:
    return [row["invoice_id"] for row in db.pending_reviews(db.connect(paths["db"]))]


def stored(paths, invoice_id: str) -> dict | None:
    return db.get_decision(db.connect(paths["db"]), invoice_id)


def test_clean_invoice_is_approved_without_pause(make_graph, paths):
    state = agent.process_invoice(make_graph(), pdf("INV-0013"))
    assert "__interrupt__" not in state
    assert state["final_decision"] == "approve"
    row = stored(paths, "INV-0013")
    assert row["final_decision"] == "approve"
    assert row["reviewer"] is None
    assert pending_ids(paths) == []


def test_wrong_tax_type_is_rejected_without_pause(make_graph, paths):
    state = agent.process_invoice(make_graph(), pdf("INV-0037"))
    assert "__interrupt__" not in state
    assert state["final_decision"] == "reject"
    assert "wrong_tax_type" in {f["rule"] for f in state["findings"]}
    assert stored(paths, "INV-0037")["final_decision"] == "reject"


def test_review_pauses_then_approve(make_graph, paths):
    graph = make_graph()
    state = agent.process_invoice(graph, pdf("INV-0039"))
    assert "__interrupt__" in state
    payload = state["__interrupt__"][0].value
    assert payload["invoice_id"] == "INV-0039"
    assert payload["findings"][0]["rule"] == "bank_account_changed"
    assert pending_ids(paths) == ["INV-0039"]
    assert stored(paths, "INV-0039")["final_decision"] is None

    final = agent.resume_review(graph, "INV-0039", "approve", "asha", "Called vendor")
    assert final["final_decision"] == "approve"
    row = stored(paths, "INV-0039")
    assert row["final_decision"] == "approve"
    assert row["decision"] == "review"
    assert row["reviewer"] == "asha"
    assert row["review_note"] == "Called vendor"
    assert row["reviewed_at"].endswith("+05:30")
    assert pending_ids(paths) == []
    assert not agent.is_waiting(graph, "INV-0039")


def test_review_then_reject(make_graph, paths):
    graph = make_graph()
    agent.process_invoice(graph, pdf("INV-0039"))
    final = agent.resume_review(graph, "INV-0039", "reject", "asha", "Fake account")
    assert final["final_decision"] == "reject"
    assert stored(paths, "INV-0039")["final_decision"] == "reject"
    assert pending_ids(paths) == []


def test_resume_after_restart(make_graph, paths):
    agent.process_invoice(make_graph(), pdf("INV-0039"))
    new_graph = make_graph()  # new graph object and new checkpointer, same file
    assert agent.is_waiting(new_graph, "INV-0039")
    final = agent.resume_review(new_graph, "INV-0039", "approve", "asha", "ok")
    assert final["final_decision"] == "approve"
    assert pending_ids(paths) == []


def test_invalid_action_keeps_invoice_pending(make_graph, paths):
    graph = make_graph()
    agent.process_invoice(graph, pdf("INV-0039"))
    with pytest.raises(ValueError, match="Unknown review action"):
        agent.resume_review(graph, "INV-0039", "maybe", "asha", "?")
    assert agent.is_waiting(graph, "INV-0039")
    assert pending_ids(paths) == ["INV-0039"]
    # A valid answer still works afterwards.
    final = agent.resume_review(graph, "INV-0039", "reject", "asha", "No")
    assert final["final_decision"] == "reject"


def test_human_review_node_rejects_unknown_action():
    with pytest.raises(ValueError, match="Unknown review action"):
        agent.check_resume({"action": "maybe"})
    with pytest.raises(ValueError):
        agent.check_resume("approve")


def test_resume_does_not_duplicate_rows(make_graph, paths):
    graph = make_graph()
    agent.process_invoice(graph, pdf("INV-0039"))
    agent.resume_review(graph, "INV-0039", "approve", "asha", "ok")
    conn = sqlite3.connect(paths["db"])
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1


def test_same_invoice_twice_is_refused(make_graph, paths):
    graph = make_graph()
    agent.process_invoice(graph, pdf("INV-0013"))
    with pytest.raises(ValueError, match="already processed"):
        agent.process_invoice(graph, pdf("INV-0013"))
    agent.process_invoice(graph, pdf("INV-0039"))
    with pytest.raises(ValueError, match="waiting for review"):
        agent.process_invoice(graph, pdf("INV-0039"))
    assert stored(paths, "INV-0013")["final_decision"] == "approve"


def test_review_of_invoice_not_waiting_is_refused(make_graph):
    graph = make_graph()
    agent.process_invoice(graph, pdf("INV-0013"))
    with pytest.raises(ValueError, match="not waiting"):
        agent.resume_review(graph, "INV-0013", "approve", "asha", "ok")
    with pytest.raises(ValueError, match="not waiting"):
        agent.resume_review(graph, "INV-9999", "approve", "asha", "ok")


def test_crash_mid_run_can_be_retried(make_graph, paths):
    def broken(text: str) -> dict:
        raise ConnectionError("no internet")

    graph = agent.build_graph(
        extractor=broken,
        checkpointer=agent.open_checkpointer(paths["ckpt"]),
        db_path=paths["db"],
        today=TODAY,
    )
    with pytest.raises(ConnectionError):
        agent.process_invoice(graph, pdf("INV-0013"))
    state = agent.process_invoice(make_graph(), pdf("INV-0013"))
    assert state["final_decision"] == "approve"


def crash_once(monkeypatch, name: str) -> None:
    """Make db.<name> fail on its first call only, like a crash mid-write."""
    real = getattr(db, name)
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return real(*args, **kwargs)

    monkeypatch.setattr(db, name, flaky)


def test_retry_after_crash_in_record_is_not_a_self_duplicate(
    make_graph, paths, monkeypatch
):
    # record saves to `invoices` first, then crashes in save_decision.
    crash_once(monkeypatch, "save_decision")
    with pytest.raises(sqlite3.OperationalError):
        agent.process_invoice(make_graph(), pdf("INV-0013"))
    state = agent.process_invoice(make_graph(), pdf("INV-0013"))
    assert "duplicate_invoice" not in {f["rule"] for f in state["findings"]}
    assert state["final_decision"] == "approve"
    assert stored(paths, "INV-0013")["final_decision"] == "approve"


def test_retry_after_crash_in_queue_review_is_not_a_self_duplicate(
    make_graph, paths, monkeypatch
):
    # queue_review saves to `invoices` first, then crashes in save_waiting.
    crash_once(monkeypatch, "save_waiting")
    with pytest.raises(sqlite3.OperationalError):
        agent.process_invoice(make_graph(), pdf("INV-0039"))
    state = agent.process_invoice(make_graph(), pdf("INV-0039"))
    assert "__interrupt__" in state
    assert {f["rule"] for f in state["findings"]} == {"bank_account_changed"}
    assert pending_ids(paths) == ["INV-0039"]


def test_retry_after_crash_in_record_after_review_keeps_the_review(
    make_graph, paths, monkeypatch
):
    agent.process_invoice(make_graph(), pdf("INV-0039"))
    crash_once(monkeypatch, "save_decision")
    with pytest.raises(sqlite3.OperationalError):
        agent.resume_review(make_graph(), "INV-0039", "approve", "asha", "ok")
    state = agent.process_invoice(make_graph(), pdf("INV-0039"))
    assert "duplicate_invoice" not in {f["rule"] for f in state["findings"]}
    row = stored(paths, "INV-0039")
    assert row["final_decision"] == "approve"
    assert row["reviewer"] == "asha"
    assert pending_ids(paths) == []
    conn = sqlite3.connect(paths["db"])
    assert conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 1


def test_review_after_crash_says_decision_is_recorded(make_graph, paths, monkeypatch):
    agent.process_invoice(make_graph(), pdf("INV-0039"))
    crash_once(monkeypatch, "save_decision")
    with pytest.raises(sqlite3.OperationalError):
        agent.resume_review(make_graph(), "INV-0039", "approve", "asha", "ok")
    with pytest.raises(ValueError) as error:
        agent.resume_review(make_graph(), "INV-0039", "reject", "ravi", "changed")
    message = str(error.value)
    assert "decision (APPROVE) is already recorded" in message
    assert "docsentinel process data/invoices/INV-0039.pdf" in message
    # The second answer did not override the first.
    state = agent.process_invoice(make_graph(), pdf("INV-0039"))
    assert state["final_decision"] == "approve"
    assert stored(paths, "INV-0039")["reviewer"] == "asha"
