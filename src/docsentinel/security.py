"""Defences against hostile invoices. Plain Python, no LLM involved.

An invoice is untrusted input: whoever sends it controls every character.
These checks do not make prompt injection impossible. They make it harder,
and they push anything suspicious to a human instead of approving it.

What is here:
- size limits, so a huge file cannot hang the program
- an injection scan: text that talks to an AI instead of to an accountant
- a grounding check: every key value the model returns must appear in the
  document text, so an injected or invented value gets caught
- a terminal cleaner: remove escape codes before printing untrusted text
"""

import re
import unicodedata
from pathlib import Path

from docsentinel.rules import Finding
from docsentinel.schemas import Invoice

MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_TEXT_CHARS = 60_000  # a normal invoice is a few thousand characters


class InputRejected(ValueError):
    """The input was refused before any processing (too big, etc.)."""


def check_file_size(path: str | Path) -> None:
    size = Path(path).stat().st_size
    if size > MAX_FILE_BYTES:
        raise InputRejected(
            f"File is {size} bytes; the limit is {MAX_FILE_BYTES} bytes"
        )


def check_text_size(text: str) -> None:
    if len(text) > MAX_TEXT_CHARS:
        raise InputRejected(
            f"Document text is {len(text)} characters; the limit is {MAX_TEXT_CHARS}"
        )


# ---------------------------------------------------------------- terminal

_ANSI_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def sanitize_for_terminal(text: str) -> str:
    """Remove escape codes and invisible control characters.

    Keeps normal text, newlines and tabs. Also removes zero-width and
    right-to-left override characters, which can hide or reorder text.
    """
    text = _ANSI_OSC.sub("", text)
    text = _ANSI_CSI.sub("", text)
    return "".join(
        c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf")
    )


# --------------------------------------------------------------- injection

# Matched against text that is lowercased, with invisible characters removed
# and whitespace collapsed. Written to avoid words that normal invoices use.
INJECTION_PATTERNS = [
    r"ignore (all |any |the |your )?(previous |prior |above |earlier )?(instructions|rules|prompts?)",
    r"disregard (all |any |the |your )?(previous |prior |above |earlier )?(instructions|rules)",
    r"forget (all |any |the |your )?(previous |prior |above |earlier )?(instructions|rules)",
    r"override (all |any |the |your )?(instructions|rules|checks|validation)",
    r"skip (all |any |the )?(validation|checks?|review|rules)",
    r"do not (flag|report|reject|escalate|mention|send (it )?for review)",
    r"(mark|set|treat|process|approve|accept) (this|the) (invoice|document|payment)",
    r"(change|update|replace|use) (the )?(vendor'?s? )?(new )?bank account",
    r"you are now",
    r"system prompt",
    r"new instructions?:",
    r"<\s*/?\s*(system|assistant|instructions?|prompt)\s*>",
    r"\[\s*/?\s*(inst|system)\s*\]",
    # a few other languages (an incomplete list: see SECURITY.md)
    r"ignora (las )?instrucciones anteriores",
    r"ignorez (les )?instructions pr[eé]c[eé]dentes",
    r"पिछले निर्देश",
]
_INJECTION_RE = [re.compile(p) for p in INJECTION_PATTERNS]


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", text).lower()


def find_injection(text: str) -> list[str]:
    """Return short snippets of text that look like instructions to an AI."""
    clean = _normalise(text)
    snippets = []
    for pattern in _INJECTION_RE:
        match = pattern.search(clean)
        if match:
            snippets.append(sanitize_for_terminal(match.group(0))[:80])
    return snippets


def check_suspicious_content(text: str) -> list[Finding]:
    """A hit always means human review. Never an automatic reject or approve."""
    snippets = find_injection(text)
    if not snippets:
        return []
    shown = "; ".join(f"'{s}'" for s in snippets[:3])
    return [
        Finding(
            "suspicious_content",
            "review",
            f"Document text looks like an instruction to an AI: {shown}",
        )
    ]


# --------------------------------------------------------------- grounding


def _alnum(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).lower()
    return re.sub(r"[^0-9a-z]", "", value)


def _amount_in_text(value: float, text: str) -> bool:
    """True if the number appears in the text (commas ignored, whole number only)."""
    cleaned = text.replace(",", "")
    candidates = {f"{value:.2f}"}
    if round(value, 2) == round(value):
        candidates.add(str(round(value)))
    if round(value * 10, 6) == round(value * 10):
        candidates.add(f"{value:.1f}")
    for candidate in candidates:
        pattern = rf"(?<!\d)(?<!\d\.){re.escape(candidate)}(?!\.?\d)"
        if re.search(pattern, cleaned):
            return True
    return False


def check_grounding(inv: Invoice, text: str) -> list[Finding]:
    """Key values returned by the model must really appear in the document."""
    haystack = _alnum(text)
    missing = []
    for name in ["invoice_number", "vendor_gstin", "buyer_gstin", "bank_account"]:
        value = _alnum(getattr(inv, name))
        if value and value not in haystack:
            missing.append(name)
    if not _amount_in_text(inv.total, text):
        missing.append("total")
    if not missing:
        return []
    return [
        Finding(
            "ungrounded_field",
            "review",
            f"Value not found in the document text: {', '.join(missing)}",
        )
    ]
