"""结构化仿真计划。命令行只生成、读取和校验 JSON，不调用工具。"""

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .dag import Step, WorkflowDAG
from .rc import rc_cutoff_hz
from .tools.bandwidth import Goal
from .tools.simulation import parse_experiment
from .workflow import AMP, AMPLIFIER, DEFAULT, LOOKUP, LOW_PASS, RC, is_simulation, simulation_steps

GBW_QUERY = "LM358B 在 25°C 的典型 GBW 是多少 MHz？"
COMPARE_RC = "compare_rc_cutoffs"
SPECS = {step.tool: step for step in AMPLIFIER + LOW_PASS}
SPECS[COMPARE_RC] = Step(COMPARE_RC, "host", ("left", "right"), "comparison")


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value) or value == "goal":
        raise ValueError(f"无效步骤 ID {value!r}，goal 保留给外部工况")
    return value


@dataclass(frozen=True)
class PlanStep:
    step_id: str
    tool: str
    arguments: Mapping[str, str | float] = field(default_factory=dict)
    sources: Mapping[str, str] = field(default_factory=dict)
    depends_on: tuple[str, ...] = ()

    def __post_init__(self):
        _identifier(self.step_id)
        if not isinstance(self.tool, str) or self.tool not in SPECS:
            raise ValueError(f"{self.step_id} 使用未知工具")
        if not isinstance(self.arguments, Mapping) or not isinstance(self.sources, Mapping):
            raise ValueError("arguments 和 sources 必须为映射")
        args = dict(self.arguments)
        if self.tool == RC:
            if args.keys() != {"resistance_ohm", "capacitance_farad"}:
                raise ValueError("RC 必须提供 resistance_ohm 和 capacitance_farad")
            rc_cutoff_hz(**args)
        elif self.tool == LOOKUP:
            if args != {"question": GBW_QUERY}:
                raise ValueError("查表仅支持固定 LM358B 典型 GBW 问题")
        elif args:
            raise ValueError(f"{self.tool} 的 arguments 必须为空对象")
        required = set(SPECS[self.tool].inputs) - {"goal"}
        if self.sources.keys() != required:
            raise ValueError(f"{self.step_id} 的 inputs 必须为 {sorted(required)}")
        if not isinstance(self.depends_on, (tuple, list)):
            raise ValueError("depends_on 必须为步骤 ID 列表")
        for source in (*self.sources.values(), *self.depends_on):
            _identifier(source)
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError(f"{self.step_id} 的 depends_on 有重复项")
        # 避免调用方在校验之后通过原字典改变计划。
        object.__setattr__(self, "arguments", MappingProxyType(args))
        object.__setattr__(self, "sources", MappingProxyType(dict(self.sources)))
        object.__setattr__(self, "depends_on", tuple(self.depends_on))

    @property
    def output(self):
        return SPECS[self.tool].output

    def graph_node(self):
        # 同一上游既提供数据又被显式要求先完成时，只计算一条边。
        inputs = tuple(dict.fromkeys(("goal", *self.sources.values(), *self.depends_on)))
        return Step(self.tool, SPECS[self.tool].executor, inputs, self.step_id)

    def to_dict(self):
        return {"step_id": self.step_id, "tool": self.tool, "arguments": dict(self.arguments),
                "inputs": {key: {"from_step": source} for key, source in self.sources.items()},
                "depends_on": list(self.depends_on)}

    @classmethod
    def from_dict(cls, data):
        required = {"step_id", "tool"}
        if (not isinstance(data, dict) or not required <= data.keys()
                or data.keys() - required - {"arguments", "inputs", "depends_on"}):
            raise ValueError("步骤字段缺失或包含未知字段")
        inputs = data.get("inputs", {})
        if not isinstance(inputs, dict):
            raise ValueError("inputs 必须为对象")
        sources = {}
        for key, ref in inputs.items():
            if not isinstance(ref, dict) or ref.keys() != {"from_step"}:
                raise ValueError(f"{key} 必须使用 from_step 引用")
            sources[key] = ref["from_step"]
        return cls(data["step_id"], data["tool"], data.get("arguments", {}), sources, data.get("depends_on", []))


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 字段 {key}")
        result[key] = value
    return result


