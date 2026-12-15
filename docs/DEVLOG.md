# Dev log

## 2026-11-17 · Phase 0

- Did: installed uv, Python 3.12 and Ollama; created the project; pushed it to GitHub with an MIT license and topics
- Error I hit: 'uv' not recognized in VS Code; the Ollama winget install failed; the model saved to C: instead of D:
- How I fixed it: restarted VS Code; installed Ollama by hand; moved the models to D: and set OLLAMA_MODELS
- What I learned:
  - Git: a commit is a saved snapshot on my machine; nothing reaches GitHub until I push. Small commits with clear messages make the history easy to read and undo.
  - uv: one tool replaces pip, venv and pyenv. `uv.lock` pins exact versions so anyone can rebuild the same environment with `uv sync`.
  - Ollama: runs LLMs locally with no API cost. Models are big, so `OLLAMA_MODELS` controls where they're stored (I put them on D: to save space on C:).
- Next: Phase 1, the synthetic GST invoice dataset

## 2026-11-17 · Phase 1

- Did: built a GSTIN checksum helper; wrote a generator for 100 synthetic GST invoices with 9 planted problem types; added a dataset card and changelog
- Error I hit: my counts didn't match the expected output
- How I fixed it: found and fixed a mistake in the PROBLEMS list; same seed gives the same data
- What I learned: CGST+SGST for same-state sales and IGST for other states; how a GSTIN checksum catches typos; why a fixed seed makes data reproducible
- Next: Phase 2, extracting invoice fields with an LLM

## 2026-11-20 · Phase 2

- Did: Groq API key in .env (ignored by Git); PDF to text with pdfplumber; LLM extraction into a Pydantic model; Groq and Ollama both work
- Error I hit: a stray file named BaseChatModel got committed
- How I fixed it: pasting code into CMD made `>` create a file; removed it with git rm
- What I learned: structured output forces a fixed JSON shape; the LLM must copy values, not fix them; secrets go in .env, never in code
- Next: Phase 3, validation rules, tests and CI

## 2026-11-20 · Phase 3

- Did: 10 validation rules, SQLite duplicate check, 27 tests, validate command, CI on GitHub Actions
- Error I hit: the dataset test failed on INV-0034 (two problems instead of one); test_rules.py was missing
- How I fixed it: the generator copied a broken invoice as a duplicate, so duplicates now copy only clean ones; created the missing test file
- What I learned: tests catch bugs in data, not only code; rules give exact, repeatable decisions; CI runs every test on every push
- Next: Phase 4, measure extraction accuracy on all 100 invoices


## 2026-11-30 - Phase 4: Evaluation v1

- Built the evaluation harness (run / report / diff) with caching.
- gpt-oss-120b and 20b: 100% on all 100 invoices. 20b is 2x faster.
- llama3.2:3b (10-invoice sample): adds the 5 summary lines as table rows.
  The rules caught it, so no wrong approvals.
- Mistake made and fixed: llama-3.1-8b-instant was removed from Groq; the
  first harness version counted "model not found" as 100 model errors.
- Lesson: a perfect score usually means the test is too easy.

## 2026-11-30 - Phase 4.1: Prompt v2

- Added prompt versions and a `--prompt` option; moved old cache to `v1/`.
- Prompt v2 adds one sentence: summary lines are not line items.
- llama3.2:3b (10 invoices): 10% to 80% fully right, 30% to 80% right
  decisions. gpt-oss-20b (10 invoices): still 0 mistakes.
- Still wrong: INV-0004 and INV-0010 (single-item invoices) got 5 extra rows.
- Lesson: keep the old prompt and its results, then measure the new one on
  the same invoices. One sentence fixed most of it, but not all.

## 2026-12-02 - Prompt v2 on gpt-oss-120b

- Ran gpt-oss-120b with prompt v2 on all 100 invoices: 0 mistakes, 100% all
  fields right, 100% right decisions, 30/30 caught, 0/70 false alarms,
  2.4 s and 1479 tokens per invoice.
- No regressions from v1, so the default setup (D8 model + D10 prompt) is
  now fully measured.
- The run was interrupted and resumed from the cache; finished invoices were
  skipped, so no API call was made twice.

## 2026-12-02 - Phase 5a: LangGraph workflow with human review

- Built the workflow as a LangGraph graph (langgraph 1.2.25). Invoices sent to
  review pause with `interrupt()`; state is saved in `data/checkpoints.db`.
- New commands: process, pending, review, history. 11 new tests, 46 total.
- Demo with gpt-oss-120b: INV-0013 approve, INV-0037 reject, INV-0039 waited
  for review, then approved with a note.
- Gotcha: on resume, LangGraph runs the paused node again from its first line.
  A database write before `interrupt()` would happen twice. Fix: the paused
  node writes nothing; a separate `queue_review` node writes the "waiting" row
  before the pause, and every write is safe to repeat. A test checks there
  are no duplicate rows.
- Second gotcha, found by testing: if the node fails on a bad resume value
  (for example action "maybe"), LangGraph keeps that value and replays it on
  every later resume, so the invoice gets stuck. Fix: check the action before
  resuming the graph.
- Lesson: read how the library behaves on resume and on errors, not only the
  happy path.

## 2026-12-02 - v0.5.1: Crash recovery fix

- Bug: after a crash, the workflow deleted the run and started over. If the
  invoice was already saved, the rules ran again and flagged it as a
  duplicate of itself. A crash after a human review left the invoice stuck.
- How I found it: wrote the crash tests first (a database write fails once,
  then the run is retried). 2 of them failed on the old code.
