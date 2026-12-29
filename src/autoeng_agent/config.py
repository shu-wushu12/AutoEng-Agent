"""每次任务开始时读取配置，任务中的各轮共享同一份设置。"""

import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    model: str = "qwen3.5:4b"
    port: int = 11434
    timeout: int = 180
    max_rounds: int = 5
    max_retries: int = 2
    log_level: str = "INFO"
    embedding_model: str = "qwen3-embedding:0.6b"

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/v1/chat/completions"

    def __post_init__(self):
        if not isinstance(self.embedding_model, str) or not self.embedding_model.strip():
            raise ValueError("embedding_model 必须是非空字符串")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model 必须是非空字符串")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("port 必须是 1 到 65535 的整数")
        if type(self.timeout) is not int or self.timeout < 1:
            raise ValueError("timeout 必须是正整数（秒）")
        if type(self.max_rounds) is not int or self.max_rounds < 1:
            raise ValueError("max_rounds 必须是正整数")
        if type(self.max_retries) is not int or self.max_retries < 0:
            raise ValueError("max_retries 必须是非负整数")
        if self.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("log_level 必须是 DEBUG、INFO、WARNING、ERROR 或 CRITICAL")


def load_settings(**overrides):
    """按字段合并。只读取 AUTOENG_CONFIG 明确指定的 TOML 文件。"""
    values = {}
    path = os.getenv("AUTOENG_CONFIG")
    if path:
        try:
            with Path(path).open("rb") as stream:
                values = tomllib.load(stream)
        except (OSError, ValueError) as exc:
            raise ValueError("无法读取 AUTOENG_CONFIG，请检查路径和 TOML 格式") from exc

    names = {field.name for field in fields(Settings)}
    unknown = (values.keys() | overrides.keys()) - names
    if unknown:
        raise ValueError(f"未知配置项 {', '.join(sorted(unknown))}")

    for name in names:
        key = f"AUTOENG_{name.upper()}"
        if name in overrides:
            values[name] = overrides[name]
        elif key in os.environ:
            raw = os.environ[key].strip()
            if name in ("port", "timeout", "max_rounds", "max_retries"):
                try:
                    values[name] = int(raw)
                except ValueError as exc:
                    raise ValueError(f"{key} 必须是整数") from exc
            else:
                values[name] = raw

    if isinstance(values.get("log_level"), str):
        values["log_level"] = values["log_level"].strip().upper()
    return Settings(**values)
