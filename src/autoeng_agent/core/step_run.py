"""一次计划运行的内存状态。只把成功步骤的结果交给下游。"""

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum

from ..plan import Plan


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class StepRecord:
    status: StepStatus
    result: object = None
    reason: str = ""


class StepRun:
    """计划描述依赖，每个 StepRun 单独保存一次运行的状态和产物。"""

    def __init__(self, plan: Plan):
        self.plan = plan
        self._records = {s.step_id: StepRecord(StepStatus.PENDING) for s in plan.steps}

    def record(self, step_id):
        return deepcopy(self._records[step_id])

    def results(self):
        return {key: deepcopy(row.result) for key, row in self._records.items()
                if row.status == StepStatus.SUCCEEDED}

    @property
    def outcome(self):
        """空就绪队列也可能意味着还有正在运行的步骤。"""
        states = {row.status for row in self._records.values()}
        if states & {StepStatus.PENDING, StepStatus.RUNNING}:
            return "incomplete"
        if states == {StepStatus.SUCCEEDED}:
            return "completed"
        return "partial" if StepStatus.SUCCEEDED in states else "failed"

    def ready_steps(self):
        completed = {key for key, row in self._records.items() if row.status == StepStatus.SUCCEEDED}
        return tuple(s for s in self.plan.ready_steps(completed)
                     if self._records[s.step_id].status == StepStatus.PENDING)

    def _require(self, step_id, expected):
        row = self._records.get(step_id)
        if row is None or row.status != expected:
            raise ValueError(f"{step_id} 必须处于 {expected} 状态")

    def _require_ready(self, step_id):
        self._require(step_id, StepStatus.PENDING)
        if self.plan.by_id[step_id] not in self.ready_steps():
            raise ValueError(f"{step_id} 依赖尚未满足")

    def start(self, step_id):
        self._require_ready(step_id)
        self._records[step_id] = StepRecord(StepStatus.RUNNING)

    def succeed(self, step_id, result):
        self._require(step_id, StepStatus.RUNNING)
        self._save(step_id, result)

    def restore(self, step_id, result):
        """仅供宿主写入已重新核验的检查点产物，不模拟工具调用。"""
        self._require_ready(step_id)
        self._save(step_id, result, "restored")

    def _save(self, step_id, result, reason=""):
        if result is None:
            raise ValueError("成功步骤必须有结果")
        self._records[step_id] = StepRecord(StepStatus.SUCCEEDED, deepcopy(result), reason)

    def fail(self, step_id, reason):
        self._require(step_id, StepStatus.RUNNING)
        self._records[step_id] = StepRecord(StepStatus.FAILED, reason=reason)
        self._skip_dependents(step_id)

    def skip(self, step_id, reason):
        self._require(step_id, StepStatus.PENDING)
        self._records[step_id] = StepRecord(StepStatus.SKIPPED, reason=reason)
        self._skip_dependents(step_id)

    def _skip_dependents(self, step_id):
        # 数据引用和控制依赖都在 DAG 中。只沿后继传播，不影响独立分支。
        stack = [step_id]
        while stack:
            parent = stack.pop()
            for child in self.plan.graph.successors[parent]:
                if self._records[child].status == StepStatus.PENDING:
                    self._records[child] = StepRecord(StepStatus.SKIPPED, reason=f"blocked_by:{parent}")
                    stack.append(child)
