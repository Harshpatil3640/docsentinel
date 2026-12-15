# Decisions

Short records of why we chose one option over another.

## D1: uv instead of pip and venv
One tool installs Python, manages the virtual environment and locks exact versions in `uv.lock`, so anyone can rebuild the same setup with `uv sync`.

## D2: Synthetic invoices instead of real ones
Real invoices with correct answers are hard to get and often private. Synthetic ones give exact labels and let us plant problems on purpose. Trade-off: real invoices are messier, so our scores will be optimistic.

## D3: Groq as the main model, Ollama as the local option
Groq is free, fast and runs large models. Ollama runs a small model on the laptop with no internet and no data leaving the machine. One setting, `LLM_PROVIDER`, switches between them.

## D4: Structured output with a Pydantic schema
The model must return exactly the `Invoice` fields with the right types. Bad output fails loudly as a validation error instead of silently producing wrong data.

## D5: The LLM copies values; it never calculates or fixes them
If an invoice has a wrong total, the model must copy the wrong total so the Python rules (Phase 3) can catch it. An LLM that fixes errors would hide fraud.

## D6: Approval decisions come from Python rules, not the LLM
Money checks (tax math, totals, GSTIN checksums) are exact and must give the same answer every time. Rules are testable with pytest and can't be talked out of a decision by text hidden in a PDF.

## D7: Two severities: reject and review
Hard errors (wrong tax, invalid GSTIN, duplicates) are rejected. Fraud signals and unclear cases (unknown vendor, changed bank account) go to a human, because they may be legitimate.

## D8 - Keep gpt-oss-120b as the default model (2026-11-30)

- **Context:** In Evaluation v1, gpt-oss-20b matched 120b (100%) and was twice
  as fast.
- **Decision:** Keep 120b for now.
- **Why:** The test set is one clean template and every strong model passes it,
  so it cannot show a difference. Switching on that evidence would be a guess.
- **Revisit:** after a harder test set exists.

## D9 - Stop evaluation runs on setup errors (2026-11-30)

- **Context:** A run with a model name that no longer exists recorded 100
  "errors", which looked like a model scoring 0%.
- **Decision:** Only real model mistakes (answer does not fit the schema) are
  recorded. Anything else stops the run with a clear message.
- **Why:** A wrong model name is not a model result. Publishing it would be a
  false claim.

## D10 - Default prompt version is v2 (2026-11-30)

- **Context:** With prompt v1, llama3.2:3b added the 5 summary lines as line
  items in 9 of 10 invoices.
- **Decision:** Make prompt v2 the default (`PROMPT_VERSION = "v2"`). Keep v1
  in `PROMPTS` so old results stay comparable.
- **Why:** On the same 10 invoices, llama3.2:3b went from 1/10 to 8/10 fully
  right and from 3/10 to 8/10 right decisions. gpt-oss-20b with v2 had 0
  mistakes on 10 invoices.
- **Revisit:** after the 100-invoice v2 runs for gpt-oss, or when a new
  invoice layout is added to the test set.

## D11 - Human review in the CLI, state in a separate SQLite file (2026-12-02)

- **Context:** Invoices with a "review" finding (for example a changed bank
  account) need a person to decide. The decision can come hours later, after
  the program has stopped.
- **Decision:**
  - The review is done in the command line (`pending`, `review`) for now. A
    web UI comes in Phase 8.
  - LangGraph saves paused state in its own file, `data/checkpoints.db`,
    separate from `docsentinel.db`.
  - thread_id = the invoice file name (for example `INV-0039`).
  - Processing an invoice that already has a thread is refused.
- **Why:**
  - The CLI is enough to prove the pause and resume work, without UI code.
  - A separate file keeps LangGraph's internal tables away from our own data;
    it can be deleted without losing decisions.
  - The file name is unique in the dataset and easy to type in `review`.
  - Refusing keeps the audit trail honest: a decision is never silently
    replaced by a second run.
- **Revisit:** in Phase 8 (web UI), or when invoices arrive from a source
  where file names are not unique.

## D12 - Crashed runs resume; `review` never overrides a decision (2026-12-02)

- **Context:** In v0.5 a crashed run was deleted and started over. The rules
  then ran again and flagged the invoice as a duplicate of itself, because
  the first run had already saved it.
- **Decision:**
  - A crashed run resumes from the step that failed (LangGraph checkpoint).
  - State is saved after every step (`durability="sync"`).
  - If a reviewer's decision is already saved, `review` refuses a new one and
    says to run `docsentinel process <pdf>` to finish.
