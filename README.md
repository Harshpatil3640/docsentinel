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

## License

MIT
