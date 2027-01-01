import pytest

from evals.persistence import benchmark
from autoeng_agent.database import open_database


@pytest.mark.parametrize("count", [1, 10])
def test_isolated_benchmark(tmp_path, count):
    path = tmp_path / "bench.sqlite3"
    result = benchmark(path, count)
    assert result["samples"] == count
    for key in ("save_pair_ms", "recent_pairs_ms"):
        assert 0 <= result[key]["p50"] <= result[key]["p95"]
    with open_database(path) as db:
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone() == (2 * count,)
