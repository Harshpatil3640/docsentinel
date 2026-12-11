"""DocSentinel command line: uv run docsentinel <command>."""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def main() -> None:
    parser = argparse.ArgumentParser(prog="docsentinel")
    commands = parser.add_subparsers(dest="command", required=True)

    extract = commands.add_parser("extract", help="extract fields from one PDF")
    extract.add_argument("pdf", help="path to an invoice PDF")
    extract.add_argument("--show-text", action="store_true", help="print PDF text")

    validate = commands.add_parser("validate", help="extract, then check the rules")
    validate.add_argument("pdf", help="path to an invoice PDF")
    validate.add_argument(
        "--save", action="store_true", help="remember it, to catch duplicates later"
    )

    # Human review workflow (v0.5)
    process = commands.add_parser("process", help="run the workflow on one PDF")
    process.add_argument("pdf", help="path to an invoice PDF")
    commands.add_parser("pending", help="list invoices waiting for review")
    review = commands.add_parser("review", help="approve or reject a paused invoice")
    review.add_argument("invoice_id", help="for example INV-0039")
    action = review.add_mutually_exclusive_group(required=True)
    action.add_argument("--approve", action="store_true")
    action.add_argument("--reject", action="store_true")
    review.add_argument("--note", required=True, help="why you decided this")
    review.add_argument("--reviewer", default=_username(), help="default: your login")
    review.add_argument(
        "--update-vendor-bank",
        action="store_true",
        help="also save the invoice's bank account as the vendor's (needs approve)",
    )
    review.add_argument(
        "--verification", help="how you confirmed the new account with the vendor"
    )
    history = commands.add_parser("history", help="show the stored result")
    history.add_argument("invoice_id", help="for example INV-0039")
    for sub in (process, commands.choices["pending"], review, history):
        sub.add_argument("--db", default="docsentinel.db", help="results database")
        sub.add_argument(
            "--checkpoints", default="data/checkpoints.db", help="paused workflows"
        )
    for sub in (extract, validate, process, review):
        sub.add_argument(
            "--trace", action="store_true", help="send a trace to local Phoenix"
        )
    vendor_history = commands.add_parser(
        "vendor-history", help="show approved changes to one vendor"
    )
    vendor_history.add_argument("gstin", help="the vendor's GSTIN")
    vendor_history.add_argument("--db", default="docsentinel.db")
    args = parser.parse_args()

    if getattr(args, "trace", False):
        from docsentinel.tracing import setup_tracing

        setup_tracing()

    if args.command in ("process", "pending", "review", "history", "vendor-history"):
        try:
            _workflow(args)
        except ValueError as error:
            raise SystemExit(f"Error: {_clean(error)}") from None
        return

    from docsentinel.extraction import extract_invoice
    from docsentinel.llm import get_llm
    from docsentinel.parsing import pdf_to_text
    from docsentinel.security import (
        InputRejected,
        check_file_size,
        check_grounding,
        check_suspicious_content,
        check_text_size,
    )

    try:
        check_file_size(args.pdf)
        text = pdf_to_text(args.pdf)
        check_text_size(text)
    except InputRejected as error:
        raise SystemExit(f"Error: {error}") from None

    if args.command == "extract":
        if args.show_text:
            print(_clean(text), end="\n\n")
        invoice = extract_invoice(text, get_llm())
        print(json.dumps(invoice.model_dump(), indent=2))  # JSON escapes controls

    elif args.command == "validate":
        from docsentinel import db
        from docsentinel.rules import decide, load_vendors, run_all_rules

        invoice = extract_invoice(text, get_llm())
        conn = db.connect()
        findings = run_all_rules(
            invoice, load_vendors(), db.seen_invoices(conn), datetime.now(IST).date()
        )
        findings += check_suspicious_content(text)
        findings += check_grounding(invoice, text)
        decision = decide(findings)

        print(
            f"Invoice {_clean(invoice.invoice_number)} "
            f"from {_clean(invoice.vendor_name)}"
        )
        if not findings:
            print("  All checks passed")
        for f in findings:
            print(f"  [{f.severity.upper()}] {f.rule}: {_clean(f.message)}")
        print(f"Decision: {decision.upper()}")

        if args.save:
            db.save_invoice(
                conn, invoice.vendor_gstin, invoice.invoice_number, args.pdf, decision
            )
            print("Saved to docsentinel.db")


