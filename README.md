# DocSentinel

![CI](https://github.com/Harshpatil3640/docsentinel/actions/workflows/ci.yml/badge.svg)

An AI agent that checks Indian GST invoices. It extracts the fields, validates tax and business rules, flags fraud signals, asks a human when unsure, and resists prompt-injection attacks. Every claim is measured.

**Status:** work in progress. See the [roadmap](docs/ROADMAP.md).

## What it will do

- Extract invoice fields from PDFs with an LLM
- Check GST rules (GSTIN, tax math, totals, duplicates) in plain Python
- Approve, reject or send to a human, using each vendor's history
- Defend against prompt injection hidden inside documents
- Share read-only tools through an MCP server
- Publish evaluation results for accuracy, cost and security

## Tech stack (all free)

Python 3.12 · uv · LangGraph · Groq and Ollama · pdfplumber · SQLite · pytest · Arize Phoenix · MCP · Streamlit · GitHub Actions

## Results (v0.4.1)

100 synthetic GST invoices, one template. Default prompt: v2.

| Model | Prompt | Invoices | All fields right | Right decision | Avg time |
|---|---|---|---|---|---|
| gpt-oss-120b (Groq) | v1 | 100 | 100% | 100% | 2.5 s |
| gpt-oss-20b (Groq) | v1 | 100 | 100% | 100% | 1.2 s |
| gpt-oss-20b (Groq) | v2 | 10 (sample) | 100% | 100% | 1.3 s |
| llama3.2:3b (local) | v1 | 10 (sample) | 10% | 30% | 69 s |
| llama3.2:3b (local) | v2 | 10 (sample) | 80% | 80% | 35 s |

- Prompt v1: the small local model added the totals block as extra table rows.
- Prompt v2 says summary lines are not line items. On the same 10 invoices,
  llama3.2:3b went from 1/10 to 8/10 fully right.
- Small samples and one clean template, so this is not a real-world claim.

Details: [docs/EVALUATION.md](docs/EVALUATION.md)

## Human review workflow (v0.5)

Invoices the rules send to "review" pause until a person decides. The paused
state is saved in SQLite, so it survives a restart.

| Command | What it does |
|---|---|
| `uv run docsentinel process <pdf>` | Runs the workflow: approve, reject, or wait for review |
| `uv run docsentinel pending` | Lists invoices waiting for review, with the reasons |
| `uv run docsentinel review <id> --approve \| --reject --note "..."` | Gives the human decision (reviewer: your login, or `--reviewer`) |
| `uv run docsentinel history <id>` | Shows the stored result: decision, reviewer, note, time |
| `uv run docsentinel vendor-history <gstin>` | Shows approved changes to one vendor |

Example (real output, shortened):

```text
> uv run docsentinel process data/invoices/INV-0039.pdf
Invoice INV-0039 from Kale LLC
  [REVIEW] bank_account_changed: Bank account differs from the vendor master (possible fraud)
WAITING FOR REVIEW: INV-0039

> uv run docsentinel review INV-0039 --approve --note "Bank change confirmed by phone with vendor"
Reviewed by hp: Bank change confirmed by phone with vendor
Decision: APPROVE
```

### Verified bank change (v0.5.2)

Approving does not change vendor data. To save the new bank account, add
`--update-vendor-bank` and say how you checked it:

```text
> uv run docsentinel review INV-0039 --approve --update-vendor-bank --note "Bank change confirmed" --verification "Called Kale LLC on the phone number in our records, confirmed new account"
Reviewed by hp: Bank change confirmed
Vendor bank_account updated: 377150435753 -> 455342117469
Decision: APPROVE
```

- Why the verification is required: a fake "our bank account changed"
  invoice is a common fraud, so the change must be confirmed through a
  contact you already trust, not through the invoice itself.
- The new account is taken from the invoice, never typed. Every change is
  kept in an append-only log (`vendor-history`). See D13.

## Tracing (optional)

See every step of one run (graph nodes, LLM call, tokens, timings) in
[Phoenix](https://github.com/Arize-ai/phoenix).

1. Install the extra packages: `uv sync --extra tracing`
2. Start Phoenix in a second terminal: `uvx --from arize-phoenix phoenix serve`
3. Add `--trace` to `extract`, `validate`, `process` or `review`:
   `uv run docsentinel process data/invoices/INV-0013.pdf --trace`
4. Open http://localhost:6006 and click the `docsentinel` project.

![Phoenix trace](docs/images/phoenix-trace.png)

- Tracing is off unless you pass `--trace`. If Phoenix is not running, the
  command says so and runs normally without tracing.
- Local only: traces contain invoice text, so DocSentinel only sends them to
  a Phoenix on your own machine (D14).

How it works: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## License

MIT

## MCP server (v0.7)

DocSentinel can run as an MCP server, so an AI app can call it as a tool.

| Tool | What it does |
|---|---|
| `process_invoice` | Check one PDF from the inbox folder (one model call) |
| `list_pending_reviews` | List invoices waiting for a person |
| `get_invoice_result` | Read a stored result |
| `get_vendor_history` | Read approved bank changes (accounts masked) |

Safety choices:

- There is **no tool to approve or reject**. A person does that in the CLI.
- Answers never contain text from an invoice: only ids, amounts and a fixed
  sentence per rule.
- Only plain PDF names inside one inbox folder are accepted, at most 25 per
  server run.

Try it (one real model call, temporary database):

```
uv sync --extra mcp
uv run python scripts/mcp_demo.py INV-0039.pdf
```

Output, shortened:

```
Tools: process_invoice, list_pending_reviews, get_invoice_result, get_vendor_history
process_invoice INV-0039.pdf -> waiting_for_human_review (bank_account_changed)
a path trick: ../secret.pdf   -> REFUSED
approve_invoice               -> REFUSED (unknown tool)
```

To connect an app, start the server from the project folder with
`uv run --extra mcp python -m docsentinel.mcp_server`. It is tested with the
MCP Python client only, not yet with a desktop AI app. Limits are listed in
[SECURITY.md](SECURITY.md).

## Security (v0.6)

An invoice is untrusted input, so DocSentinel treats its text as data:

- Files over 5 MB or 60,000 characters are rejected before any model call.
- Text that talks to an AI ("ignore previous instructions") sends the invoice
  to human review.
- Key values the model returns (invoice number, GSTINs, bank account, total)
  must appear in the document, or the invoice goes to review.
- The model only extracts. Approve, review and reject come from plain rules
  and from people.
- A vendor's bank account cannot be updated from an invoice that looks
  tampered with.
- 11 attack cases run in the tests, with a fake model that obeys the attacker.

This lowers the risk. It does not remove it. The known gaps are listed in
[SECURITY.md](SECURITY.md).



## Demo (v0.8)

A Streamlit app lets you try the checks in a browser.

- Pick one of 100 sample invoices, see the PDF page and its text, and run the
  checks.
- The model's answers are recorded (gpt-oss-120b, prompt v2). Nothing is
  uploaded, there is no API key and no model is called.
- The rules, grounding check, injection scan, the pause for human review and
  vendor memory run live. Each visit has its own private data.
- Run it on your computer: `uv run streamlit run app/streamlit_app.py`
- Rebuild the recorded answers from your own evaluation run:
  `uv run python scripts/build_demo_data.py`

Limits: the data is synthetic, and there is no login (see SECURITY.md).
