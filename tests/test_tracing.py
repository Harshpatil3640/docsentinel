"""Optional Phoenix tracing (D14). No Phoenix server, no network, no LLM."""

import builtins
import subprocess
import sys

import pytest

import docsentinel
from docsentinel.tracing import setup_tracing

NO_TRACE_RUN = """
import sys
import docsentinel

seen = []
docsentinel._workflow = seen.append  # stand-in: no PDF, no LLM
sys.argv = ["docsentinel", "process", "x.pdf"]
docsentinel.main()
assert seen and seen[0].trace is False
loaded = [m for m in sys.modules if m.startswith(("phoenix", "openinference"))]
print("LOADED:", loaded)
"""


def test_no_trace_never_imports_phoenix():
    # A fresh interpreter, so modules imported by other tests do not count.
    result = subprocess.run(
        [sys.executable, "-c", NO_TRACE_RUN],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "LOADED: []" in result.stdout


def test_missing_packages_returns_false_with_message(monkeypatch, capsys):
    # Pretend the extra is not installed, even when it is.
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith(("phoenix", "openinference")):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    assert setup_tracing() is False
    assert "Run: uv sync --extra tracing" in capsys.readouterr().err


def test_phoenix_not_running_returns_false(monkeypatch, capsys):
    pytest.importorskip("phoenix.otel")
    pytest.importorskip("openinference.instrumentation.langchain")
    # Port 9 on this machine: nothing listens there, so the connection is refused.
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://127.0.0.1:9/v1/traces")

    assert setup_tracing() is False
    assert "Phoenix is not running" in capsys.readouterr().err


def test_non_local_endpoint_is_refused(monkeypatch, capsys):
    pytest.importorskip("phoenix.otel")
    pytest.importorskip("openinference.instrumentation.langchain")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "https://example.com/v1/traces")

    assert setup_tracing() is False
    assert "not local" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["extract", "validate", "process", "review"])
def test_trace_flag_in_help(command, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["docsentinel", command, "--help"])
    with pytest.raises(SystemExit):
        docsentinel.main()
    assert "--trace" in capsys.readouterr().out
