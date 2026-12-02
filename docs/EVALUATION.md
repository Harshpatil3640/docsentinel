# Evaluation v1

How well does each model extract GST invoices, and does the final
approve / review / reject decision come out right?

## Setup

- **Dataset:** 100 synthetic invoices from `scripts/generate_invoices.py`
  (seed 42). 70 clean, 30 with one planted problem (9 kinds).
- **Ground truth:** `data/labels.jsonl` (the values used to draw each PDF).
- **Same prompt and schema for every model** (`src/docsentinel/extraction.py`),
  temperature 0. Each prompt version (`PROMPTS`) is scored on its own row.
- **Reference date:** 2026-11-17, so date rules give the same answer every run.
- **Code:** `evals/run_evals.py`. Every answer is cached in
  `evals/cache/<model>/<prompt>/`, so runs can resume after rate limits.

## Results (prompt v1)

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

## Prompt v2 (v0.4.1)

Prompt v2 = v1 + one general sentence: `line_items` holds only the product
or service rows; summary lines (Taxable Value, CGST, SGST, IGST, Total) are
invoice totals, not line items. Both texts are in `PROMPTS` in
`src/docsentinel/extraction.py`.

### llama3.2:3b, first 10 invoices, before and after

| | v1 | v2 |
|---|---|---|
| All fields right | 10% (1/10) | 80% (8/10) |
| line_items right | 10% | 80% |
| Right decision | 30% | 80% |
| Problems caught | 3/3 | 3/3 |
| False alarms | 6/7 | 2/7 |
| Avg time | 69.4 s | 35.4 s |

- Every header and total field stayed at 100%.
- The time drop is not a controlled result. The model writes fewer rows, but
  laptop load also differs between runs. Do not read it as "v2 is 2x faster".

### Sanity check: gpt-oss-20b with v2

- First 10 invoices: 100% all fields right, 100% right decision, 3/3 caught,
  0/7 false alarms. `diff` shows 0 mistakes. v2 did not hurt it here.
- Only 10 invoices, to save Groq free-tier tokens. A full 100-invoice run is
  not planned because 20b is not the default model (D10).

### gpt-oss-120b with v2, all 100 invoices

| | v1 | v2 |
|---|---|---|
| Invoices with a mistake | 0 | 0 |
| All fields right | 100% | 100% |
| Right decision | 100% | 100% |
| Problems caught | 30/30 | 30/30 |
| False alarms | 0/70 | 0/70 |
| Avg time | 2.5 s | 2.4 s |
| Avg tokens | 1466 | 1479 |

- No regressions: v2 did not hurt the default model. The default setup
  (gpt-oss-120b + prompt v2) is now measured on the full set.

### What still goes wrong

- INV-0004 and INV-0010: llama3.2:3b still added the same 5 summary rows
  (6 rows instead of 1).
- Both have a single line item. The other two single-item invoices in the
  sample (INV-0002, INV-0008) came out right.
- The rules still failed safe: both clean invoices were rejected (line-item
  maths broke), not wrongly approved.

### Decision

- Default prompt is now **v2** (`PROMPT_VERSION`). See D10 in DECISIONS.md.

### Limits

- One template and a 10-invoice sample. This shows only that the prompt fixes
  this specific layout problem for this model, not that v2 is better in
  general.
- 10 invoices is a small sample: 8/10 vs 1/10 is a clear change, but the exact
  percentages are rough.
- gpt-oss-20b with v2 was checked on 10 invoices only; a full run is not
  planned because 20b is not the default model.

## Next steps

- A harder test set: more layouts, scanned PDFs, missing fields, and
  prompt-injection text inside invoices (Phase 6).

## Reproduce

    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-120b --prompt v1 --delay 12
    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-120b --prompt v2 --delay 12
    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-20b --prompt v1 --delay 12
    uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-20b --prompt v2 --limit 10 --delay 12
    uv run python evals/run_evals.py run --provider ollama --model llama3.2:3b --prompt v1 --limit 10
    uv run python evals/run_evals.py run --provider ollama --model llama3.2:3b --prompt v2 --limit 10
    uv run python evals/run_evals.py report
    uv run python evals/run_evals.py diff --model llama3.2:3b --prompt v2