"""The logic behind the public demo. No Streamlit in this file, so it is tested
like the rest of the code.

The public demo never calls a model and holds no API key. The model's answers
are recorded in data/demo_extractions.json (see build_recorded). Everything
after extraction runs for real: rules, grounding, injection scan, the pause
for human review, vendor memory.

Each visitor works in a private temporary folder with its own databases.
Text that comes from an invoice is cleaned before it is returned. The screen
must show it with plain-text widgets only, never as markdown (D17).
"""

import contextlib
import json
import re
import shutil
import tempfile
import time
from datetime import date
from io import BytesIO
from pathlib import Path

from docsentinel.security import sanitize_for_terminal

RECORDED_FILE = Path("data/demo_extractions.json")
PDF_FOLDER = Path("data/invoices")
CACHE_FOLDER = Path("evals/cache/openai_gpt-oss-120b/v2")
MODEL_NAME = "openai/gpt-oss-120b"
PROMPT_VERSION = "v2"

DEMO_TODAY = date(2026, 11, 17)  # the date the sample data was built for
MAX_RUNS = 20  # invoices per visit
MAX_NAME = 30  # characters
MAX_NOTE = 200
MAX_VERIFICATION = 200
FOLDER_PREFIX = "docsentinel-demo-"

_INVOICE_ID = re.compile(r"INV-[0-9]{4}")


def check_invoice_id(invoice_id: object) -> str:
    """Only the sample ids are allowed: INV- and four digits, nothing else."""
    if not isinstance(invoice_id, str) or not _INVOICE_ID.fullmatch(invoice_id):
        raise DemoError("Invoice id must look like INV-0001.")
    return invoice_id


class DemoError(ValueError):
    """A refusal whose message is safe to show on the page."""


# ---------------------------------------------------------- recorded answers


