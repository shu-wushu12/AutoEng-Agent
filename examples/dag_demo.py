"""Day 8.2：离线推演分支与汇合，不向 Agent 注册新工具。"""

from autoeng_agent.dag import Step, WorkflowDAG
from autoeng_agent.projects import Design
from autoeng_agent.workflow import AMPLIFIER, print_dag


def design_graph():
    lookup, estimate, _ = AMPLIFIER
    resistor = Step("Design.rf_ohm", "host", ("goal",), "rf")
    summary = Step("设计摘要", "示例", ("estimate", "rf"), "summary")
    # 故意把最终步骤放在最前面。
    return WorkflowDAG((summary, lookup, resistor, estimate))


def main():
    graph = design_graph()
    print_dag(graph)
    design = Design()
    print(f"增益 {design.gain:g}，Rg = {design.rg_ohm:g} Ω，Rf = {design.rf_ohm:g} Ω")
    print("下面仅模拟产物可用情况，不查表、不仿真")
    available = {"goal"}
    for output in ("evidence", "estimate", "rf", "summary"):
        ready = [step.output for step in graph.ready_steps(available)]
        print(f"就绪 {ready}，假设完成 {output}")
        assert output in ready
        available.add(output)
    print("剩余就绪步骤", graph.ready_steps(available))


if __name__ == "__main__":
    main()
