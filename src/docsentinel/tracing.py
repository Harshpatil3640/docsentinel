"""Optional Phoenix tracing, switched on with --trace.

Phoenix and OpenInference are imported only inside setup_tracing(), so a run
without --trace never loads them and the app works without the "tracing" extra.

Traces contain invoice text, so we only send them to a Phoenix on this machine.
"""

import os
import socket
import sys
from urllib.parse import urlparse

DEFAULT_ENDPOINT = "http://localhost:6006/v1/traces"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def setup_tracing() -> bool:
    """Send LangChain / LangGraph spans to a local Phoenix. True if tracing is on.

    Never raises: if anything is missing, we print why and carry on without tracing.
    """
    try:
        from openinference.instrumentation.langchain import LangChainInstrumentor
        from phoenix.otel import register
    except ImportError:
        _say("Tracing packages not installed. Run: uv sync --extra tracing")
        return False

    endpoint = os.environ.get("PHOENIX_COLLECTOR_ENDPOINT", DEFAULT_ENDPOINT)
    url = urlparse(endpoint)
    if url.hostname not in LOCAL_HOSTS:
        _say(f"Tracing off: {endpoint} is not local. Traces contain invoice text.")
        return False
    if not _reachable(url.hostname, url.port or 80):
        _say(f"Tracing off: Phoenix is not running at {endpoint}.")
        return False

    try:
        # batch=True: spans are sent from a background thread, so a slow or
        # stopped Phoenix never blocks invoice processing.
        provider = register(
            project_name="docsentinel", endpoint=endpoint, batch=True, verbose=False
        )
        LangChainInstrumentor().instrument(tracer_provider=provider)
    except Exception as error:  # noqa: BLE001 - tracing must never stop processing
        _say(f"Tracing off: {error}")
        return False

    _say(f"Tracing on: {endpoint} (project docsentinel)")
    return True


def _reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def _say(message: str) -> None:
    # stderr, so the normal command output stays clean
    print(message, file=sys.stderr)
