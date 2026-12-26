import pytest

from power_demo import calculate_power
from resistance_demo import calculate_resistance
from tool_demo import current_amps


def test_current_amps():
    voltage_v = 5
    resistance_ohm = 1000

    actual_a = current_amps(voltage_v, resistance_ohm)

    assert actual_a == pytest.approx(0.005)  # 5 mA，以 A 为单位


@pytest.mark.parametrize("resistance_ohm", [0, -10])
def test_current_rejects_nonpositive_resistance(resistance_ohm):
    with pytest.raises(ValueError, match="电阻必须大于零"):
        current_amps(5, resistance_ohm)


@pytest.mark.parametrize("voltage_v, current_a, expected_w", [
    (12, 2, 24),
    (3.3, 0.02, 0.066),
    (12, 0, 0),
    (-12, 2, -24),
])
def test_power(voltage_v, current_a, expected_w):
    assert calculate_power(voltage_v, current_a) == pytest.approx(expected_w)


@pytest.mark.parametrize("voltage_v, current_a, expected_ohm", [
    (12, 2, 6),
    (5, 0.005, 1000),
    (-12, -2, 6),
])
def test_resistance(voltage_v, current_a, expected_ohm):
    assert calculate_resistance(voltage_v, current_a) == pytest.approx(expected_ohm)


@pytest.mark.parametrize("voltage_v, current_a", [
    (0, 2), (12, 0), (-12, 2), (12, -2),
])
def test_resistance_rejects_zero_or_opposite_signs(voltage_v, current_a):
    with pytest.raises(ValueError):
        calculate_resistance(voltage_v, current_a)


@pytest.mark.parametrize("tool", [current_amps, calculate_power, calculate_resistance])
@pytest.mark.parametrize("bad_value", ["12", True, float("inf"), float("nan")])
def test_tools_reject_invalid_numbers(tool, bad_value):
    with pytest.raises(ValueError, match="有限数字"):
        tool(bad_value, 2)

@pytest.mark.parametrize(
    "voltage_v, resistance_ohm, expected_a",
    [
        (5,1000,0.005),(12,600,0.02),(3.3,330,0.01),(-12,600,-0.02)
        # 在这里填写四组测试数据
    ]
)
def test_current_amps(
    voltage_v,
    resistance_ohm,
    expected_a
):
    # 执行函数
    # 验证结果
    actual_a = current_amps(voltage_v, resistance_ohm)
    assert actual_a == pytest.approx(expected_a)

@pytest.mark.parametrize("tool", [current_amps, calculate_power, calculate_resistance])
@pytest.mark.parametrize("bad_value", ["2", True, float("inf"), float("nan")])
def test_tools_reject_invalid_second_numbers(tool, bad_value):
    with pytest.raises(ValueError, match="有限数字"):
        tool(12, bad_value)
