# AutoEng-Agent

面向电子工程与自动化的本地优先智能体实验项目。当前原型用一个可手算的例子演示模型如何调用 Python 工具。

## 在 Windows 上运行

准备 Python 3.12 和 Ollama，启动 Ollama 后在项目根目录打开 PowerShell。首次拉取模型需要联网，运行示例无需云端 API 密钥。

```powershell
python -m venv .venv
ollama pull qwen3.5:4b
ollama list
.\.venv\Scripts\python.exe local_chat.py
.\.venv\Scripts\python.exe tool_demo.py
```

如果已创建虚拟环境并下载模型，只需运行最后两行。代码只依赖 Python 标准库。

## 如何验证工具调用

先读 [local_chat.py](local_chat.py)。它把消息列表发往本机的 `/v1/chat/completions`，返回一条助手消息。再读 [tool_demo.py](tool_demo.py)，观察终端的三段输出。

| 阶段 | 预期结果 |
| --- | --- |
| 模型请求 | `current_amps`，电压 12 V，电阻 2200 Ω |
| Python 计算结果 | 约 0.00545455 A |
| 模型回答 | 约 5.45 mA，措辞和保留位数可能变化 |

模型只看到工具说明。程序检查函数名，把 JSON 参数交给本地函数，再用 `tool_call_id` 将计算结果与请求配对。第二次请求带上完整对话，模型据此组织答案。

当前示例只处理一次工具调用。模型可能提取错误参数或换算错误，请核对三段输出。练习时可把问题改为 3.3 V 和 330 Ω，先手算再运行。

[开发记录](PROGRESS.md) · [MIT 许可证](LICENSE)
