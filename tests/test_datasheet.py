from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from autoeng_agent import faiss_index
from autoeng_agent.datasheet import build_cards, parse_pdf, read_page, values_by_column
from autoeng_agent.vector_search import passages, search


PDF = Path(__file__).resolve().parents[1] / ".autoeng-cache/lm358.pdf"
COLUMNS = [(x, 0, x + 10, 10) for x in (0, 10, 20)]


def word(x, value):
    return {"x0": x - 1, "x1": x + 1, "text": value}


def test_coordinates_preserve_missing_columns_and_signs():
    words = [word(25, "±3.0"), word(15, "±0.3")]
    assert values_by_column(words, COLUMNS) == {"min": None, "typ": "±0.3", "max": "±3.0"}
    assert values_by_column([word(5, "65")], COLUMNS)["min"] == "65"


@pytest.mark.parametrize("words", [[], [word(35, "1")], [word(5, "mV")],
                                   [word(11, "1"), word(15, "2")]])
def test_unknown_layout_fails_closed(words):
    with pytest.raises(ValueError):
        values_by_column(words, COLUMNS)


def test_wrong_revision():
    page = Mock(page_number=6)
    page.extract_text.return_value = "SLOS068XX"
    with pytest.raises(ValueError, match="SLOS068AB"):
        list(read_page(page, "test"))


def test_chunk_and_metadata_survive_faiss(tmp_path, monkeypatch):
    base = dict(symbol="VOS", parameter="输入失调电压", min=None, typ=None, unit="mV",
                source="local", temperature="TA = 25°C", condition="")
    rows = [dict(base, part="LM358", page=10, max="7"),
            dict(base, part="LM358BA", page=6, max="±2.0")]
    cards = build_cards(rows)
    assert len(passages(cards[1])) == 1
    assert search("LM358BA VOS", cards)[0]["metadata"] == rows[1]
    monkeypatch.setattr(faiss_index, "model_digest", lambda _: "test")
    monkeypatch.setattr(faiss_index, "embed_batch", lambda *_: np.eye(2))
    index = faiss_index.FaissIndex(cards, tmp_path / "demo.idx")
    hit, = index.search_vector(cards[1], np.array([0., 1.]), 1)
    assert hit["metadata"] == rows[1]
    assert "±2.0" in hit["text"] and "典型" not in hit["text"]


@pytest.mark.skipif(not PDF.exists(), reason="本地未下载 TI SLOS068AB")
def test_real_datasheet():
    rows = parse_pdf(PDF)
    assert len(rows) == 20
    assert len(build_cards(rows)) == 4
    for part, values in {"LM358": ("3", "7", "9"), "LM358A": ("2", "3", "5"),
                         "LM358B": ("±0.3", "±3.0", "±4"), "LM358BA": (None, "±2.0", "±2.5")}.items():
        selected = [r for r in rows if r["part"] == part]
        assert all(r["document"] == "SLOS068AB" and len(r["sha256"]) == 64 for r in selected)
        normal, extended = [r for r in selected if r["symbol"] == "VOS"]
        assert (normal["typ"], normal["max"], extended["max"]) == values
        assert normal["temperature"] == "TA = 25°C"
        assert extended["typ"] is None and "to" in extended["temperature"]
        assert normal["unit"] == extended["unit"] == "mV"
        params = {r["symbol"]: r for r in selected}
        psrr = params["PSRR"]
        if "B" in part:
            assert (psrr["page"], psrr["typ"], psrr["unit"]) == (6, "±2", "µV/V")
            assert params["GBW"]["typ"] == "1.2" and params["SR"]["typ"] == "0.5"
        else:
            assert (psrr["page"], psrr["min"], psrr["unit"]) == (10, "65", "dB")
            assert params["GBW"]["typ"] == "0.7" and params["SR"]["typ"] == "0.3"
            assert "VCM = 0 V" in extended["condition"] and "25°C" in psrr["notes"]
