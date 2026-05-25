"""聊天记录全景分析工具包（方案 E）。

通过"全量离线蒸馏 + 在线按需取证"让 DeepSeek 对完整聊天历史形成全局认知，
再基于此给出有依据的建议。
"""

# LiteLLM 启动时会尝试预加载 bedrock-runtime / sagemaker-runtime 的 event-stream
# 解码器，缺 `botocore` 就发两条 WARNING。本项目不调 AWS，永远用不上；统一在包
# 入口把 LiteLLM logger 抬到 ERROR，子模块再 import litellm 时就不会刷噪音。
# 副作用：LiteLLM 内部其他 WARNING（重试、弃用提示等）也会被压；项目自己有
# tenacity 重试 + llm_calls.sqlite 结构化日志，ERROR 级别已足够定位真问题。
import logging as _logging

_logging.getLogger("LiteLLM").setLevel(_logging.ERROR)

__version__ = "0.1.0"
