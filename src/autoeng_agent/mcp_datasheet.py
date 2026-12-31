"""独立的 LM358 查表服务，只接受原题，PDF 和索引由服务端管理。"""

import argparse
import asyncio
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .config import load_settings
from .datasheet import build_cards, parse_pdf
from .exceptions import ModelError
from .faiss_index import FaissIndex
from .mcp_common import EngineeringServer
from .tools.datasheet import TOOL_NAME, lookup, parse_query


class Citation(BaseModel):
    document: str
    source: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    page: int = Field(gt=0)
    section: str
    row: int = Field(gt=0)
    bbox: list[float] = Field(min_length=4, max_length=4)


class Evidence(BaseModel):
    status: Literal["verified"]
    part: str
    symbol: str
    parameter: str
    limit: Literal["min", "typ", "max"]
    value: str  # 保留手册中的 ±、有效位等信息。
    unit: str
    temperature: str
    default_temperature: bool
    condition: str
    defaults: str
    notes: str
    citation: Citation


class NoEvidence(BaseModel):
    status: Literal["clarify", "insufficient"]
    reason: str


class LookupResult(BaseModel):
    datasheet: Evidence | NoEvidence = Field(discriminator="status")


def load_index(cache):
    pdf = cache / "lm358.pdf"
    if not pdf.is_file():
        raise FileNotFoundError("缺少 lm358.pdf，请检查服务的 --cache 目录")
    cards = build_cards(parse_pdf(pdf))
    return FaissIndex(cards, cache / "lm358-pdf.idx", settings=load_settings())


class DatasheetStore:
    def __init__(self, cache):
        self.cache = cache
        self._index = None
        self._lock = Lock()

    def search(self, question):
        query = parse_query(question)
        if isinstance(query, str):
            return LookupResult(datasheet=NoEvidence(status="clarify", reason=query))

        # 只有完整初始化成功才缓存，修复依赖后同一进程可以重试。
        try:
            with self._lock:
                if self._index is None:
                    self._index = load_index(self.cache)
            result = lookup(question, query, self._index)
        except ModelError as exc:
            raise RuntimeError("请检查本地 Ollama 服务和 Embedding 模型") from exc
        except FileNotFoundError:
            raise
        except (ValueError, OSError, RuntimeError) as exc:
            raise RuntimeError("检索失败，请检查 SLOS068AB 手册、FAISS 索引和配置") from exc
        return LookupResult(datasheet=result)


def create_server(cache: Path):
    server = EngineeringServer("AutoEng Datasheets", log_level="WARNING")
    store = DatasheetStore(cache)

    @server.tool(name=TOOL_NAME)
    async def lookup_datasheet(
        question: Annotated[str, Field(min_length=1, description="原样传递用户单参数问题，保留型号、温度和单位")],
    ) -> LookupResult:
        """查 TI LM358 系列的 VOS、GBW、SR 或 PSRR，返回核验状态与手册证据。"""
        return await asyncio.to_thread(store.search, question)

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path.cwd() / ".autoeng-cache")
    create_server(parser.parse_args().cache).run(transport="stdio")
