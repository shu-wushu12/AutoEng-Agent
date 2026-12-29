import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest

from autoeng_agent.llm.ollama import chat
from autoeng_agent.rag import retrieve
from evals.benchmark import messages, score


ROOT = Path(__file__).resolve().parents[1]
CARDS = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("question, expected", [
    ("请查lm358b的压摆率", "LM358B"),
    ("LM358的失调电压", "LM358"),
    ("LMV358 GBW", "LMV358"),
    ("LM358BA", None),
    ("LM358-N", None),
    ("比较 LM358 和 LM358B", None),
    ("查一个运放", None),
])
def test_part_matching(question, expected):
    card = retrieve(question, CARDS)
    assert (card["part"] if card else None) == expected


def test_only_retrieved_context_changes():
    question = "LM358B 的 GBW？"
    plain = messages(question)
    card = retrieve(question, CARDS)
    augmented = messages(question, card)
    assert plain[0] == augmented[0]
    assert plain[1]["content"] == question
    assert augmented[1]["content"] == question + "\n参考资料：\n" + card["text"]


@pytest.mark.parametrize("answer, status", [
    ("1.20", "correct"), ("12", "wrong"), ("1.2 MHz", "format"),
    ("1.2 或 0.7", "format"), ("UNKNOWN", "unknown"),
])
def test_scoring(answer, status):
    assert score(answer, 1.2) == status


@pytest.mark.parametrize("options", [{}, {"reasoning_effort": "none"}])
def test_thinking_control_is_opt_in(options):
    with patch("autoeng_agent.llm.ollama.build_opener") as opener:
        client = opener.return_value
        client.open.return_value = BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        chat([], **options)
    body = json.loads(client.open.call_args.args[0].data)
    assert ("reasoning_effort" in body) == bool(options)
    if options:
        assert body["reasoning_effort"] == "none"