def build_recorded(
    cache_dir: str | Path = CACHE_FOLDER, out: str | Path = RECORDED_FILE
) -> int:
    """Copy the model's recorded answers from an evaluation run into one file.

    Entries with an error are skipped. Returns how many invoices were saved.
    """
    invoices = {}
    for path in sorted(Path(cache_dir).glob("INV-*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("error") or not entry.get("fields"):
            continue
        invoices[path.stem] = entry["fields"]
    data = {
        "model": MODEL_NAME,
        "prompt_version": PROMPT_VERSION,
        "note": "Recorded model output for the synthetic sample invoices.",
        "invoices": invoices,
    }
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.write("\n")
    return len(invoices)


def load_recorded(path: str | Path = RECORDED_FILE) -> dict:
    """Return {"model", "prompt_version", "note", "invoices": {id: fields}}."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ------------------------------------------------------------ what to show


def clean(value):
    """Remove escape codes and hidden characters from any text inside value."""
    if isinstance(value, str):
        return sanitize_for_terminal(value)
    if isinstance(value, dict):
        return {clean(key): clean(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [clean(item) for item in value]
    return value


def _findings(findings: list[dict] | None) -> list[dict]:
    return [
        {
            "rule": clean(f.get("rule")),
            "severity": clean(f.get("severity")),
            "message": clean(f.get("message") or ""),
        }
        for f in findings or []
    ]


def summarize(state: dict) -> dict:
    """Turn a workflow state into plain data for the screen."""
    waiting = "__interrupt__" in state
    return {
        "invoice_id": clean(state["invoice_id"]),
        "waiting": waiting,
        "rules_decision": clean(state.get("decision")),
        "final_decision": None if waiting else clean(state.get("final_decision")),
        "reviewer": clean(state.get("reviewer")),
        "review_note": clean(state.get("review_note")),
        "fields": clean(state.get("invoice") or {}),
        "findings": _findings(state.get("findings")),
        "vendor_changes": [],
    }


def invoice_text(invoice_id: str, folder: str | Path = PDF_FOLDER) -> str:
    """The text of a sample invoice, as the program reads it."""
    from docsentinel.parsing import pdf_to_text

    return clean(pdf_to_text(_pdf(invoice_id, folder)))


def page_image(invoice_id: str, folder: str | Path = PDF_FOLDER) -> bytes:
    """The first page of a sample invoice as a PNG picture."""
    import pdfplumber

    with pdfplumber.open(_pdf(invoice_id, folder)) as pdf:
        image = pdf.pages[0].to_image(resolution=80).original
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf(invoice_id: str, folder: str | Path) -> Path:
    check_invoice_id(invoice_id)
    path = Path(folder) / f"{invoice_id}.pdf"
    if not path.is_file():
        raise DemoError("Sample PDF not found.")
    return path


def _limited(text: object, maximum: int, label: str) -> str:
    text = clean(str(text or "")).strip()
    if not text:
        raise DemoError(f"{label} is required.")
    if len(text) > maximum:
        raise DemoError(f"{label} is too long (at most {maximum} characters).")
    return text


def remove_old_folders(max_age_seconds: int = 3600, base: str | Path | None = None):
    """Delete demo folders of earlier visits that nobody uses any more."""
    base = Path(base or tempfile.gettempdir())
    now = time.time()
    for folder in base.glob(f"{FOLDER_PREFIX}*"):
        if folder.is_dir() and now - folder.stat().st_mtime > max_age_seconds:
            shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------- one visit


class Session:
    """One visitor: a private folder, private databases, a run counter."""

    def __init__(
        self,
        recorded: dict,
        pdf_folder: str | Path = PDF_FOLDER,
        today: date = DEMO_TODAY,
        max_runs: int = MAX_RUNS,
        folder: str | Path | None = None,
    ):
        self.invoices = recorded["invoices"]
        self.pdf_folder = Path(pdf_folder)
        self.today = today
        self.max_runs = max_runs
        self.folder = Path(folder or tempfile.mkdtemp(prefix=FOLDER_PREFIX))
        self.db_path = self.folder / "demo.db"
        self.checkpoints = self.folder / "checkpoints.db"
        self.runs = 0
        self.processed: list[str] = []
        self._fields = None
        self._graph = None
        self._saver = None

    def _get_graph(self):
        from docsentinel import agent

        if self._graph is None:
            self._saver = agent.open_checkpointer(self.checkpoints)
            self._graph = agent.build_graph(
                extractor=lambda text: self._fields,  # the recorded answer
                checkpointer=self._saver,
                db_path=self.db_path,
                today=self.today,
            )
        return self._graph

    def run(self, invoice_id: str) -> dict:
        from docsentinel import agent

        pdf = _pdf(invoice_id, self.pdf_folder)
        fields = self.invoices.get(invoice_id)
        if fields is None:
            raise DemoError("No recorded model answer for this invoice.")
        if self.runs >= self.max_runs:
            raise DemoError(
                f"Limit reached: {self.max_runs} invoices per visit. "
                "Reload the page to start again."
            )
        self._fields = fields
        self.runs += 1
        try:
            state = agent.process_invoice(self._get_graph(), pdf)
        except ValueError as error:
            raise DemoError(clean(str(error))) from None
        self.processed.append(invoice_id)
        return summarize(state)

    def pending(self) -> list[dict]:
        from docsentinel import db

        with contextlib.closing(db.connect(self.db_path)) as conn:
            rows = db.pending_reviews(conn)
        return [
            {
                "invoice_id": clean(row["invoice_id"]),
                "total": row["total"],
                "findings": _findings(row["findings"]),
            }
            for row in rows
        ]

    def review(
        self,
        invoice_id: str,
        action: str,
        reviewer: str,
        note: str,
        update_vendor_bank: bool = False,
        verification: str | None = None,
    ) -> dict:
        from docsentinel import agent, db

        if action not in ("approve", "reject"):
            raise DemoError("Choose approve or reject.")
        check_invoice_id(invoice_id)
        reviewer = _limited(reviewer, MAX_NAME, "Reviewer name")
        note = _limited(note, MAX_NOTE, "Note")
        if update_vendor_bank:
            verification = _limited(verification, MAX_VERIFICATION, "Verification")
        try:
            state = agent.resume_review(
                self._get_graph(),
                invoice_id,
                action,
                reviewer,
                note,
                update_vendor_bank=update_vendor_bank,
                verification=verification if update_vendor_bank else None,
            )
        except ValueError as error:
            raise DemoError(clean(str(error))) from None
        result = summarize(state)
        with contextlib.closing(db.connect(self.db_path)) as conn:
            result["vendor_changes"] = clean(
                [
                    {"old_account": c["old_value"], "new_account": c["new_value"]}
                    for c in db.vendor_changes(conn, invoice_id=invoice_id)
                ]
            )
        return result

    def history(self) -> list[dict]:
        from docsentinel import db

        rows = []
        with contextlib.closing(db.connect(self.db_path)) as conn:
            for invoice_id in self.processed:
                row = db.get_decision(conn, invoice_id)
                if row is not None:
                    rows.append(
                        {
                            "invoice_id": clean(row["invoice_id"]),
                            "rules_decision": clean(row["decision"]),
                            "final_decision": clean(row["final_decision"]),
                            "reviewer": clean(row["reviewer"]),
                            "findings": _findings(row["findings"]),
                        }
                    )
        return rows

    def close(self) -> None:
        if self._saver is not None:
            with contextlib.suppress(Exception):
                self._saver.conn.close()
        shutil.rmtree(self.folder, ignore_errors=True)