- **Why:**
  - Steps that finished are not repeated, so their results (and their
    database writes) stay correct.
  - The step that failed runs again, and every write is safe to repeat.
  - The audit trail keeps the first human decision; a second answer cannot
    silently replace it.
- **Revisit:** if a step ever needs to undo a write (then it needs a real
  transaction across steps), or when the web UI adds a way to change a
  decision on purpose.

## D13 - Vendor memory: verified, explicit and append-only (2026-12-02)

- **Context:** After a reviewer approves a `bank_account_changed` invoice,
  the next invoice with the same account is flagged again. But "our bank
  account has changed" is a common fraud, so updating vendor data must be
  hard to do by mistake or on the invoice's word alone.
- **Decision:**
  - Approving never changes vendor data by default. Only
    `--update-vendor-bank` does, together with `--approve`.
  - It is refused before resuming unless the invoice was flagged
    `bank_account_changed` and `--verification` has at least 10 characters.
  - The new account is taken from the extracted invoice, never typed.
  - Changes are appended to `vendor_changes`. Triggers block UPDATE and
    DELETE. `vendors.csv` is never edited.
  - The workflow uses `vendors.csv` + the latest change per vendor and field.
    The evaluation uses `vendors.csv` only.
  - No automatic vendor creation for `unknown_vendor`: approving it approves
    only that invoice.
- **Why:**
  - An explicit flag and a written verification make the reviewer confirm
    the change outside the invoice (for example by phone, using a number
    already on file).
  - Taking the account from the invoice avoids typing mistakes.
  - An append-only log gives a full audit trail and keeps the original data.
  - Evaluation results must stay reproducible, so they ignore local changes.
  - Adding a new vendor needs more checks (GSTIN verification with the
    government portal, KYC), which this project does not have yet.
- **Known limitation:** one person can both approve and verify. Real systems
  need two different people (maker-checker).
- **Revisit:** in Phase 8, with real users and roles.

## D14 - Optional local tracing with Phoenix (2026-12-02)

- **Context:** When an extraction is wrong or slow, the CLI output does not
  show which step failed, what the LLM was sent, or how many tokens it used.
  Phoenix shows each run as a tree of steps. But traces contain the full
  invoice text, and the tracing packages are large.
- **Decision:**
  - Tracing is off by default. `--trace` turns it on for `extract`,
    `validate`, `process` and `review`.
  - `arize-phoenix-otel` and `openinference-instrumentation-langchain` are an
    optional extra (`uv sync --extra tracing`), not main dependencies. They
    are imported only inside `setup_tracing()`.
  - Spans go only to a Phoenix on this machine (`localhost`, `127.0.0.1` or
    `::1`). Any other endpoint is refused. No hosted Phoenix, no API keys.
  - Tracing never stops processing: missing packages, a non-local endpoint
    or a stopped Phoenix print one line, and the command runs untraced.
    Spans are sent from a background thread (`batch=True`).
- **Why:**
  - CI and normal runs stay small and fast; no new dependency for users who
    do not trace.
  - Invoice text (GSTINs, bank accounts, amounts) must not leave the machine.
  - With the default one-span-at-a-time export, a stopped Phoenix made each
    span wait about 9 seconds for retries. A quick connection check before
    turning tracing on avoids that.
- **Revisit:** in Phase 8, if the deployed demo needs monitoring (then with
  a self-hosted collector and masked invoice text).

## D15 - Security: plain checks and human review, not an LLM guard (2026-12-11)

- **Context:** The text of an invoice is controlled by whoever sends it. A
  tricked model could return a wrong bank account or total, and its output
  feeds the rules. Vendor memory (D13) would also store a bank account taken
  from the invoice.
- **Decision:**
  - The model still only extracts (D6). Decisions come from rules and people.
  - New plain-Python checks: size limits (5 MB, 60,000 characters), an
    injection scan, and a grounding check (key values must appear in the
    document text).
  - A scan or grounding hit is always `review`. Only an oversized input is
    `reject`, and the model is not called. No check can approve anything.
  - `--update-vendor-bank` is refused when the invoice has `suspicious_content`
    or `ungrounded_field`.
  - Fake `<invoice>` tags in the text are removed before the prompt is built.
  - Prompt v3 is added, but the default stays v2.
  - Invoice text is cleaned of escape codes before it is printed.
