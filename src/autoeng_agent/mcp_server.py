"""直流计算 MCP 服务。标准输出只供 SDK 发送协议消息。"""

from typing import Annotated, TypedDict

from pydantic import BaseModel, Field

from autoeng_agent.mcp_common import EngineeringServer
from autoeng_agent.tools.current import current_amps
from autoeng_agent.tools.power import calculate_power
from autoeng_agent.tools.resistance import calculate_resistance


server = EngineeringServer("AutoEng Engineering", log_level="WARNING")


# 共用严格数值类型。只有求电阻要求电压、电流非零且同号。
Voltage = Annotated[float, Field(strict=True, allow_inf_nan=False, description="电压，单位 V")]
Current = Annotated[float, Field(strict=True, allow_inf_nan=False, description="电流，单位 A")]
Resistance = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False, description="电阻，单位 Ω")]
NonzeroVoltage = Annotated[Voltage, Field(json_schema_extra={"not": {"const": 0}})]
NonzeroCurrent = Annotated[Current, Field(json_schema_extra={"not": {"const": 0}})]


class PowerResult(TypedDict):
    power_w: float


class ResistanceResult(BaseModel):
    resistance_ohm: Resistance


class CurrentResult(TypedDict):
    current_a: float


@server.tool(name="current_amps")
def measure_current(voltage_v: Voltage, resistance_ohm: Resistance) -> CurrentResult:
    """根据欧姆定律计算理想电阻的电流，单位 A。"""
    return {"current_a": current_amps(voltage_v, resistance_ohm)}


@server.tool(name="calculate_power")
def measure_power(voltage_v: Voltage, current_a: Current) -> PowerResult:
    """已知电压 V 和电流 A，求带符号的直流功率 W。允许零值和负功率。"""
    return {"power_w": calculate_power(voltage_v, current_a)}


@server.tool(name="calculate_resistance")
def measure_resistance(voltage_v: NonzeroVoltage, current_a: NonzeroCurrent) -> ResistanceResult:
    """已知电压 V 和电流 A，求理想正电阻的阻值 Ω。电压和电流必须非零且同号。"""
    return ResistanceResult(resistance_ohm=calculate_resistance(voltage_v, current_a))


if __name__ == "__main__":
    server.run(transport="stdio")
