"""Tests for prompt versions and the eval cache layout (no LLM needed)."""

import importlib.util
from pathlib import Path

import pytest

from docsentinel.extraction import (
    PROMPT_VERSION,
    PROMPTS,
    extract_invoice_with_usage,
    system_prompt,
)


def load_run_evals():
    path = Path("evals/run_evals.py")
    spec = importlib.util.spec_from_file_location("run_evals", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prompt_versions_exist_and_v2_extends_v1():
    assert {"v1", "v2"} <= set(PROMPTS)
    assert PROMPT_VERSION in PROMPTS
    assert PROMPTS["v2"].startswith(PROMPTS["v1"])
    assert "Summary lines" in PROMPTS["v2"]
    assert "not line items" in PROMPTS["v2"]


def test_unknown_prompt_version_raises_before_any_llm_call():
    with pytest.raises(ValueError, match="Unknown prompt version"):
        system_prompt("v99")
    # llm=None: the version check must fail before the model is touched.
    with pytest.raises(ValueError, match="Unknown prompt version"):
        extract_invoice_with_usage("text", None, "v99")


def test_cache_path_includes_prompt_version():
    run_evals = load_run_evals()
    label = {"file": "invoices/INV-0001.pdf"}
    path = run_evals.cache_file("llama3.2:3b", "v2", label)
    assert path == Path("evals/cache/llama3.2_3b/v2/INV-0001.json")
