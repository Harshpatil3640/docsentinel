"""Measure how well each model extracts the 100 test invoices.

  uv run python evals/run_evals.py run --provider groq --model openai/gpt-oss-120b
  uv run python evals/run_evals.py run --provider ollama --model llama3.2:3b \
      --prompt v2 --limit 10
  uv run python evals/run_evals.py report
  uv run python evals/run_evals.py diff --model llama3.2:3b --prompt v2

`run` saves one JSON file per invoice in evals/cache/<model>/<prompt>/, so a
run that stops (rate limit, Ctrl+C) continues where it left off. `report`
reads the cache, scores every (model, prompt version) pair and writes
evals/results.md. No LLM is called by `report` or `diff`.
"""

import argparse
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

from docsentinel.evaluation import (
    ALL_FIELDS,
    compare_fields,
    compare_line,
    decisions_for,
)
from docsentinel.extraction import PROMPT_VERSION, PROMPTS
from docsentinel.rules import load_vendors

DATA = Path("data")
CACHE = Path("evals/cache")
RESULTS = Path("evals/results.md")
REFERENCE_DATE = date(2026, 11, 17)  # the "today" the dataset was built for
# Text that shows the model itself gave a bad answer (counted as an error).
MODEL_MISTAKES = (
    "tool_use_failed",
    "did not fit the schema",
    "validation error",
    "OutputParserException",
)
HEADER = (
    "| Model | Prompt | Provider | Invoices | Errors | All fields right "
    "| Right decision "
    "| Problems caught | False alarms | Avg time | Avg tokens |"
)


def load_labels() -> list[dict]:
    with open(DATA / "labels.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "_", model)


def cache_dir(model: str, prompt: str) -> Path:
    return CACHE / slug(model) / prompt


def cache_file(model: str, prompt: str, label: dict) -> Path:
    return cache_dir(model, prompt) / (Path(label["file"]).stem + ".json")


def wait_seconds(error: Exception) -> float | None:
    """Seconds to wait after a rate-limit error; None if it is not one."""
    text = str(error)
    if "rate_limit" not in text and "429" not in text:
        return None
    if "per day" in text or "TPD" in text or "RPD" in text:
        raise SystemExit(
            "Daily limit reached for this model. Results so far are saved; "
            "run the same command again tomorrow to continue."
        )
    found = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", text)
    if not found:
        return 30.0
    return int(found.group(1) or 0) * 60 + float(found.group(2)) + 1


def extract_one(pdf: Path, llm, prompt: str) -> dict:
    """Extract one invoice and return what we store in the cache.

    A wrong answer from the model is recorded as an error. Any other failure
    (wrong model name, bad API key, no internet) stops the run instead, so it
    can't be scored as if the model got everything wrong.
    """
    from docsentinel.extraction import extract_invoice_with_usage
    from docsentinel.parsing import pdf_to_text

    text = pdf_to_text(pdf)
    for _attempt in range(6):
        start = time.perf_counter()
        try:
            invoice, tokens = extract_invoice_with_usage(text, llm, prompt)
            return {
                "fields": invoice.model_dump(),
                "error": None,
                "seconds": round(time.perf_counter() - start, 2),
                **tokens,
            }
        except SystemExit:
            raise
        except Exception as error:  # noqa: BLE001 - sorted out below
            message = f"{type(error).__name__}: {error}"
            pause = wait_seconds(error)
            if pause is not None:
                print(f"   rate limit, waiting {pause:.0f}s ...")
                time.sleep(pause)
                continue
            if not any(sign in message for sign in MODEL_MISTAKES):
                raise SystemExit(
                    f"Stopped: setup problem, not a model mistake.\n{message}"
                )
            return {
                "fields": None,
                "error": message[:500],
                "seconds": round(time.perf_counter() - start, 2),
                "input_tokens": 0,
                "output_tokens": 0,
            }
    raise SystemExit("Still rate-limited after 6 tries. Run the command again later.")


def run(
    provider: str, model: str, prompt: str, limit: int | None, delay: float
) -> None:
    from docsentinel.llm import get_llm

    llm = get_llm(provider, model)
    labels = load_labels()[:limit]
    done = 0
    for i, label in enumerate(labels, 1):
        out = cache_file(model, prompt, label)
        if out.exists():
            continue
        print(f"[{i:3}/{len(labels)}] {out.stem} working...", flush=True)
        record = extract_one(DATA / label["file"], llm, prompt)
        record.update(provider=provider, model=model, prompt_version=prompt)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=2), encoding="utf-8")
        done += 1
        status = "ok" if record["error"] is None else "ERROR"
        tokens = record["input_tokens"] + record["output_tokens"]
        print(f"          {status} {record['seconds']}s {tokens} tokens", flush=True)
        if delay:
            time.sleep(delay)
    print(f"Done. {done} new invoices extracted with {model} (prompt {prompt}).")


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def score_model(model_dir: Path, labels: list[dict], vendors: dict) -> dict | None:
    records = {}
    for label in labels:
        path = model_dir / (Path(label["file"]).stem + ".json")
        if path.exists():
            records[label["file"]] = json.loads(path.read_text(encoding="utf-8"))
    if not records:
        return None

    first = next(iter(records.values()))
    done = [lab for lab in labels if lab["file"] in records]
    ok = [lab for lab in done if records[lab["file"]]["fields"] is not None]

    field_right = dict.fromkeys(ALL_FIELDS, 0)
    exact = 0
    for lab in ok:
        result = compare_fields(records[lab["file"]]["fields"], lab["fields"])
        for name, right in result.items():
            field_right[name] += right
        exact += all(result.values())

    truth = decisions_for(
        done, {lab["file"]: lab["fields"] for lab in done}, vendors, REFERENCE_DATE
    )
    got = decisions_for(
        done, {f: r["fields"] for f, r in records.items()}, vendors, REFERENCE_DATE
    )
    right_decision = sum(got[f]["decision"] == truth[f]["decision"] for f in truth)
    bad = [lab for lab in done if lab["problem"]]
    caught = sum(lab["problem"] in got[lab["file"]]["found"] for lab in bad)
    clean = [lab for lab in done if not lab["problem"]]
    false_alarms = sum(got[lab["file"]]["decision"] != "approve" for lab in clean)

    n = len(done)
    return {
        "model": first["model"],
        "prompt": model_dir.name,  # the folder is the prompt version
        "provider": first["provider"],
        "done": n,
        "errors": n - len(ok),
        "field_right": field_right,
        "ok": len(ok),
        "exact": exact,
        "right_decision": right_decision,
        "caught": caught,
        "bad": len(bad),
        "false_alarms": false_alarms,
        "clean": len(clean),
        "seconds": sum(r["seconds"] for r in records.values()) / n,
        "tokens": sum(r["input_tokens"] + r["output_tokens"] for r in records.values())
        / n,
    }


