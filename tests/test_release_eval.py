from evals.release import CHAIN, LOOKUP, grade


def test_number_without_tools_fails():
    result = grade("chain", CHAIN, ["约 150 kHz", "#page=6"], [], "约 150 kHz #page=6")
    assert result["answer_ok"] and not result["passed"]


def test_tools_without_citation_fail():
    result = grade("lookup", LOOKUP, ["3 mV", "#page=10"], LOOKUP, "3 mV")
    assert result["path_ok"] and not result["passed"]


def test_wrong_order_fails():
    assert not grade("chain", CHAIN, ["75 kHz"], CHAIN[::-1], "75 kHz")["passed"]


def test_abstention_must_not_cite_a_result():
    assert not grade("missing", LOOKUP, ["资料不足"], LOOKUP, "资料不足 3 mV #page=6")["passed"]
