"""The invoice workflow as a LangGraph graph, with a pause for human review.

parse -> extract -> validate -> approve/reject: record
                             -> review: queue_review -> human_review -> record

human_review calls interrupt(): the graph stops and its state is saved in a
SQLite checkpoint file. `resume_review` continues it later, even after a
restart. thread_id = invoice_id (the PDF file name without .pdf).

LangGraph re-runs an interrupted node from its first line when resumed, so
human_review has no side effects. The "waiting" row is written by
queue_review, which finishes before the pause and is not run again.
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
from docsentinel.rules import decide, load_vendors, run_all_rules
from docsentinel.schemas import Invoice

DEFAULT_CHECKPOINTS = "data/checkpoints.db"
ACTIONS = ("approve", "reject")

Extractor = Callable[[str], dict]  # invoice text -> invoice fields


class State(TypedDict, total=False):
    pdf_path: str
    invoice_id: str
    text: str
    invoice: dict | None
    findings: list[dict]  # each: rule, severity, message
    decision: str  # approve / review / reject, from the rules
    final_decision: str  # approve / reject
    reviewer: str | None
    review_note: str | None
    reviewed_at: str | None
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


def check_resume(value: Any) -> dict:
    """Return the review answer if it is valid; ValueError otherwise."""
    if not isinstance(value, dict) or value.get("action") not in ACTIONS:
        action = value.get("action") if isinstance(value, dict) else value
        raise ValueError(f"Unknown review action {action!r}. Use approve or reject.")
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
        return {"text": pdf_to_text(state["pdf_path"])}

    def extract(state: State) -> dict:
        try:
            return {"invoice": extract_fields(state["text"]), "error": None}
        except ValueError as error:  # the model's answer did not fit the schema
            return {"invoice": None, "error": str(error)}

    def validate(state: State) -> dict:
        if state.get("invoice") is None:
            message = f"Extraction failed: {state.get('error')}"
            findings = [
                {"rule": "extraction_failed", "severity": "review", "message": message}
            ]
            return {"findings": findings, "decision": "review"}
        invoice = Invoice(**state["invoice"])
        conn = db.connect(db_path)
        found = run_all_rules(
            invoice,
            load_vendors(),
            db.seen_invoices(conn),
            today or datetime.now(IST).date(),
        )
        conn.close()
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
        answer = check_resume(answer)
        return {
            "final_decision": answer["action"],
            "reviewer": answer.get("reviewer"),
            "review_note": answer.get("note"),
            "reviewed_at": datetime.now(IST).isoformat(timespec="seconds"),
        }

    def record(state: State) -> dict:
        final = state.get("final_decision") or state["decision"]
        invoice = state.get("invoice") or {}
        conn = db.connect(db_path)
        _remember(conn, state)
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


def _config(invoice_id: str) -> dict:
    return {"configurable": {"thread_id": invoice_id}}


def is_waiting(graph: CompiledStateGraph, invoice_id: str) -> bool:
    """True if this invoice is paused at human review."""
    return bool(graph.get_state(_config(invoice_id)).interrupts)


def process_invoice(graph: CompiledStateGraph, pdf_path: str | Path) -> dict:
    """Run one invoice. Returns the final state, or the state with
    "__interrupt__" set when it waits for review.

    ValueError if this invoice was processed before (history is never
    overwritten). A crash mid-run removes the thread so it can be run again.
    """
    invoice_id = Path(pdf_path).stem
    config = _config(invoice_id)
    if graph.get_state(config).values:
        if is_waiting(graph, invoice_id):
            status = "is waiting for review"
        else:
            status = "was already processed"
        raise ValueError(
            f"{invoice_id} {status}. See: docsentinel history {invoice_id}"
        )
    try:
        return graph.invoke(
            {"pdf_path": str(pdf_path), "invoice_id": invoice_id}, config
        )
    except Exception:
        graph.checkpointer.delete_thread(invoice_id)
        raise


def resume_review(
    graph: CompiledStateGraph,
    invoice_id: str,
    action: str,
    reviewer: str,
    note: str,
) -> dict:
    """Give the human decision to a paused invoice and finish its workflow."""
    # Check before resuming: LangGraph keeps a resume value even if the node
    # then fails, so a bad value would be replayed on every later resume.
    answer = check_resume({"action": action, "reviewer": reviewer, "note": note})
    if not is_waiting(graph, invoice_id):
        raise ValueError(f"{invoice_id} is not waiting for review.")
    return graph.invoke(Command(resume=answer), _config(invoice_id))
