import json
from pathlib import Path

import numpy as np
import pytest

from autoeng_agent.vector_search import embed, normalize, search


ROOT = Path(__file__).resolve().parents[1]
CARDS = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))
CASES = json.loads((ROOT / "evals/opamps.json").read_text(encoding="utf-8"))


def test_aliases_and_repetition():
    np.testing.assert_array_equal(embed("压摆率、转换速率和sr"), [0, 1, 0])
    np.testing.assert_array_equal(embed("GBW和Vos"), [1, 0, 1])


def test_normalize_rows_and_zero():
    with np.errstate(all="raise"):
        result = normalize([[3, 4, 0], [0, 0, 0]])
    np.testing.assert_allclose(result, [[0.6, 0.8, 0], [0, 0, 0]])


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_retrieve_evidence(case):
    question = case["question"]
    hit, = search(question, CARDS, k=1)
    assert hit["part"] == question.split()[1]
    parameter = next(p for p in ("增益带宽积", "压摆率", "输入失调电压") if p in question)
    assert parameter in hit["text"]
    assert hit["source"].endswith("/" + hit["part"])


def test_rank_two_concepts():
    hits = search("LM358B 的转换速率和输入偏移电压", CARDS)
    assert [hit["score"] for hit in hits] == pytest.approx([1 / np.sqrt(2), 0.5])
    assert "3 mV" in hits[0]["text"]
    assert "0.5 V/µs" in hits[1]["text"]


@pytest.mark.parametrize("question", [
    "LM358B 的供电电压", "LM358B 输出爬升有多快", "LM358 和 LM358B 的 GBW",
    "LM358X 的转换速率", "压摆率是多少",
])
def test_no_match(question):
    assert search(question, CARDS) == []


def test_invalid_k():
    with pytest.raises(ValueError):
        search("LM358 GBW", CARDS, k=0)
