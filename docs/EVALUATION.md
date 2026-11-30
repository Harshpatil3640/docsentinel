# Evaluation v1

How well does each model extract GST invoices, and does the final
approve / review / reject decision come out right?

## Setup

- **Dataset:** 100 synthetic invoices from `scripts/generate_invoices.py`
  (seed 42). 70 clean, 30 with one planted problem (9 kinds).
- **Ground truth:** `data/labels.jsonl` (the values used to draw each PDF).
- **Same prompt and schema for every model** (`src/docsentinel/extraction.py`),
  temperature 0.
- **Reference date:** 2026-11-17, so date rules give the same answer every run.
- **Code:** `evals/run_evals.py`. Every answer is cached in `evals/cache/`,
  so runs can resume after rate limits.

## Results

| Model | Where | Invoices | All fields right | Right decision | Problems caught | False alarms | Avg time |
|---|---|---|---|---|---|---|---|
| gpt-oss-120b | Groq (free tier) | 100 | 100% | 100% | 30/30 | 0/70 | 2.5 s |
| gpt-oss-20b | Groq (free tier) | 100 | 100% | 100% | 30/30 | 0/70 | 1.2 s |
| llama3.2:3b | Ollama, laptop GPU | 10 (sample) | 10% | 30% | 3/3 | 6/7 | 69 s |

Full per-field table: [`evals/results.md`](../evals/results.md).

## Findings

1. **Both gpt-oss models made zero mistakes.** 20b was twice as fast as 120b.
2. **This test is too easy to separate them.** All invoices come from one
   clean, machine-printed template. A perfect score here says nothing about
   scanned, rotated or differently laid-out invoices.
3. **llama3.2:3b reads fields well but not tables.** Every header and total
   field was right. In 9 of 10 invoices it added exactly 5 extra line items:
   the summary lines under the table (Taxable Value, CGST, SGST, IGST, Total).
   It did not see where the table ends.
4. **The rules fail safe.** The extra rows broke the line-item maths, so those
   invoices went to review or reject instead of being approved. A weak model
   caused false alarms, not missed problems.
5. **Local is slow on this laptop:** about 40–220 s per invoice, because the
   model does not fully fit in GPU memory (about 18% runs on the CPU).

## Decisions

- Keep **gpt-oss-120b** as the default for now. 20b is the candidate to switch
  to, but this test cannot tell them apart. (D8 in DECISIONS.md)
- llama3.2:3b was run on 10 invoices only, so its numbers show the type of
  failure, not a precise accuracy.

## Limits of this evaluation

- One template, synthetic data, no scans or noise.
- The test set was made by the same code that defines the rules.
- One run per model (temperature 0, so variation should be small).
- Token counts are not comparable between Groq and Ollama (different
  tokenizers; gpt-oss also uses reasoning tokens).

## Next steps

- Prompt fix for summary lines, measured before and after on llama3.2:3b.
- A harder test set: more layouts, scanned PDFs, missing fields, and
  prompt-injection text inside invoices (Phase 6).

## Reproduce

    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-120b --delay 12
    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-20b --delay 12
    uv run python evals/run_evals.py run --provider ollama --model llama3.2:3b --limit 10
    uv run python evals/run_evals.py report
    uv run python evals/run_evals.py diff --model llama3.2:3b