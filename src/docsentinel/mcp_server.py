"""MCP server: lets an AI assistant submit invoices and read results.

Run it (stdio): uv run python -m docsentinel.mcp_server
Needs the optional extra: uv sync --extra mcp

What it does NOT do, on purpose (D16, SECURITY.md):
- no approve, reject or vendor-update tool: a person does that in the CLI
- no invoice text in any answer (see agent_view.py)
- only PDFs inside one inbox folder can be submitted
- at most MAX_RUNS submissions per server run (each one calls the model)
"""

import contextlib
import functools
import os
import re
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from docsentinel.agent_view import (
    UserError,
    check_gstin,
    check_invoice_id,
    pdf_in_inbox,
    view_pending,
    view_result,
    view_state,
    view_vendor_changes,
)

MAX_RUNS = 25

# The only ValueErrors from the workflow that are safe to show: they contain
# nothing but an invoice id. Any other error is a crash and stays hidden.
_SAFE_WORKFLOW_ERROR = re.compile(
    r"[A-Za-z0-9._-]+ (is waiting for review\."
    r"|was already processed\. See: docsentinel history [A-Za-z0-9._-]+)"
)

INSTRUCTIONS = (
    "DocSentinel checks Indian GST invoices. You can submit a PDF that is in "
    "the inbox folder, list invoices waiting for human review, and read stored "
    "results. You cannot approve, reject or change vendor data: a person does "
    "that on the command line. Answers contain only ids, amounts and fixed "
    "rule descriptions, never text from an invoice."
)


class Backend:
    """The real work: the same workflow and database as the command line."""

    def __init__(
        self,
        inbox: str | Path,
        db_path: str | Path,
        checkpoints: str | Path,
        extractor: Callable[[str], dict] | None = None,
        today: date | None = None,
        max_runs: int = MAX_RUNS,
    ):
        self.inbox = Path(inbox)
        self.db_path = db_path
        self.checkpoints = checkpoints
        self.extractor = extractor
        self.today = today
        self.max_runs = max_runs
        self._runs = 0
        self._graph_cache = None
        self._lock = threading.Lock()  # one submission at a time

    @classmethod
    def from_env(cls) -> "Backend":
        return cls(
            inbox=os.environ.get("DOCSENTINEL_INBOX", "data/invoices"),
            db_path=os.environ.get("DOCSENTINEL_DB", "docsentinel.db"),
            checkpoints=os.environ.get(
                "DOCSENTINEL_CHECKPOINTS", "data/checkpoints.db"
            ),
        )

    def _graph(self):
        from docsentinel import agent

        if self._graph_cache is None:
            self._graph_cache = agent.build_graph(
                extractor=self.extractor,
                checkpointer=agent.open_checkpointer(self.checkpoints),
                db_path=self.db_path,
                today=self.today,
            )
        return self._graph_cache

    def process(self, filename: str) -> dict:
        with self._lock:
            path = pdf_in_inbox(self.inbox, filename)  # checked before anything runs
            from docsentinel import agent

            if self._runs >= self.max_runs:
                raise UserError(
                    f"Limit reached: {self.max_runs} submissions per server run. "
                    "Restart the server to continue."
                )
            self._runs += 1
            try:
                state = agent.process_invoice(self._graph(), path)
            except ValueError as error:
                if _SAFE_WORKFLOW_ERROR.fullmatch(str(error)):
                    raise UserError(str(error)) from None
                raise
            return view_state(state)

    def pending(self) -> list[dict]:
        from docsentinel import db

        with contextlib.closing(db.connect(self.db_path)) as conn:
            return view_pending(db.pending_reviews(conn))

    def result(self, invoice_id: str) -> dict:
        from docsentinel import db

        check_invoice_id(invoice_id)
        with contextlib.closing(db.connect(self.db_path)) as conn:
            row = db.get_decision(conn, invoice_id)
        if row is None:
            raise UserError(f"No stored result for {invoice_id}.")
        return view_result(row)

    def vendor_history(self, gstin: str) -> list[dict]:
        from docsentinel import db

        check_gstin(gstin)
        with contextlib.closing(db.connect(self.db_path)) as conn:
            return view_vendor_changes(db.vendor_changes(conn, vendor_gstin=gstin))


def _show_user_errors(function):
    """Turn expected refusals into a visible tool error; hide real crashes."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except UserError as error:
            raise ToolError(str(error)) from None

    return wrapper


def build_server(backend) -> MCPServer:
    mcp = MCPServer("DocSentinel", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    submit = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,  # it calls an external model
    )

    @mcp.tool(annotations=submit)
    @_show_user_errors
    def process_invoice(filename: str) -> dict[str, Any]:
        """Check one invoice PDF from the inbox folder (a plain file name such
        as INV-0001.pdf). Runs the full workflow and may call an LLM. If the
        invoice needs a person, it waits for human review; this server cannot
        approve or reject it. The answer has no text from the invoice."""
        return backend.process(filename)

    @mcp.tool(annotations=read_only)
    @_show_user_errors
    def list_pending_reviews() -> list[dict[str, Any]]:
        """List invoices waiting for a person to review them."""
        return backend.pending()

    @mcp.tool(annotations=read_only)
    @_show_user_errors
    def get_invoice_result(invoice_id: str) -> dict[str, Any]:
        """Read the stored result for one invoice id, such as INV-0001."""
        return backend.result(invoice_id)

    @mcp.tool(annotations=read_only)
    @_show_user_errors
    def get_vendor_history(gstin: str) -> list[dict[str, Any]]:
        """List approved bank account changes for one vendor GSTIN. Accounts
        are masked: only the last 4 digits are shown."""
        return backend.vendor_history(gstin)

    return mcp


def main() -> None:
    build_server(Backend.from_env()).run()  # stdio


if __name__ == "__main__":
    main()