def _username() -> str:
    try:
        return os.getlogin()
    except OSError:
        return "unknown"


def _clean(value: object) -> str:
    """Text from an invoice is untrusted: remove escape codes before printing."""
    from docsentinel.security import sanitize_for_terminal

    return sanitize_for_terminal(str(value))


def _print_findings(findings: list[dict]) -> None:
    if not findings:
        print("  All checks passed")
    for f in findings:
        print(f"  [{f['severity'].upper()}] {f['rule']}: {_clean(f['message'])}")


def _workflow(args: argparse.Namespace) -> None:
    """Run the process / pending / review / history / vendor-history commands."""
    from docsentinel import agent, db

    conn = db.connect(args.db)
    if args.command == "vendor-history":
        changes = db.vendor_changes(conn, vendor_gstin=args.gstin)
        if not changes:
            print(f"No approved changes for vendor {_clean(args.gstin)}.")
        for c in changes:
            _print_vendor_change(c)
        return

    if args.command == "pending":
        waiting = db.pending_reviews(conn)
        if not waiting:
            print("No invoices waiting for review.")
        for row in waiting:
            print(
                f"{_clean(row['invoice_id'])}  {_clean(row['vendor_name'])}  "
                f"total {row['total']}"
            )
            _print_findings(row["findings"])
        return

    if args.command == "history":
        row = db.get_decision(conn, args.invoice_id)
        if row is None:
            raise ValueError(f"No stored result for {args.invoice_id}.")
        print(
            f"{_clean(row['invoice_id'])}  {_clean(row['vendor_name'])}  "
            f"total {row['total']}"
        )
        _print_findings(row["findings"])
        print(f"Rules decision: {row['decision'].upper()}")
        if row["final_decision"] is None:
            print("Final decision: WAITING FOR REVIEW")
            return
        print(f"Final decision: {row['final_decision'].upper()}")
        if row["reviewer"]:
            print(f"Reviewer: {_clean(row['reviewer'])}  at {row['reviewed_at']}")
            print(f"Note: {_clean(row['review_note'])}")
        changes = db.vendor_changes(conn, invoice_id=args.invoice_id)
        if not changes:
            print("Vendor data: not changed by this review")
        for c in changes:
            print("Vendor data: UPDATED by this review")
            _print_vendor_change(c)
        print(f"Recorded at: {row['recorded_at']}")
        return

    graph = agent.build_graph(
        checkpointer=agent.open_checkpointer(args.checkpoints), db_path=args.db
    )
    if args.command == "process":
        state = agent.process_invoice(graph, args.pdf)
    else:
        decision = "approve" if args.approve else "reject"
        state = agent.resume_review(
            graph,
            args.invoice_id,
            decision,
            args.reviewer,
            args.note,
            update_vendor_bank=args.update_vendor_bank,
            verification=args.verification,
        )

    invoice = state.get("invoice") or {}
    print(
        f"Invoice {_clean(state['invoice_id'])} from {_clean(invoice.get('vendor_name'))}"
    )
    _print_findings(state["findings"])
    if "__interrupt__" in state:
        print(f"WAITING FOR REVIEW: {_clean(state['invoice_id'])}")
        print(
            f"Next: docsentinel review {_clean(state['invoice_id'])} --approve|--reject"
        )
        return
    if state.get("reviewer"):
        print(
            f"Reviewed by {_clean(state['reviewer'])}: {_clean(state['review_note'])}"
        )
    for c in db.vendor_changes(conn, invoice_id=state["invoice_id"]):
        print(
            f"Vendor {c['field']} updated: "
            f"{_clean(c['old_value'])} -> {_clean(c['new_value'])}"
        )
    print(f"Decision: {state['final_decision'].upper()}")


def _print_vendor_change(c: dict) -> None:
    print(f"  {c['changed_at']}  {_clean(c['vendor_gstin'])}  {c['field']}")
    print(f"    {_clean(c['old_value'])} -> {_clean(c['new_value'])}")
    print(
        f"    approved by {_clean(c['approved_by'])} on invoice "
        f"{_clean(c['invoice_id'])}"
    )
    print(f"    verification: {_clean(c['verification'])}")
