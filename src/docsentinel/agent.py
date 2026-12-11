"""The invoice workflow as a LangGraph graph, with a pause for human review.

parse -> extract -> validate -> approve/reject: record
                             -> review: queue_review -> human_review -> record

human_review calls interrupt(): the graph stops and its state is saved in a
SQLite checkpoint file. `resume_review` continues it later, even after a
restart. thread_id = invoice_id (the PDF file name without .pdf).

LangGraph re-runs an interrupted node from its first line when resumed, so
human_review has no side effects. The "waiting" row is written by
queue_review, which finishes before the pause and is not run again.

Security (see SECURITY.md): the file is size-checked before it is read, and
an oversized file is rejected without calling the model. After extraction,
validate also looks for text that talks to an AI (suspicious_content) and for
model values that are not in the document (ungrounded_field). Both go to a
human; neither can approve anything.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from docsentinel import IST, db
from docsentinel.parsing import pdf_to_text
from docsentinel.rules import Finding, decide, load_vendors, run_all_rules
from docsentinel.schemas import Invoice
from docsentinel.security import (
    InputRejected,
    check_file_size,
    check_grounding,
    check_suspicious_content,
    check_text_size,
)

DEFAULT_CHECKPOINTS = "data/checkpoints.db"
ACTIONS = ("approve", "reject")
MIN_VERIFICATION = 10  # characters in the --verification note
# A bank change cannot be saved from an invoice that also looks tampered with.
BLOCKS_VENDOR_UPDATE = ("suspicious_content", "ungrounded_field")

Extractor = Callable[[str], dict]  # invoice text -> invoice fields


class State(TypedDict, total=False):
    pdf_path: str
    invoice_id: str
    text: str
    input_error: str | None  # set when the file was refused (too big)
    invoice: dict | None
    findings: list[dict]  # each: rule, severity, message
    decision: str  # approve / review / reject, from the rules
    final_decision: str  # approve / reject
    reviewer: str | None
    review_note: str | None
    reviewed_at: str | None
    update_vendor_bank: bool  # reviewer asked to save the new bank account
    verification: str | None  # how the bank change was verified
    error: str | None


def llm_extractor(text: str) -> dict:
    """The real extraction: ask the default LLM."""
    from docsentinel.extraction import extract_invoice
    from docsentinel.llm import get_llm

    return extract_invoice(text, get_llm()).model_dump()


def open_checkpointer(path: str | Path = DEFAULT_CHECKPOINTS) -> SqliteSaver:
    """Return a checkpointer that saves graph state in a SQLite file."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


def check_resume(value: Any, findings: list[dict] | None = None) -> dict:
    """Return the review answer if it is valid; ValueError otherwise.

    A vendor bank update needs: approve, a bank_account_changed finding, and
    a verification note of at least MIN_VERIFICATION characters. It is also
    refused when the invoice has a suspicious_content or ungrounded_field
    finding: the new account could come from an attacker.
    """
    if not isinstance(value, dict) or value.get("action") not in ACTIONS:
        action = value.get("action") if isinstance(value, dict) else value
        raise ValueError(f"Unknown review action {action!r}. Use approve or reject.")
    if value.get("update_vendor_bank"):
        if value["action"] != "approve":
            raise ValueError("--update-vendor-bank is only allowed with --approve.")
        rules = {f["rule"] for f in findings or []}
        if "bank_account_changed" not in rules:
            raise ValueError(
                "--update-vendor-bank is only allowed when the invoice was "
                "flagged bank_account_changed."
            )
        blocked = [rule for rule in BLOCKS_VENDOR_UPDATE if rule in rules]
        if blocked:
            raise ValueError(
                "--update-vendor-bank is not allowed: this invoice also has "
                f"{', '.join(blocked)}. Approve without --update-vendor-bank, "
                "or reject it."
            )
        if len((value.get("verification") or "").strip()) < MIN_VERIFICATION:
            raise ValueError(
                "--update-vendor-bank needs --verification: how you confirmed "
                f"the new account with the vendor (at least {MIN_VERIFICATION} "
                "characters)."
            )
    return value


