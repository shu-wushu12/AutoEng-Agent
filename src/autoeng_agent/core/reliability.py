"""每题独立的时间预算、重试策略与事件日志。"""

import json
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class Policy:
    task_timeout: float = 300
    startup_timeout: float = 15
    read_retries: int = 1
    backoff: float = 0.2

    def __post_init__(self):
        for seconds in (self.task_timeout, self.startup_timeout, self.backoff):
            if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("时间参数必须是有限正数")
        if type(self.read_retries) is not int or not 0 <= self.read_retries <= 3:
            raise ValueError("只读重试次数须为 0 到 3 的整数")


class RunTrace:
    """一个实例对应一次运行。调用方只传固定事件名、标识、计数和异常类型。"""

    def __init__(self, directory=None):
        self.run_id = uuid4().hex
        self.path = Path(directory) / f"{self.run_id}.jsonl" if directory else None
        self.events = []
        self.report_verified = False
        self.project = None
        self.project_action = None
        self.project_result = None
        self.checkpoint = None
        self.flush = None
        self.sqlite_saved = False
        self.event_sink = None
        self.started = time.monotonic()

    def emit(self, event, **fields):
        row = dict(run_id=self.run_id, seq=len(self.events) + 1,
                   utc=datetime.now(timezone.utc).isoformat(),
                   elapsed_ms=round((time.monotonic() - self.started) * 1000),
                   event=event, **fields)
        self.events.append(row)
        if self.event_sink is not None:
            self.event_sink((row.copy(), self.report_verified, self.project_result))
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf8") as stream:
                    print(json.dumps(row, ensure_ascii=False), file=stream)
            except OSError:
                self.path = None
                logging.getLogger(__name__).warning("轨迹文件写入失败，继续使用内存记录")
