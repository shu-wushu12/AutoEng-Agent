"""无需联网或厂商文件。用可控候选记录验证 MCP 证据和资源生命周期。"""

import asyncio
import json
from unittest.mock import Mock, patch

import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import ValidationError

from autoeng_agent.exceptions import AutoEngError, ModelConnectionError, ToolExecutionError
from autoeng_agent.mcp_client import connect_mcp
from autoeng_agent.mcp_datasheet import DatasheetStore, LookupResult, create_server
from autoeng_agent.tools.datasheet import TOOL_NAME, datasheet_registry
from examples.mcp.datasheet_demo import choose, parameters

QUESTION = "LM358B 的最大输入失调电压是多少 mV？"


@pytest.fixture
def index():
    row = dict(part="LM358B", symbol="VOS", parameter="输入失调电压", unit="mV", max="±3.0",
               min=None, typ="±0.3", temperature="TA = 25°C", condition="", defaults="25°C",
               notes="", document="SLOS068AB", source="local", page=6, section="5.5",
               row=3, sha256="a"*64, bbox=[1, 2, 3, 4])
    chunk = {"text": "VOS", "metadata": row}
    fake = Mock(cards=[dict(part="LM358B", source="local", chunks=[chunk])])
    fake.search.return_value = [dict(chunk, part="LM358B", source="local")]
    return fake


def test_mcp_parity_and_reuse(tmp_path, index):
    async def exercise():
        async with create_connected_server_and_client_session(create_server(tmp_path)) as session:
            tool, = (await session.list_tools()).tools
            assert tool.name == TOOL_NAME and tool.inputSchema["required"] == ["question"]
            assert tool.inputSchema["additionalProperties"] is False
            assert "Citation" in tool.outputSchema["$defs"]
            for question, status in [(QUESTION, "verified"), (QUESTION.replace("最大", "最小"), "insufficient"),
                                     (QUESTION.replace("最大", ""), "clarify")]:
                reply = await session.call_tool(TOOL_NAME, {"question": question})
                assert not reply.isError
                data = reply.structuredContent["datasheet"]
                assert data["status"] == status
                handler = datasheet_registry(question, index)[TOOL_NAME][1]
                assert data == handler("LM358B", "VOS", "min" if status == "insufficient" else "max")
                if status == "verified":
                    assert data["value"] == "±3.0" and data["citation"]["page"] == 6
                else:
                    assert set(data) == {"status", "reason"}
            for bad in [{}, {"question": ""}, {"question": QUESTION, "cache": "untrusted"}]:
                assert (await session.call_tool(TOOL_NAME, bad)).isError

    with patch("autoeng_agent.mcp_datasheet.load_index", return_value=index) as load:
        asyncio.run(exercise())
    load.assert_called_once_with(tmp_path)


def test_failed_load_can_retry(tmp_path, index):
    store = DatasheetStore(tmp_path)
    with patch("autoeng_agent.mcp_datasheet.load_index", side_effect=[ModelConnectionError(), index]) as load:
        with pytest.raises(RuntimeError, match="Ollama"):
            store.search(QUESTION)
        assert store.search(QUESTION).datasheet.status == "verified"
        assert load.call_count == 2


def test_citation_is_mandatory(tmp_path, index):
    with patch("autoeng_agent.mcp_datasheet.load_index", return_value=index):
        data = DatasheetStore(tmp_path).search(QUESTION).model_dump()
    del data["datasheet"]["citation"]
    with pytest.raises(ValidationError):
        LookupResult.model_validate(data)


def test_missing_pdf_and_clarification_in_same_process(tmp_path):
    async def exercise():
        async with connect_mcp(parameters(tmp_path), timeout=30) as client:
            def request(question):
                return {"name": "mcp_lookup_datasheet", "arguments": json.dumps({"question": question})}

            with pytest.raises(ToolExecutionError, match="lm358.pdf"):
                await client.dispatch(request(QUESTION))
            result = await client.dispatch(request("LM358B 的 GBW 是多少？"))
            assert result["datasheet"]["status"] == "clarify"
    asyncio.run(exercise())


@pytest.mark.parametrize("changed", ["LM358 的最大输入失调电压是多少 mV？", "LM358B 典型 VOS"])
def test_model_cannot_change_conditions(changed):
    fn = {"name": "mcp_lookup_datasheet", "arguments": json.dumps({"question": changed})}
    with patch("examples.mcp.datasheet_demo.chat", return_value={"tool_calls": [{"function": fn}]}):
        with pytest.raises(AutoEngError, match="修改了原题"):
            asyncio.run(choose(QUESTION, []))
