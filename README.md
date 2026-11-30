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

## Results

Coming in v0.4.


## Results (Evaluation v1)

100 synthetic GST invoices, same prompt for every model.

| Model | All fields right | Right decision | Avg time |
|---|---|---|---|
| gpt-oss-120b (Groq) | 100% | 100% | 2.5 s |
| gpt-oss-20b (Groq) | 100% | 100% | 1.2 s |
| llama3.2:3b (local, 10-invoice sample) | 10% | 30% | 69 s |

- The small local model reads fields well but adds the totals block as extra
  table rows. The rules then flag those invoices for review instead of
  approving them (it fails safe).
- The test uses one clean template, so 100% here is not a real-world claim.

Details: [docs/EVALUATION.md](docs/EVALUATION.md)

## License

MIT
