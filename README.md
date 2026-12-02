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

How it works: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## License

MIT
