"""SQLite storage: remembers processed invoices and their final decisions."""

import json
import sqlite3
from pathlib import Path

DEFAULT_DB = "docsentinel.db"


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    """Open the database and create the tables on first use."""
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS invoices (
            vendor_gstin   TEXT NOT NULL,
            invoice_number TEXT NOT NULL,
            file           TEXT,
            decision       TEXT,
            processed_at   TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (vendor_gstin, invoice_number)
        )
        """
    )
    # One row per invoice file: the audit trail of the workflow (v0.5).
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decisions (
            invoice_id     TEXT PRIMARY KEY,
            file           TEXT,
            vendor_name    TEXT,
            total          REAL,
            findings       TEXT,
            decision       TEXT,
            final_decision TEXT,
            reviewer       TEXT,
            review_note    TEXT,
            reviewed_at    TEXT,
            recorded_at    TEXT
        )
        """
    )
    # Vendor memory (v0.5.2): approved changes to vendor data. Append-only:
    # the triggers stop any UPDATE or DELETE, so the history can't be rewritten.
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vendor_changes (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_gstin TEXT NOT NULL,
            field        TEXT NOT NULL,
            old_value    TEXT,
            new_value    TEXT NOT NULL,
            invoice_id   TEXT NOT NULL,
            approved_by  TEXT NOT NULL,
            verification TEXT NOT NULL,
            changed_at   TEXT NOT NULL,
            UNIQUE (invoice_id, field)
        );
        CREATE TRIGGER IF NOT EXISTS vendor_changes_no_update
            BEFORE UPDATE ON vendor_changes
            BEGIN SELECT RAISE(ABORT, 'vendor_changes is append-only'); END;
        CREATE TRIGGER IF NOT EXISTS vendor_changes_no_delete
            BEFORE DELETE ON vendor_changes
            BEGIN SELECT RAISE(ABORT, 'vendor_changes is append-only'); END;
        """
    )
    return conn


def seen_invoices(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    """Return every (vendor_gstin, invoice_number) already processed."""
    rows = conn.execute("SELECT vendor_gstin, invoice_number FROM invoices")
    return {(gstin, number) for gstin, number in rows}


def save_invoice(
    conn: sqlite3.Connection,
    vendor_gstin: str,
    invoice_number: str,
    file: str,
    decision: str,
) -> None:
    """Record a processed invoice. A duplicate key is ignored, not saved twice."""
    conn.execute(
        "INSERT OR IGNORE INTO invoices (vendor_gstin, invoice_number, file, decision)"
        " VALUES (?, ?, ?, ?)",
        (vendor_gstin, invoice_number, file, decision),
    )
    conn.commit()


def save_waiting(
    conn: sqlite3.Connection,
    invoice_id: str,
    file: str,
    vendor_name: str,
    total: float,
    findings: list[dict],
) -> None:
    """Mark an invoice as waiting for review. Safe to call twice."""
    conn.execute(
        "INSERT OR IGNORE INTO decisions"
        " (invoice_id, file, vendor_name, total, findings, decision)"
        " VALUES (?, ?, ?, ?, ?, 'review')",
        (invoice_id, file, vendor_name, total, json.dumps(findings)),
    )
    conn.commit()


def save_decision(conn: sqlite3.Connection, row: dict) -> None:
    """Insert or update the final result for one invoice. Safe to call twice."""
    values = {**row, "findings": json.dumps(row["findings"])}
    conn.execute(
        """
        INSERT INTO decisions (invoice_id, file, vendor_name, total, findings,
            decision, final_decision, reviewer, review_note, reviewed_at, recorded_at)
        VALUES (:invoice_id, :file, :vendor_name, :total, :findings, :decision,
            :final_decision, :reviewer, :review_note, :reviewed_at, :recorded_at)
        ON CONFLICT (invoice_id) DO UPDATE SET
            final_decision = excluded.final_decision,
            reviewer = excluded.reviewer,
            review_note = excluded.review_note,
            reviewed_at = excluded.reviewed_at,
            recorded_at = excluded.recorded_at
        """,
        values,
    )
    conn.commit()


def _as_dict(cursor: sqlite3.Cursor, row: tuple) -> dict:
    result = {col[0]: value for col, value in zip(cursor.description, row)}
    result["findings"] = json.loads(result["findings"] or "[]")
    return result


def pending_reviews(conn: sqlite3.Connection) -> list[dict]:
    """Return the invoices waiting for a human decision, oldest first."""
    cursor = conn.execute(
        "SELECT * FROM decisions WHERE decision = 'review'"
        " AND final_decision IS NULL ORDER BY rowid"
    )
    return [_as_dict(cursor, row) for row in cursor.fetchall()]


def get_decision(conn: sqlite3.Connection, invoice_id: str) -> dict | None:
    """Return the stored result for one invoice, or None."""
    cursor = conn.execute("SELECT * FROM decisions WHERE invoice_id = ?", (invoice_id,))
    row = cursor.fetchone()
    return _as_dict(cursor, row) if row else None


def save_vendor_change(conn: sqlite3.Connection, change: dict) -> None:
    """Append one approved vendor change. A second call for the same invoice
    and field is ignored (safe to repeat after a crash)."""
    conn.execute(
        """
        INSERT OR IGNORE INTO vendor_changes (vendor_gstin, field, old_value,
            new_value, invoice_id, approved_by, verification, changed_at)
        VALUES (:vendor_gstin, :field, :old_value, :new_value, :invoice_id,
            :approved_by, :verification, :changed_at)
        """,
        change,
    )
    conn.commit()


def vendor_changes(
    conn: sqlite3.Connection,
    vendor_gstin: str | None = None,
    invoice_id: str | None = None,
) -> list[dict]:
    """Return vendor changes, oldest first, for one vendor and/or invoice."""
    cursor = conn.execute(
        "SELECT * FROM vendor_changes"
        " WHERE (:gstin IS NULL OR vendor_gstin = :gstin)"
        " AND (:invoice IS NULL OR invoice_id = :invoice) ORDER BY id",
        {"gstin": vendor_gstin, "invoice": invoice_id},
    )
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def effective_vendors(
    conn: sqlite3.Connection, vendors: dict[str, dict]
) -> dict[str, dict]:
    """Return the vendor master with the latest approved change per vendor
    and field applied. `vendors` (from vendors.csv) is not modified."""
    result = {gstin: dict(row) for gstin, row in vendors.items()}
    for change in vendor_changes(conn):  # oldest first, so the latest wins
        if change["vendor_gstin"] in result:
            result[change["vendor_gstin"]][change["field"]] = change["new_value"]
    return result
