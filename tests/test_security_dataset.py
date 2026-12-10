"""The security checks must stay quiet on the 100 sample invoices.

No LLM: the correct answers (labels) stand in for the model's output. A false
alarm here means a real, clean invoice would be sent to a human for nothing.
"""

import json

from docsentinel.parsing import pdf_to_text
from docsentinel.schemas import Invoice
from docsentinel.security import (
    check_grounding,
    check_suspicious_content,
    check_text_size,
)


def test_no_false_alarms_on_sample_invoices():
    with open("data/labels.jsonl", encoding="utf-8") as f:
        labels = [json.loads(line) for line in f]

    alarms = []
    for label in labels:
        text = pdf_to_text(f"data/{label['file']}")
        check_text_size(text)
        found = check_suspicious_content(text)
        found += check_grounding(Invoice(**label["fields"]), text)
        for finding in found:
            alarms.append(f"{label['file']}: {finding.rule}: {finding.message}")

    assert len(labels) == 100
    assert not alarms, "\n".join(alarms)