def build_graph(
    extractor: Extractor | None = None,
    checkpointer: SqliteSaver | None = None,
    db_path: str | Path = db.DEFAULT_DB,
    today: date | None = None,
) -> CompiledStateGraph:
    """Build the workflow. Tests pass a fake extractor and a fixed `today`."""
    extract_fields = extractor or llm_extractor
    checkpointer = checkpointer or open_checkpointer()

    def parse(state: State) -> dict:
        try:
            check_file_size(state["pdf_path"])  # before reading the file
            text = pdf_to_text(state["pdf_path"])
            check_text_size(text)
        except InputRejected as error:
            return {"text": "", "input_error": str(error)}
        return {"text": text, "input_error": None}

    def extract(state: State) -> dict:
        if state.get("input_error"):  # refused input never reaches the model
            return {"invoice": None, "error": state["input_error"]}
        try:
            return {"invoice": extract_fields(state["text"]), "error": None}
        except ValueError as error:  # the model's answer did not fit the schema
            return {"invoice": None, "error": str(error)}

    def validate(state: State) -> dict:
        if state.get("input_error"):
            refused = Finding(
                "input_rejected", "reject", f"Input refused: {state['input_error']}"
            )
            return {"findings": [asdict(refused)], "decision": "reject"}
        text = state.get("text") or ""
        suspicious = check_suspicious_content(text)
        if state.get("invoice") is None:
            message = f"Extraction failed: {state.get('error')}"
            findings = [
                {"rule": "extraction_failed", "severity": "review", "message": message}
            ]
            findings += [asdict(f) for f in suspicious]
            return {"findings": findings, "decision": "review"}
        invoice = Invoice(**state["invoice"])
        conn = db.connect(db_path)
        found = run_all_rules(
            invoice,
            db.effective_vendors(conn, load_vendors()),  # csv + approved changes
            db.seen_invoices(conn),
            today or datetime.now(IST).date(),
        )
        conn.close()
        found += suspicious
        found += check_grounding(invoice, text)
        return {"findings": [asdict(f) for f in found], "decision": decide(found)}

    def queue_review(state: State) -> dict:
        conn = db.connect(db_path)
        _remember(conn, state)
        invoice = state.get("invoice") or {}
        db.save_waiting(
            conn,
            state["invoice_id"],
            state["pdf_path"],
            invoice.get("vendor_name"),
            invoice.get("total"),
            state["findings"],
        )
        conn.close()
        return {}

    def human_review(state: State) -> dict:
        # Runs again from here on resume: no writes before interrupt().
        invoice = state.get("invoice") or {}
        answer = interrupt(
            {
                "invoice_id": state["invoice_id"],
                "vendor_name": invoice.get("vendor_name"),
                "total": invoice.get("total"),
                "findings": state["findings"],
            }
        )
        answer = check_resume(answer, state["findings"])
        return {
            "final_decision": answer["action"],
            "reviewer": answer.get("reviewer"),
            "review_note": answer.get("note"),
            "reviewed_at": datetime.now(IST).isoformat(timespec="seconds"),
            "update_vendor_bank": bool(answer.get("update_vendor_bank")),
            "verification": answer.get("verification"),
        }

    def record(state: State) -> dict:
        final = state.get("final_decision") or state["decision"]
        invoice = state.get("invoice") or {}
        conn = db.connect(db_path)
        _remember(conn, state)
        if final == "approve" and state.get("update_vendor_bank"):
            _update_vendor_bank(conn, state)
        db.save_decision(
            conn,
            {
                "invoice_id": state["invoice_id"],
                "file": state["pdf_path"],
                "vendor_name": invoice.get("vendor_name"),
                "total": invoice.get("total"),
                "findings": state["findings"],
                "decision": state["decision"],
                "final_decision": final,
                "reviewer": state.get("reviewer"),
                "review_note": state.get("review_note"),
                "reviewed_at": state.get("reviewed_at"),
                "recorded_at": datetime.now(IST).isoformat(timespec="seconds"),
            },
        )
        conn.close()
        return {"final_decision": final}

    graph = StateGraph(State)
    graph.add_node("parse", parse)
    graph.add_node("extract", extract)
    graph.add_node("validate", validate)
    graph.add_node("queue_review", queue_review)
    graph.add_node("human_review", human_review)
    graph.add_node("record", record)
    graph.add_edge(START, "parse")
    graph.add_edge("parse", "extract")
    graph.add_edge("extract", "validate")
    graph.add_conditional_edges(
        "validate",
        lambda state: "queue_review" if state["decision"] == "review" else "record",
        ["queue_review", "record"],
    )
    graph.add_edge("queue_review", "human_review")
    graph.add_edge("human_review", "record")
    graph.add_edge("record", END)
    return graph.compile(checkpointer=checkpointer)


