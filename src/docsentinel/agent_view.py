"""What an AI assistant may see through the MCP server.

Invoice text is hostile (see SECURITY.md). Anything the assistant reads goes
into its context, so a vendor name or a message with a quoted snippet could
carry instructions to the assistant itself. This module is the filter:
only ids that match a strict pattern, numbers, and fixed wording get through.
Free text from an invoice, from the model or from a reviewer never does.

No MCP import here, so these checks are tested in every CI run.
"""

import math
import re
from pathlib import Path


class UserError(ValueError):
    """An expected refusal. Its message is fixed text and safe to show."""


# File names and invoice ids: letters, digits, dot, dash, underscore.
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
GSTIN_RE = re.compile(r"[0-9A-Z]{15}")
TIME_RE = re.compile(r"[0-9T:+.\-]{10,40}")

DECISIONS = ("approve", "review", "reject")
FINAL_DECISIONS = ("approve", "reject")
WAITING = "waiting_for_human_review"

# One fixed sentence per rule. The real messages can quote invoice text.
RULE_MEANING = {
    "missing_fields": "A required field is missing.",
    "invalid_gstin": "A GSTIN is not valid.",
    "wrong_tax_type": "The tax type does not fit the states (CGST/SGST vs IGST).",
    "tax_math_error": "The tax amount does not match the line rates.",
    "line_items_mismatch": "The line items do not add up.",
    "total_mismatch": "The total does not match taxable value plus tax.",
    "future_date": "The invoice date is in the future.",
    "bad_date": "A date is not in a valid format.",
    "due_before_invoice": "The due date is before the invoice date.",
    "duplicate_invoice": "This invoice was already processed.",
    "unknown_vendor": "The vendor is not in the vendor master.",
    "bank_account_changed": "The bank account differs from the vendor master.",
    "suspicious_content": "The document text looks like an instruction to an AI.",
    "ungrounded_field": "A key value is not found in the document text.",
    "input_rejected": "The file was refused (too large).",
    "extraction_failed": "The model could not read the invoice.",
}
UNKNOWN_RULE = "See the DocSentinel command line for details."


def pdf_in_inbox(inbox: str | Path, filename: str) -> Path:
    """Return the PDF path if filename is a plain PDF name inside the inbox.

    No folders, no absolute paths, no "..", and a link that points outside the
    inbox is refused. The error text does not show any path.
    """
    if (
        not isinstance(filename, str)
        or not filename.lower().endswith(".pdf")
        or not NAME_RE.fullmatch(filename)
    ):
        raise UserError("filename must be a plain PDF file name, like INV-0001.pdf")
    root = Path(inbox).resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        raise UserError(f"{filename} was not found in the inbox")
    return path


def check_invoice_id(invoice_id: str) -> str:
    if not isinstance(invoice_id, str) or not NAME_RE.fullmatch(invoice_id):
        raise UserError("invoice_id must look like INV-0001")
    return invoice_id


def check_gstin(gstin: str) -> str:
    if not isinstance(gstin, str) or not GSTIN_RE.fullmatch(gstin):
        raise UserError("gstin must be 15 capital letters and digits")
    return gstin


def _id(value: object) -> str:
    text = str(value)
    return text if NAME_RE.fullmatch(text) else "(invalid id)"


def _choice(value: object, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    return value if value in allowed else "unknown"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _time(value: object) -> str | None:
    text = str(value) if value is not None else ""
    return text if TIME_RE.fullmatch(text) else None


def mask_account(value: object) -> str:
    """Show only the last 4 digits of an account number."""
    digits = re.sub(r"\D", "", str(value or ""))
    return "****" + digits[-4:] if len(digits) >= 4 else "****"


def view_findings(findings: list[dict]) -> list[dict]:
    return [
        {
            "rule": f["rule"] if f.get("rule") in RULE_MEANING else "other",
            "severity": _choice(f.get("severity"), ("reject", "review")),
            "meaning": RULE_MEANING.get(f.get("rule"), UNKNOWN_RULE),
        }
        for f in findings
    ]


def view_state(state: dict) -> dict:
    """The result of processing one invoice."""
    waiting = "__interrupt__" in state
    invoice_id = _id(state["invoice_id"])
    invoice = state.get("invoice") or {}
    return {
        "invoice_id": invoice_id,
        "status": WAITING if waiting else "decided",
        "rules_decision": _choice(state.get("decision"), DECISIONS),
        "final_decision": None
        if waiting
        else _choice(state.get("final_decision"), FINAL_DECISIONS),
        "total": _number(invoice.get("total")),
        "findings": view_findings(state.get("findings") or []),
        "next_step": (
            f"A person must run: docsentinel review {invoice_id} --approve or "
            "--reject. This server cannot approve or reject."
            if waiting
            else "Nothing more to do."
        ),
    }


def view_pending(rows: list[dict]) -> list[dict]:
    return [
        {
            "invoice_id": _id(row["invoice_id"]),
            "status": WAITING,
            "total": _number(row["total"]),
            "findings": view_findings(row["findings"] or []),
        }
        for row in rows
    ]


def view_result(row: dict) -> dict:
    """A stored result, from the decisions table."""
    final = _choice(row["final_decision"], FINAL_DECISIONS)
    return {
        "invoice_id": _id(row["invoice_id"]),
        "status": WAITING if final is None else "decided",
        "rules_decision": _choice(row["decision"], DECISIONS),
        "final_decision": final,
        "reviewed_by_a_person": bool(row["reviewer"]),
        "reviewed_at": _time(row["reviewed_at"]),
        "total": _number(row["total"]),
        "findings": view_findings(row["findings"] or []),
    }


def view_vendor_changes(rows: list[dict]) -> list[dict]:
    """Approved bank account changes, with accounts masked."""
    return [
        {
            "changed_at": _time(row["changed_at"]),
            "field": "bank_account",
            "old_account": mask_account(row["old_value"]),
            "new_account": mask_account(row["new_value"]),
            "invoice_id": _id(row["invoice_id"]),
        }
        for row in rows
    ]
