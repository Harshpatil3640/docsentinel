# Architecture

## Extraction and validation (v0.3)

```mermaid
flowchart LR
    A[Invoice PDF] --> B[parsing.py<br/>PDF to text]
    B --> C[extraction.py<br/>prompt + schema]
    C <--> D[llm.py<br/>Groq or Ollama]
    C --> E[Invoice fields]
    E --> F[rules.py<br/>10 Python checks]
    G[(vendors.csv)] --> F
    H[(docsentinel.db<br/>past invoices)] --> F
    F --> I{decide}
    I --> J[approve]
    I --> K[review]
    I --> L[reject]
```

| File | Job |
| --- | --- |
| `src/docsentinel/parsing.py` | Reads the PDF and returns plain text |
| `src/docsentinel/schemas.py` | Defines the `Invoice` and `LineItem` fields (Pydantic) |
| `src/docsentinel/llm.py` | Returns a Groq or Ollama chat model based on `LLM_PROVIDER` |
| `src/docsentinel/extraction.py` | Sends the text to the model and forces the answer into `Invoice` |
| `src/docsentinel/rules.py` | Plain-Python checks: GSTIN, tax type, tax math, totals, dates, duplicates, vendor, bank account |
| `src/docsentinel/db.py` | SQLite file that remembers processed invoices (duplicates) and final decisions (audit trail) |
| `src/docsentinel/gstin.py` | GSTIN checksum helpers |
| `src/docsentinel/agent.py` | LangGraph workflow with the human review pause |
| `src/docsentinel/__init__.py` | Command line: `extract`, `validate`, `process`, `pending`, `review`, `history` |

The LLM only reads. Every approve, review or reject decision comes from Python rules.

## Workflow with human review (v0.5, vendor memory v0.5.2)

```mermaid
flowchart LR
    S([start]) --> P[parse<br/>PDF to text]
    P --> X[extract<br/>LLM]
    X --> V[validate<br/>rules + decide]
    M[("vendors.csv<br/>+ latest vendor_changes")] -.-> V
    V -->|approve or reject| R[record<br/>save result]
    V -->|review| Q[queue_review<br/>mark as waiting]
    Q --> H[/"human_review<br/>PAUSE: interrupt()"/]
    H -.->|"human: approve or reject"| R
    R -->|"approved with --update-vendor-bank"| U[vendor update<br/>account from the invoice]
    U --> L[(vendor_changes<br/>append-only)]
    R --> E([end])
    C[(data/checkpoints.db<br/>paused state)] -.- H
    D[(docsentinel.db<br/>decisions)] -.- R
```

- `agent.py` builds the graph. thread_id = invoice file name (`INV-0039`).
- **Pause:** `human_review` calls `interrupt()`. The graph stops, and its state
  is saved in `data/checkpoints.db` (a separate SQLite file).
- **Resume:** `docsentinel review` sends approve or reject with a note. It works
  after a restart, because the state is read back from the checkpoint file.
- On resume, LangGraph runs `human_review` again from its first line. So that
  node writes nothing; `queue_review` writes the "waiting" row before the pause.
- `record` saves the final decision, reviewer, note and time (IST) in the
  `decisions` table.
- Processing the same invoice again is refused, so history is never
  overwritten (D11).
- **Vendor memory (v0.5.2):** inside `record`, an approval with
  `--update-vendor-bank` appends the invoice's bank account to
  `vendor_changes`. Only after a `bank_account_changed` finding and a
  verification note, checked before resuming (D13).
- `validate` uses the effective master: `vendors.csv` plus the latest change
  per vendor and field. `vendors.csv` itself is never edited.
- The evaluation uses `vendors.csv` only, so its results stay reproducible.

## Tracing (v0.5.3, optional)

- `--trace` calls `tracing.setup_tracing()` before the command runs. It
  registers an OpenTelemetry tracer for the project `docsentinel` and turns on
  `LangChainInstrumentor`, which records every graph node, chain and LLM call.
- Phoenix packages are an optional extra and are imported only inside
  `setup_tracing()`, so runs without `--trace` (and CI) never load them.
- Spans go to a local Phoenix (`PHOENIX_COLLECTOR_ENDPOINT`, default
  `http://localhost:6006/v1/traces`) from a background thread. Missing
  packages, a non-local endpoint or a stopped Phoenix only print a message;
  processing continues without tracing (D14).

## Planned

Prompt-injection defenses (Phase 6), MCP server (Phase 7), web review UI (Phase 8). See [ROADMAP.md](ROADMAP.md).
