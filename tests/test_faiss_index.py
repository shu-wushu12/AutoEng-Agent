from unittest.mock import Mock

import numpy as np
import pytest

from autoeng_agent import faiss_index
from autoeng_agent.faiss_index import FaissIndex
from autoeng_agent.semantic import SemanticIndex


CARDS = [
    {"part": "LM358", "source": "a", "text": "甲。乙。丙。"},
    {"part": "LM358B", "source": "b", "text": "丁。戊。"},
]
MATRIX = np.array([[0.6, 0.8], [0.6, 0.8], [0.6, 0.8], [1, 0], [0, 1]])


@pytest.fixture
def local(monkeypatch, tmp_path):
    tags = Mock(return_value={"models": [{"name": "qwen3-embedding:0.6b", "digest": "v1"}]})
    encode = Mock(return_value=MATRIX)
    monkeypatch.setattr(faiss_index, "request_json", tags)
    monkeypatch.setattr(faiss_index, "embed_batch", encode)
    return tmp_path / "本地 缓存" / "test.idx", tags, encode


def test_reload_skips_documents_but_encodes_query(local, monkeypatch):
    path, _, encode = local
    assert not FaissIndex(CARDS, path).cache_hit
    index = FaissIndex(CARDS, path)
    assert index.cache_hit
    encode.assert_called_once()
    query = Mock(return_value=np.array([[1, 0]]))
    monkeypatch.setattr("autoeng_agent.semantic.embed_batch", query)
    assert index.search("LM358B GBW")[0]["text"] == "丁。"
    query.assert_called_once()
    assert index.search("LM358X") == []
    query.assert_called_once()


@pytest.mark.parametrize("change", ["text", "model", "truncated", "corrupt", "force"])
def test_rebuild(local, change):
    path, tags, encode = local
    FaissIndex(CARDS, path)
    cards = [dict(card) for card in CARDS]
    if change == "text":
        cards[0]["text"] = "丙。乙。甲。"
    elif change == "model":
        tags.return_value["models"][0]["digest"] = "v2"
    elif change == "truncated":
        path.write_bytes(b"broken")
    elif change == "corrupt":
        path.write_bytes(path.read_bytes() + b"!")
    assert not FaissIndex(cards, path, rebuild=change == "force").cache_hit
    assert FaissIndex(cards, path).cache_hit
    assert encode.call_count == 2


@pytest.mark.parametrize("k", [1, 2, 10])
def test_exact_filter_ties_and_positive_scores(local, monkeypatch, k):
    path, _, encode = local
    monkeypatch.setattr("autoeng_agent.semantic.embed_batch", encode)
    reference = SemanticIndex(CARDS)
    actual = FaissIndex(CARDS, path)
    for card in CARDS:
        query = np.array([1.0, 0.0])
        a = reference.search_vector(card, query, k)
        b = actual.search_vector(card, query, k)
        assert [h["text"] for h in a] == [h["text"] for h in b]
        assert [h["score"] for h in a] == pytest.approx([h["score"] for h in b])


def test_failed_rebuild_preserves_cache(local):
    path, _, encode = local
    FaissIndex(CARDS, path)
    encode.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError, match="offline"):
        FaissIndex(CARDS, path, rebuild=True)
    assert FaissIndex(CARDS, path).cache_hit
