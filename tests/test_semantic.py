import json
from io import BytesIO
from unittest.mock import patch

import numpy as np
import pytest

from autoeng_agent.config import Settings, load_settings
from autoeng_agent.exceptions import ModelResponseError
from autoeng_agent.semantic import SemanticIndex, embed_batch


CARDS = [
    {"part": "LM358", "text": "甲。乙。", "source": "a"},
    {"part": "LM358B", "text": "丙。丁。", "source": "b"},
]


def test_embed_http(monkeypatch):
    monkeypatch.setenv("AUTOENG_EMBEDDING_MODEL", "test-model")
    settings = load_settings(port=11500, timeout=7)
    with patch("autoeng_agent.llm.ollama.build_opener") as client:
        send = client.return_value.open
        send.return_value = BytesIO(b'{"embeddings":[[3,4]]}')
        matrix = embed_batch(["片段"], settings)
    req = send.call_args.args[0]
    assert req.full_url == "http://127.0.0.1:11500/api/embed"
    assert send.call_args.kwargs["timeout"] == 7
    assert json.loads(req.data) == {"model": "test-model", "input": ["片段"],
                                    "truncate": False, "options": {"num_ctx": 2048}}
    np.testing.assert_allclose(matrix, [[0.6, 0.8]])


def test_reuse_documents_and_filter_parts():
    with patch("autoeng_agent.semantic.post_json") as post:
        post.side_effect = [
            {"embeddings": [[1, 0], [0, 1], [0, 1], [1, 0]]},
            {"embeddings": [[1, 0]]},
            {"embeddings": [[0, 1]]},
        ]
        index = SemanticIndex(CARDS)
        assert index.search("LM358X") == []
        assert index.search("LM358B 参数")[0]["text"] == "丁。"
        assert index.search("LM358 参数")[0]["text"] == "乙。"
    assert post.call_count == 3
    bodies = [call.args[1] for call in post.call_args_list]
    assert bodies[0]["input"] == ["甲。", "乙。", "丙。", "丁。"]
    assert bodies[1]["input"][0].endswith("\nQuery: LM358B 参数")


@pytest.mark.parametrize("response", [
    {}, {"embeddings": [[0, 0]]}, {"embeddings": [[float("nan")]]},
    {"embeddings": [[1], [2]]}, {"embeddings": [1]}, {"embeddings": [["1"]]},
])
def test_bad_vectors(response):
    with patch("autoeng_agent.semantic.post_json", return_value=response):
        with pytest.raises(ModelResponseError):
            embed_batch(["a"], Settings())


def test_dimension_change():
    with patch("autoeng_agent.semantic.post_json") as post:
        post.side_effect = [{"embeddings": [[1]] * 4}, {"embeddings": [[1, 2]]}]
        with pytest.raises(ModelResponseError, match="维度"):
            SemanticIndex(CARDS).search("LM358")