- Fix: a crashed run resumes from the step that failed, so the rules do not
  run again. State is saved to disk after every step (`durability="sync"`).
- `review` never overrides a decision that is already given; it says how to
  finish the run instead.
- Lesson: test what happens after a crash, not only that the error is raised.

## 2026-12-02 - Phase 5b: Vendor memory (v0.5.2)

- Added `review --update-vendor-bank --verification "..."`: a verified bank
  change can update the vendor, stored in an append-only `vendor_changes`
  table. `vendors.csv` is never edited.
- The workflow uses vendors.csv + the latest changes; the evaluation uses the
  CSV only, so its results do not change.
- Demo (gpt-oss-120b): without verification the update was refused and
  INV-0039 stayed pending; with it, Kale LLC's account changed
  377150435753 -> 455342117469, shown by `vendor-history` and `history`.
- Found while testing: when I removed the check before resuming, the tests
  still passed, because the node raised the same error. But the invoice was
  then stuck (LangGraph replays a bad resume value, D12). Fix: the tests now
  also resume with a valid answer afterwards, which only works if the
  refusal happened before resuming.
- Lesson: break the code on purpose to see if a test can tell.

## 2026-12-02 - Phase 5c: Phoenix tracing (v0.5.3)

- Added `--trace`: a run shows up in a local Phoenix as one trace (16 spans
  for INV-0013: LangGraph, parse, extract, ChatGroq, validate, record).
- The first draft came from another AI tool (Cline) that could not read the
  terminal, so none of it had been run. Its test run was still hanging.
- What I had to fix:
  - It used one-span-at-a-time export. With Phoenix stopped, each span
    waited about 9 seconds for retries (measured), so a run took minutes
    and the test run hung. Fix: background export (`batch=True`) and a
    1-second connection check before turning tracing on.
  - It turned on the LangChain instrumentation twice (`auto_instrument=True`
    and `LangChainInstrumentor().instrument()`). Now once, with the
    tracer provider passed in.
  - A test set up real tracing inside the shared pytest process, so it
    leaked into every later test. Now the "no import" check runs in a fresh
    Python process, and no test turns tracing on.
  - No test for `--trace` in `--help`; no check that the endpoint is local.
    Both added.
  - Phoenix's config banner went to stdout and mixed with the CLI output.
    Now one short line goes to stderr.
- Live check: with Phoenix running, `process INV-0013 --trace` printed
  APPROVE and the trace appeared in Phoenix. With Phoenix stopped, it
  printed "Tracing off: Phoenix is not running" and still APPROVE.
- Lesson: a draft that was never run is a guess. Measure the failure case
  (Phoenix stopped), not only the happy path.


## 2026-12-11 - Phase 6: Security (v0.6)

- Built checks against hostile invoices: size limits, an injection scan, a
  grounding check, and terminal cleaning. Plus 11 attack tests with a fake
  model that obeys the attacker, and `SECURITY.md`.
- What I found while building:
  - The prompt wrapped the text in `<invoice>` tags, but text containing
    `</invoice>` could close the block early. Fake tags are now removed.
  - The old `validate` command did not use the workflow, so it skipped every
    new check. It now runs them.
  - The grounding check flagged the vendor-memory test. The fake model
    returned values that were not in the PDF text. A first fix loosened the
    assertion, which was wrong. The test now uses text that shows the values,
    and the strict assertion is back.
  - Two attacks (fake JSON, an invented bank account) match no scan phrase.
    The vendor master and the grounding check catch them. The scan alone is
    not enough.
- Numbers: 123 tests. No false alarms on the 100 sample invoices.
- Not done: real models were not run against the attacks, prompt v3 is not
  measured, and there is no maker-checker. All are listed in `SECURITY.md`.
- Lesson: trust a check only after running it on clean data (false alarms)
  and on hostile data (misses). A loosened test hides a real problem.


## 2026-12-11 - Phase 7: MCP server (v0.7)

- Built an MCP server with four tools, a filter for what the assistant may see,
  and a demo script. 167 tests.
- What I found while building:
  - The MCP Python SDK is at v2 now and the old `FastMCP` import is gone. I
    read the installed package and tested in memory before writing the server.
  - My first idea returned the real finding messages and the vendor name. That
    text comes from the invoice, so it would go straight into the assistant's
    context. Now answers hold only strict ids, numbers and one fixed sentence
    per rule. A test uses a vendor name that is itself an attack.
  - The SDK hides every error behind "Error executing tool", which is safe
    but useless. A small `UserError` class lets my own fixed messages through.
    Library errors, which can quote invoice values, stay hidden.
  - CI skipped the tests for optional extras without saying so. It now
    installs all extras.
- Demo: a separate server process, one real model call. INV-0039 came back as
  waiting for human review. A path trick and an `approve_invoice` call were
  both refused.
- Not done: not tried in a desktop AI app, no HTTP transport, no login.
- Lesson: anything an AI reads is an input channel. Filter answers the same way
  as inputs.



## 2026-12-15 - Phase 8: Streamlit demo (v0.8)

- Built a public demo with recorded model answers. 185 tests.
- What I found while building:
  - A public upload box would be a way for strangers to reach a model, so the
    demo has none. The recorded answers still come from a real model run.
  - My first id check allowed `inv-0003`, and on Windows that opened the real
    file. The demo now accepts only `INV-` and four digits.
  - Error messages go through the screen as markdown, so they are escaped too.
- Tried locally: a clean invoice is approved, INV-0039 pauses for review, and
  the review appears in History.
- Not done: not deployed yet, no attack lab, no login.
- Lesson: keep the logic out of the UI file. The logic could be tested and
  the UI could not.