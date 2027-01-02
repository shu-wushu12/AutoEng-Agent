"""离线预览 MCP 仿真工作流。只解析目标，不连接服务或生成报告。"""

import argparse
import math

from .dag import Step, WorkflowDAG
from .tools.bandwidth import CALC, Goal
from .tools.datasheet import TOOL_NAME
from .tools.simulation import AMP as AMP_TOOL, RC as RC_TOOL, parse_experiment

DEFAULT = "请查阅 LM358B 官方数据手册，估算增益为 10 的同相放大器闭环带宽，再使用 SPICE 验证，并分析理论与仿真的偏差。"
LOOKUP = "mcp_" + TOOL_NAME
AMP = "mcp_" + AMP_TOOL
RC = "mcp_" + RC_TOOL


AMPLIFIER = (
    Step(LOOKUP, "datasheet", ("goal",), "evidence"),
    Step(CALC, "host", ("goal", "evidence"), "estimate"),
    Step(AMP, "spice", ("goal", "evidence", "estimate"), "report"),
)
LOW_PASS = (Step(RC, "spice", ("goal",), "report"),)


def is_simulation(question):
    return "仿真" in question or "spice" in question.lower()


def simulation_steps(goal):
    """输入来自 parse_experiment，沿用它对型号、增益和单位的检查。"""
    if isinstance(goal, Goal) and goal == Goal("LM358B", 10):
        return AMPLIFIER
    if (isinstance(goal, tuple) and len(goal) == 2
            and all(type(x) in (int, float) and 0 < x < math.inf for x in goal)):
        return LOW_PASS
    raise ValueError("无法为此目标生成仿真计划")


def next_step(steps, available):
    """保留 Day 8.1 的元组调用方式。多轮执行时可以直接复用 WorkflowDAG。"""
    return WorkflowDAG(steps).next_step(available)


def print_dag(graph):
    print("依赖图（goal 为外部输入）")
    for step in graph.order:
        name = step.output
        children = graph.successors[name]
        print(f"  {name}  入度 {graph.indegree[name]}  出度 {len(children)}  后继 {', '.join(children) or '无'}")
    for number, layer in enumerate(graph.layers, 1):
        print(f"第 {number} 层  {', '.join(layer)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default=DEFAULT)
    parser.add_argument("--dag", action="store_true", help="显示邻接表、入度、出度与拓扑分层")
    args = parser.parse_args(argv)
    question = args.question
    if not is_simulation(question):
        parser.error("请明确输入含「仿真」或 SPICE 的实验目标")
    goal = parse_experiment(question)
    if isinstance(goal, str):
        parser.error(goal)
    title = (f"{goal.part} 同相增益 {goal.gain:g}，25°C" if isinstance(goal, Goal)
             else f"RC 低通，R = {goal[0]:g} Ω，C = {goal[1]:g} F")
    print(f"计划预览（未执行） · {title}")
    labels = {"goal": "工况", "evidence": "GBW 证据", "estimate": "理论带宽", "report": "仿真报告"}
    graph = WorkflowDAG(simulation_steps(goal))
    for number, step in enumerate(graph.order, 1):
        inputs = " + ".join(labels[name] for name in step.inputs)
        print(f"{number}. [{step.executor}] {step.tool}  {inputs} → {labels[step.output]}")
    if args.dag:
        print_dag(graph)


if __name__ == "__main__":
    main()
