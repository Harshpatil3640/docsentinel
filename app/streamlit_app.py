"""DocSentinel public demo (Streamlit). A thin screen over docsentinel.demo.

Rules for this file (see D17):
- No logic here. The work happens in docsentinel.demo.
- Text that comes from an invoice is shown with st.text, st.json or
  st.dataframe only. Never as markdown.
- No uploads, no API key, no model calls.
"""

import re
import sys
from pathlib import Path

import streamlit as st

# Fallback so the app also runs when the package is not installed.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docsentinel import demo

st.set_page_config(page_title="DocSentinel demo", page_icon="🛡️", layout="wide")


@st.cache_resource
def _setup() -> dict:
    demo.remove_old_folders()  # folders of earlier visits
    return demo.load_recorded()


def _plain(message: object) -> str:
    """Make a message safe for st.error: no markdown can be written through it."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$&])", r"\\\1", str(message))


def _session() -> demo.Session:
    if "session" not in st.session_state:
        st.session_state["session"] = demo.Session(_setup())
    return st.session_state["session"]


def _show_result(result: dict) -> None:
    st.text(f"Invoice: {result['invoice_id']}")
    st.text(f"Rules decision: {result['rules_decision']}")
    if result["waiting"]:
        st.warning("Paused. A person must review this invoice (see Review queue).")
    else:
        st.text(f"Final decision: {result['final_decision']}")
        if result["reviewer"]:
            st.text(f"Reviewed by: {result['reviewer']}")
            st.text(f"Note: {result['review_note']}")
    if result["findings"]:
        st.dataframe(result["findings"], hide_index=True)
    else:
        st.text("No findings. Every rule passed.")
    for change in result["vendor_changes"]:
        st.text(
            f"Vendor bank account saved: {change['old_account']} -> "
            f"{change['new_account']}"
        )
    with st.expander("Fields the model extracted"):
        st.json(result["fields"])


def check_tab(session: demo.Session) -> None:
    recorded = _setup()
    st.caption(
        "The model's answers are recorded "
        f"({recorded['model']}, prompt {recorded['prompt_version']}). "
        "Nothing is uploaded and no model is called. "
        "The checks after extraction run live."
    )
    invoice_id = st.selectbox("Sample invoice", sorted(recorded["invoices"]))
    left, right = st.columns(2)
    try:
        with left:
            st.image(demo.page_image(invoice_id), caption="The PDF page")
        with right:
            st.text(demo.invoice_text(invoice_id))
    except demo.DemoError as error:
        st.error(_plain(error))
        return
    if st.button("Run the checks", type="primary"):
        try:
            st.session_state["last_result"] = session.run(invoice_id)
        except demo.DemoError as error:
            st.session_state.pop("last_result", None)
            st.error(_plain(error))
    st.text(f"Runs used: {session.runs} of {session.max_runs}")
    if "last_result" in st.session_state:
        _show_result(st.session_state["last_result"])


def review_tab(session: demo.Session) -> None:
    pending = session.pending()
    if not pending:
        st.text("Nothing is waiting for review.")
        return
    for item in pending:
        invoice_id = item["invoice_id"]
        st.subheader(invoice_id)
        st.text(f"Total: {item['total']}")
        st.dataframe(item["findings"], hide_index=True)
        with st.form(f"review-{invoice_id}"):
            action = st.radio("Decision", ["approve", "reject"], horizontal=True)
            reviewer = st.text_input("Your name", max_chars=demo.MAX_NAME)
            note = st.text_input("Note", max_chars=demo.MAX_NOTE)
            update = st.checkbox(
                "I verified the new bank account with the vendor. "
                "Save it as their account."
            )
            verification = st.text_input(
                "How did you verify it? (needed if the box is ticked)",
                max_chars=demo.MAX_VERIFICATION,
            )
            sent = st.form_submit_button("Submit decision")
        if sent:
            try:
                result = session.review(
                    invoice_id,
                    action,
                    reviewer,
                    note,
                    update_vendor_bank=update,
                    verification=verification,
                )
            except demo.DemoError as error:
                st.error(_plain(error))
            else:
                st.session_state["last_result"] = result
                st.rerun()


def history_tab(session: demo.Session) -> None:
    rows = session.history()
    if not rows:
        st.text("No invoices processed in this visit yet.")
        return
    st.dataframe(
        [{k: v for k, v in row.items() if k != "findings"} for row in rows],
        hide_index=True,
    )


def about_tab() -> None:
    st.markdown(
        "**DocSentinel** checks GST invoices. Extraction is done by a model. "
        "Everything after that is ordinary code: GST rules, grounding checks, "
        "an injection scan, a pause for a human, and vendor memory.\n\n"
        "**This demo**\n"
        "- uses recorded model answers for 100 synthetic invoices\n"
        "- has no uploads and no API key\n"
        "- gives every visit its own private, temporary data\n\n"
        "**Honest limits**\n"
        "- the data is synthetic\n"
        "- the model was measured on this dataset only\n"
        "- there is no login, so anyone can act as the reviewer here\n\n"
        "Code and write-up: https://github.com/Harshpatil3640/docsentinel"
    )


def main() -> None:
    st.title("DocSentinel: GST invoice checker")
    session = _session()
    tabs = st.tabs(["Check an invoice", "Review queue", "History", "About"])
    with tabs[0]:
        check_tab(session)
    with tabs[1]:
        review_tab(session)
    with tabs[2]:
        history_tab(session)
    with tabs[3]:
        about_tab()


main()