def _remember(conn: sqlite3.Connection, state: State) -> None:
    """Add the invoice to the duplicate check (ignored if already there)."""
    invoice = state.get("invoice")
    if invoice:
        db.save_invoice(
            conn,
            invoice["vendor_gstin"],
            invoice["invoice_number"],
            state["pdf_path"],
            state["decision"],
        )


def _update_vendor_bank(conn: sqlite3.Connection, state: State) -> None:
    """Save the invoice's bank account as the vendor's new account.

    The account comes from the extracted invoice, never from the reviewer.
    Safe to repeat: a second call for the same invoice is ignored.
    """
    invoice = state["invoice"]
    gstin = invoice["vendor_gstin"]
    current = db.effective_vendors(conn, load_vendors()).get(gstin, {})
    db.save_vendor_change(
        conn,
        {
            "vendor_gstin": gstin,
            "field": "bank_account",
            "old_value": current.get("bank_account"),
            "new_value": invoice["bank_account"],
            "invoice_id": state["invoice_id"],
            "approved_by": state.get("reviewer") or "unknown",
            "verification": state["verification"].strip(),
            "changed_at": datetime.now(IST).isoformat(timespec="seconds"),
        },
    )


def _config(invoice_id: str) -> dict:
    return {"configurable": {"thread_id": invoice_id}}


def is_waiting(graph: CompiledStateGraph, invoice_id: str) -> bool:
    """True if this invoice is paused at human review."""
    return bool(graph.get_state(_config(invoice_id)).interrupts)


def process_invoice(graph: CompiledStateGraph, pdf_path: str | Path) -> dict:
    """Run one invoice. Returns the final state, or the state with
    "__interrupt__" set when it waits for review.

    ValueError if this invoice was processed before (history is never
    overwritten). If an earlier run crashed, it continues from the node that
    failed. Starting over would run validate again, and the invoice, already
    saved by that run, would be flagged as a duplicate of itself.
    """
    invoice_id = Path(pdf_path).stem
    config = _config(invoice_id)
    state = graph.get_state(config)
    if state.interrupts:
        raise ValueError(f"{invoice_id} is waiting for review.")
    if state.values and not state.next:
        raise ValueError(
            f"{invoice_id} was already processed. See: docsentinel history {invoice_id}"
        )
    if state.next:  # a crashed run: continue it
        return graph.invoke(None, config, durability="sync")
    # "sync": each node's checkpoint is on disk before the next node runs.
    return graph.invoke(
        {"pdf_path": str(pdf_path), "invoice_id": invoice_id},
        config,
        durability="sync",
    )


def resume_review(
    graph: CompiledStateGraph,
    invoice_id: str,
    action: str,
    reviewer: str,
    note: str,
    update_vendor_bank: bool = False,
    verification: str | None = None,
) -> dict:
    """Give the human decision to a paused invoice and finish its workflow.

    update_vendor_bank=True also saves the invoice's bank account as the
    vendor's new account (only after a verified bank change, see D13).
    """
    answer = {
        "action": action,
        "reviewer": reviewer,
        "note": note,
        "update_vendor_bank": update_vendor_bank,
        "verification": verification,
    }
    state = graph.get_state(_config(invoice_id))
    if state.next and not state.interrupts and state.values.get("final_decision"):
        # Reviewed, then the run crashed. Never override the given decision.
        raise ValueError(
            f"{invoice_id}: the decision "
            f"({state.values['final_decision'].upper()}) is already recorded, "
            "but the run did not finish. To finish it, run: "
            f"docsentinel process {state.values['pdf_path']}"
        )
    if not state.interrupts:
        raise ValueError(f"{invoice_id} is not waiting for review.")
    # Check before resuming: LangGraph keeps a resume value even if the node
    # then fails, so a bad value would be replayed on every later resume.
    check_resume(answer, state.values["findings"])
    return graph.invoke(Command(resume=answer), _config(invoice_id), durability="sync")