- **Why:**
  - An LLM guard reads the same hostile text, so it can be tricked the same
    way. It also costs tokens, is not repeatable, and cannot be tested offline.
    Plain checks are free and run in the tests: 11 attack cases, no network.
  - A hit goes to review, not reject, because a false alarm should cost one
    look from a person, not a lost invoice. There are no false alarms on the
    100 sample invoices.
  - Two layers cover each other. Grounding catches values that are nowhere in
    the document. The vendor master catches a fake account that is in the text
    (for example in an injected note).
  - A tampered invoice must not change a vendor's stored bank account, because
    that would redirect later payments.
  - v3 is not the default because changing the default needs a measured
    comparison (D10), and real runs use free-tier tokens.
- **Known limits:** see `SECURITY.md`. The scan only knows its listed phrases,
  there is no maker-checker, and real models were not tested against the
  attacks.
- **Revisit:** when v3 is measured on real models; if real invoices cause false
  alarms; when a second reviewer is added (Phase 8); when OCR is added.



## D16 - MCP server: submit and read only, no invoice text out (2026-12-11)

- **Context:** An AI app should be able to call DocSentinel as a tool. But the
  assistant reads every answer, so any text copied from an invoice (a vendor
  name, a message with a quoted snippet) becomes input for that assistant:
  a second route for prompt injection. And a tool that approves invoices would
  let a tricked assistant approve payments.
- **Decision:**
  - The server uses stdio and the official `mcp` SDK (v2), as the optional
    extra `mcp`.
  - Four tools: `process_invoice`, `list_pending_reviews`,
    `get_invoice_result`, `get_vendor_history`. No tool to approve, reject or
    change a vendor. A person does that in the CLI (D11, D13).
  - Answers contain only ids that match a strict pattern, numbers, and one
    fixed sentence per rule (`agent_view.py`). Never vendor names, finding
    messages, review notes or verification text. Bank accounts show the last
    4 digits only.
  - Only a plain PDF file name inside one inbox folder can be submitted
    (`DOCSENTINEL_INBOX`, default `data/invoices`). No paths, no `..`, no links
    that point outside the folder.
  - At most 25 submissions per server run.
  - A refusal that the code expects shows a fixed message. Any other error
    shows only "Error executing tool"; the details stay in the server log.
  - CI installs all extras, so the MCP and tracing tests run in CI.
- **Why:**
  - Human review stays the last step (D6, D11). The MCP server must not weaken
    it.
  - Fixed sentences lose some detail (for example which field was not found in
    the document). That is acceptable: a person can read the details in the CLI.
  - A path allow-list stops an assistant from sending any PDF on the computer
    to an outside model.
  - Each submission calls the model and costs free-tier tokens. A loop in an
    assistant could use them all.
  - Validation errors from the libraries can quote invoice values, so they
    must not reach the assistant.
- **Revisit:** when an HTTP transport is added (needs a login); if an approve
  flow is ever wanted (it needs two people, a maker-checker); after trying it
  in a real desktop AI app.


## D17: Public demo with recorded model answers (v0.8)

- **Decision:**
  - The public Streamlit demo has no uploads, no API key and no live model
    calls. The model's answers for the 100 sample invoices (gpt-oss-120b,
    prompt v2) are recorded in `data/demo_extractions.json`.
  - Everything after extraction runs live: rules, grounding check, injection
    scan, the pause for human review, vendor memory.
  - Each visitor gets a private temporary folder with its own databases. At
    most 20 invoices per visit. Reviewer name up to 30 characters, note and
    verification up to 200.
  - Text that comes from an invoice is shown with `st.text`, `st.json` or
    `st.dataframe` only, never as markdown. Error messages are escaped.
  - The demo accepts only ids like `INV-0001`, nothing else.
  - The logic is in `demo.py` (tested). `app/streamlit_app.py` only draws it.
  - `streamlit` is a normal dependency, so the host installs it from
    `pyproject.toml` and `uv.lock`.
- **Why:**
  - A public upload box lets strangers send their own text to a model. That
    brings prompt-injection attempts, token costs and other people's documents.
  - An API key on a public host can leak or be used up.
  - Recorded answers are free, always the same, and still real model output.
  - The checks after extraction are the part of the project that does not
    depend on the model, so they are shown live.
  - Free hosting sleeps apps and its limits can change, so the demo must work
    with no secrets and little memory.
- **Revisit:** an "attack lab" tab (8b) with the 11 attack cases; a live model
  with the visitor's own key; a login with a maker-checker for reviews.