def report() -> None:
    labels = load_labels()
    vendors = load_vendors(DATA / "vendors.csv")
    scores = [
        s
        for d in sorted(CACHE.glob("*/*"))
        if d.is_dir() and (s := score_model(d, labels, vendors))
    ]
    if not scores:
        sys.exit("No results in evals/cache yet. Use the run command first.")

    lines = [
        "# Evaluation results",
        "",
        "Generated by `uv run python evals/run_evals.py report`.",
        f"Dataset: {len(labels)} synthetic GST invoices. Reference date: 2026-11-17.",
        "",
        "## Summary",
        "",
        HEADER,
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        lines.append(
            f"| {s['model']} | {s['prompt']} | {s['provider']} | {s['done']} "
            f"| {s['errors']} "
            f"| {pct(s['exact'], s['done'])} | {pct(s['right_decision'], s['done'])} "
            f"| {s['caught']}/{s['bad']} | {s['false_alarms']}/{s['clean']} "
            f"| {s['seconds']:.1f}s | {s['tokens']:.0f} |"
        )
    lines += [
        "",
        "## Accuracy per field",
        "",
        "| Field | "
        + " | ".join(f"{s['model']} ({s['prompt']})" for s in scores)
        + " |",
        "|---|" + "---|" * len(scores),
    ]
    for name in ALL_FIELDS:
        cells = [pct(s["field_right"][name], s["done"]) for s in scores]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## How to read this",
        "",
        "- **All fields right**: every field and line item matches the label.",
        "- Numbers count as right within 1 paisa.",
        "- **Right decision**: same approve / review / reject as the correct labels give.",
        "- **Problems caught**: planted problems where that problem's rule fired.",
        "- **False alarms**: clean invoices that were not approved.",
        "- Errors (the model's answer did not fit the schema) count as wrong.",
        "- **Prompt**: the system prompt version (see `PROMPTS` in extraction.py).",
        "- Rows with fewer invoices are a sample (the first N invoices).",
        "",
    ]
    RESULTS.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"Saved {RESULTS}")


def diff(model: str, prompt: str) -> None:
    """Print what a model got wrong with one prompt, invoice by invoice."""
    folder = cache_dir(model, prompt)
    if not folder.is_dir():
        sys.exit(f"No cached results for {model} in {folder}.")
    wrong_count = 0
    for label in load_labels():
        path = folder / (Path(label["file"]).stem + ".json")
        if not path.exists():
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        name = path.stem
        if record["fields"] is None:
            print(f"{name}: ERROR {record['error'][:150]}")
            wrong_count += 1
            continue
        got, want = record["fields"], label["fields"]
        wrong = [f for f, right in compare_fields(got, want).items() if not right]
        if not wrong:
            continue
        wrong_count += 1
        print(f"{name}: wrong fields: {', '.join(wrong)}")
        for field in wrong:
            if field != "line_items":
                print(f"   {field}: got {got.get(field)!r}, want {want[field]!r}")
                continue
            rows_got, rows_want = got["line_items"], want["line_items"]
            if len(rows_got) != len(rows_want):
                print(f"   line_items: got {len(rows_got)} rows, want {len(rows_want)}")
            for i, (g, w) in enumerate(zip(rows_got, rows_want, strict=False), 1):
                if not compare_line(g, w):
                    print(f"   row {i} got  {g}")
                    print(f"   row {i} want {w}")
    print(f"{wrong_count} invoices with at least one mistake.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="extract invoices with one model")
    run_cmd.add_argument("--provider", required=True, choices=["groq", "ollama"])
    run_cmd.add_argument("--model", required=True)
    run_cmd.add_argument("--limit", type=int, help="only the first N invoices")
    run_cmd.add_argument("--delay", type=float, default=0, help="seconds between calls")
    run_cmd.add_argument("--prompt", choices=list(PROMPTS), default=PROMPT_VERSION)
    commands.add_parser("report", help="score the cached results")
    diff_cmd = commands.add_parser("diff", help="show what one model got wrong")
    diff_cmd.add_argument("--model", required=True)
    diff_cmd.add_argument("--prompt", choices=list(PROMPTS), default="v1")
    args = parser.parse_args()

    if args.command == "run":
        run(args.provider, args.model, args.prompt, args.limit, args.delay)
    elif args.command == "diff":
        diff(args.model, args.prompt)
    else:
        report()


if __name__ == "__main__":
    main()
