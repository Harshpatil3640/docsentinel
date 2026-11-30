"""Score extracted invoices against the correct answers (labels.jsonl)."""

from datetime import date

from docsentinel.rules import decide, run_all_rules
from docsentinel.schemas import Invoice

MONEY_TOLERANCE = 0.01  # rupees: a number counts as correct within 1 paisa

TEXT_FIELDS = [
    "invoice_number",
    "invoice_date",
    "due_date",
    "vendor_name",
    "vendor_gstin",
    "vendor_state",
    "buyer_name",
    "buyer_gstin",
    "place_of_supply",
    "bank_account",
]
NUMBER_FIELDS = ["taxable_value", "cgst", "sgst", "igst", "total"]
ALL_FIELDS = TEXT_FIELDS + NUMBER_FIELDS + ["line_items"]


def _same_text(a, b) -> bool:
    return " ".join(str(a).split()) == " ".join(str(b).split())


def _same_number(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= MONEY_TOLERANCE
    except (TypeError, ValueError):
        return False


def compare_line(got: dict, want: dict) -> bool:
    """True if one extracted line item matches the label."""
    if not _same_text(got["description"], want["description"]):
        return False
    return all(
        _same_number(got[key], want[key])
        for key in ("quantity", "unit_price", "gst_rate", "amount")
    )


def _same_line_items(got: list[dict], want: list[dict]) -> bool:
    if len(got) != len(want):
        return False
    return all(compare_line(g, w) for g, w in zip(got, want, strict=True))


def compare_fields(got: dict, want: dict) -> dict[str, bool]:
    """Return {field: True if the extracted value is correct} for every field."""
    result = {}
    for name in TEXT_FIELDS:
        result[name] = _same_text(got.get(name, ""), want[name])
    for name in NUMBER_FIELDS:
        result[name] = _same_number(got.get(name), want[name])
    result["line_items"] = _same_line_items(
        got.get("line_items", []), want["line_items"]
    )
    return result


def decisions_for(
    labels: list[dict],
    extracted: dict[str, dict | None],
    vendors: dict[str, dict],
    today: date,
) -> dict[str, dict]:
    """Run the rules on each extracted invoice, in file order, like production.

    Returns {file: {"found": set of rules, "decision": str}}. A file whose
    extraction failed gets decision "error".
    """
    seen: set[tuple[str, str]] = set()
    out = {}
    for label in labels:
        fields = extracted.get(label["file"])
        if fields is None:
            out[label["file"]] = {"found": set(), "decision": "error"}
            continue
        inv = Invoice(**fields)
        findings = run_all_rules(inv, vendors, seen, today)
        out[label["file"]] = {
            "found": {f.rule for f in findings},
            "decision": decide(findings),
        }
        seen.add((inv.vendor_gstin, inv.invoice_number))
    return out
