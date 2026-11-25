"""M1-6: public cases are complete and contain only synthetic facts."""
import json
from pathlib import Path
import re

CASES = Path(__file__).resolve().parents[1] / "eval" / "recall_cases.json"


def test_ten_complete_sanitized_recall_cases():
    raw = CASES.read_text(encoding="utf-8")
    cases = json.loads(raw)
    assert len(cases) == 10
    assert len({case["id"] for case in cases}) == 10
    for case in cases:
        for field in ("id", "question", "query", "expected_answer", "category", "source_message"):
            assert isinstance(case[field], str) and case[field].strip()
        assert case["source"]["kind"] in {"owner_test_sanitized", "seed"}
        assert case["source"]["reference"]
        assert case["expected_answer"] in case["source_message"]
        assert case["expected_answer"] not in case["query"]
        assert case["expected_answer"] not in case["question"]
    assert sum(case["source"]["kind"] == "owner_test_sanitized" for case in cases) == 3
    assert not re.search(r"\d{5,}|sk-[A-Za-z0-9]{8,}|https?://", raw)
