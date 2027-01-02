"""从单产物步骤建立依赖图。只分析依赖，不执行任何工具。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    tool: str
    executor: str
    inputs: tuple[str, ...]
    output: str


class WorkflowDAG:
    """每个输出名标识一个节点。goal 是调用方提供的外部工况。"""

    def __init__(self, steps):
        # 先收集全部生产者，允许使用者声明在生产者前面。
        nodes = {}
        for step in steps:
            name = step.output
            if not name or name == "goal":
                raise ValueError("步骤输出不能为空或占用外部输入 goal")
            if name in nodes:
                raise ValueError(f"重复输出 {name}，无法确定生产者")
            nodes[name] = step
        if not nodes:
            raise ValueError("工作流至少需要一个步骤")

        # 边从生产者指向使用者。保留没有后继的节点。
        self.successors = {name: [] for name in nodes}
        self.indegree = {name: 0 for name in nodes}
        for name, step in nodes.items():
            if len(set(step.inputs)) != len(step.inputs):
                raise ValueError(f"{name} 含有重复输入")
            for source in step.inputs:
                if source == "goal":
                    continue
                if source not in nodes:
                    raise ValueError(f"{name} 缺少输入 {source} 的生产者")
                self.successors[source].append(name)
                self.indegree[name] += 1

        self.layers = self._topological_layers()
        self.order = tuple(nodes[name] for layer in self.layers for name in layer)

    def _topological_layers(self):
        """按层执行 Kahn 算法，使用入度副本以便之后仍能查看原图。"""
        remaining = self.indegree.copy()
        ready = [name for name, count in remaining.items() if count == 0]
        layers = []
        while ready:
            layers.append(tuple(ready))
            following = []
            for name in ready:
                for child in self.successors[name]:
                    remaining[child] -= 1
                    if remaining[child] == 0:
                        following.append(child)
            ready = following
        blocked = [name for name, count in remaining.items() if count > 0]
        if blocked:
            # 下游也可能被环阻塞，因此不能把它们全部称为环上的节点。
            raise ValueError(f"存在循环依赖，无法排序的节点有 {', '.join(blocked)}")
        return tuple(layers)

    def ready_steps(self, available):
        """返回全部输入已核验且尚无输出的步骤，校验已有产物的依赖。"""
        if "goal" not in available:
            raise ValueError("缺少外部输入 goal")
        ready = []
        for step in self.order:
            missing = [name for name in step.inputs if name not in available]
            if step.output in available:
                if missing:
                    raise ValueError(f"{step.output} 缺少前置输入 {', '.join(missing)}")
            elif not missing:
                ready.append(step)
        return tuple(ready)

    def next_step(self, available):
        ready = self.ready_steps(available)
        return ready[0] if ready else None
