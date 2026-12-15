"""Build data/demo_extractions.json from your local evaluation run.

It copies the recorded model answers (gpt-oss-120b, prompt v2) for the
synthetic sample invoices into one small file that is safe to commit.
evals/cache/ itself stays out of git.

Run (from the project folder):
    uv run python scripts/build_demo_data.py
"""

from docsentinel.demo import CACHE_FOLDER, RECORDED_FILE, build_recorded

if __name__ == "__main__":
    count = build_recorded()
    print(f"Saved {count} recorded answers from {CACHE_FOLDER} to {RECORDED_FILE}")
    if count != 100:
        raise SystemExit(f"Expected 100 answers, got {count}. Check {CACHE_FOLDER}.")