class Plan:
    def __init__(self, steps):
        self.steps = tuple(steps)
        index = {s.step_id: s for s in self.steps}
        if len(index) != len(self.steps):
            raise ValueError("重复步骤 ID")
        self.by_id = MappingProxyType(index)
        self.graph = WorkflowDAG(s.graph_node() for s in self.steps)
        for step in self.steps:
            for name, source in step.sources.items():
                if step.tool == COMPARE_RC:
                    if index[source].tool != RC:
                        raise ValueError("截止频率比较只能引用 RC 仿真")
                elif index[source].output != name:
                    raise ValueError(f"{step.step_id} 的 {name} 与 {source} 的输出类型不符")
            if step.tool == COMPARE_RC and step.sources["left"] == step.sources["right"]:
                raise ValueError("比较需要两个不同的 RC 步骤")
            if step.tool == AMP:
                estimate = index[step.sources["estimate"]]
                if estimate.sources["evidence"] != step.sources["evidence"]:
                    raise ValueError(f"{step.step_id} 的估算与仿真必须引用同一份手册证据")

    def ready_steps(self, completed):
        completed = set(completed)
        unknown = completed - self.by_id.keys()
        if unknown:
            raise ValueError(f"未知已完成步骤 {unknown}")
        nodes = self.graph.ready_steps({"goal", *completed})
        return tuple(self.by_id[node.output] for node in nodes)

    def resolve_inputs(self, step_id, results):
        """results 以步骤 ID 为键。只取显式引用的值，不把控制依赖传入工具。"""
        if step_id not in self.by_id or self.by_id[step_id] not in self.ready_steps(results):
            raise ValueError(f"{step_id} 未就绪或已完成")
        return {name: results[source] for name, source in self.by_id[step_id].sources.items()}

    def to_json(self):
        data = {"version": 1, "steps": [step.to_dict() for step in self.steps]}
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)

    @classmethod
    def from_json(cls, text):
        data = json.loads(text, object_pairs_hook=_unique_keys)
        if (not isinstance(data, dict) or data.keys() != {"version", "steps"}
                or type(data["version"]) is not int or data["version"] != 1 or not isinstance(data["steps"], list)):
            raise ValueError("计划需要 version = 1 和 steps 数组")
        return cls(PlanStep.from_dict(item) for item in data["steps"])


def simulation_plan(goal):
    """仅将内置的单工况模板转换为真实 Agent 使用的计划。"""
    templates = simulation_steps(goal)
    ids = {"evidence": "lookup_01", "estimate": "estimate_01", "report": "simulate_01"}
    result = []
    for step in templates:
        args = {}
        if step.tool == LOOKUP:
            args = {"question": GBW_QUERY}
        elif step.tool == RC:
            args = {"resistance_ohm": goal[0], "capacitance_farad": goal[1]}
        sources = {key: ids[key] for key in step.inputs if key != "goal"}
        result.append(PlanStep(ids[step.output], step.tool, args, sources))
    return Plan(result)


@dataclass(frozen=True)
class PlannedSimulation:
    """已锁定工况的内置计划。构造时不接受外部步骤。"""
    goal: Goal | tuple[float, float]
    plan: Plan = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "plan", simulation_plan(self.goal))


def plan_question(question: str) -> PlannedSimulation:
    """规则式 Planner。只解析工况和生成计划，不连接服务。"""
    if not is_simulation(question):
        raise ValueError("请指定仿真或 SPICE 任务")
    goal = parse_experiment(question)
    if isinstance(goal, str):
        raise ValueError(goal)
    return PlannedSimulation(goal)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?")
    parser.add_argument("--load", type=Path, help="读取本地 JSON 计划，仅校验与预览")
    parser.add_argument("--json", action="store_true", help="向标准输出打印规范化 JSON")
    args = parser.parse_args(argv)
    try:
        if args.load is not None:
            if args.question is not None:
                parser.error("--load 不能同时指定新问题")
            plan = Plan.from_json(args.load.read_text(encoding="utf-8-sig"))
        else:
            question = DEFAULT if args.question is None else args.question
            plan = plan_question(question).plan
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))
    if args.json:
        print(plan.to_json())
        return
    print("结构化计划 v1（已校验，未执行）")
    for node in plan.graph.order:
        step = plan.by_id[node.output]
        print(f"{step.step_id}  [{node.executor}] {step.tool} → {step.output}")
        if step.arguments:
            print("  参数", json.dumps(dict(step.arguments), ensure_ascii=False))
        for name, source in step.sources.items():
            print(f"  引用 {name} ← {source}")
        if step.depends_on:
            print("  等待", ", ".join(step.depends_on))


if __name__ == "__main__":
    main()
