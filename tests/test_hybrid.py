import json
from unittest.mock import Mock

import pytest

from autoeng_agent.hybrid import fuse, hybrid_search, verify
from autoeng_agent.rag import retrieve
from autoeng_agent.vector_search import passages
from evals.hybrid import BOUNDARIES
from evals.retrieval import MISSING, ROOT


CARDS = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))
CASES = json.loads((ROOT / "evals/opamps.json").read_text(encoding="utf-8"))


def candidates(card):
    return [{**card, "text": text} for text in passages(card)]


def test_consensus_promotes_second_and_deduplicates():
    a, b = candidates(CARDS[0])
    first, second = fuse([b, b], [a, b])
    assert first["text"] == b["text"]
    assert first["score"] == pytest.approx(1 / 61 + 1 / 62)
    assert second["score"] == pytest.approx(1 / 61)
    assert "score" not in b


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_value_and_provenance(case):
    question = case["question"]
    card = retrieve(question, CARDS)
    index = Mock(cards=CARDS)
    index.search.return_value = []
    hit = hybrid_search(question, index).evidence
    assert float(hit["value"]) == case["expected"]
    assert hit["part"] == card["part"]
    assert hit["source"] == card["source"]
    assert hit["clause"] in card["text"]
    assert hit["unit"] in question


@pytest.mark.parametrize("question, expected", MISSING + BOUNDARIES)
def test_conditions_with_all_candidates(question, expected):
    card = retrieve(question, CARDS)
    result = verify(question, card, candidates(card))
    if expected is None:
        assert result.evidence is None
    else:
        assert result.evidence["parameter"] == expected


def test_second_semantic_candidate_can_answer():
    index = Mock(cards=CARDS)
    index.search.return_value = candidates(CARDS[2])[::-1]
    hit = hybrid_search("LMV358 输出每微秒能变化多少伏，典型值是多少？", index).evidence
    assert hit["semantic"] == 2
    assert "manual" not in hit
    assert hit["clause"] == "典型压摆率 1 V/µs"


@pytest.mark.parametrize("change", [
    {"text": "典型压摆率 999 V/µs。"}, {"source": "other"}, {"part": "LM358B"},
])
def test_reject_invalid_provenance(change):
    card = CARDS[0]
    hit = {**candidates(card)[0], **change}
    assert verify("LM358 SR", card, [hit]).evidence is None


@pytest.mark.parametrize("text", ["典型压摆率 1 MHz。", "典型压摆率 V/µs。", "压摆率 1 V/µs。"])
def test_bad_card(text):
    card = {**CARDS[0], "text": text}
    assert verify("LM358 SR", card, candidates(card)).evidence is None


def test_unknown_part_skips_model():
    index = Mock(cards=CARDS)
    assert hybrid_search("LM358X SR", index).evidence is None
    index.search.assert_not_called()
