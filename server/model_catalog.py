"""Common model services for the translation dialog's 模型 API channel, and their live model lists.

Every service here speaks the chat-completions protocol translation_provider already uses, so a
preset only fills in the address; the request itself is unchanged. Suggested model names were
checked against each provider's documentation in December 2026; the live list (GET …/models,
with the user's own key) is the source of truth, because names change faster than releases.
"""
from __future__ import annotations

import http.client
import json
import ssl

from translation_provider import ModelConfig, ModelError, validate_config

LIST_TIMEOUT_SECONDS = 15
MAX_LIST_BYTES = 4 * 1024 * 1024
MAX_MODELS = 600

# Not text chat: left out of a fetched list so translation picks never land on them.
_NOT_CHAT = ("embed", "rerank", "tts", "whisper", "dall-e", "moderation", "transcribe", "realtime",
             "speech", "audio", "image-", "-image", "gpt-image", "imagen", "veo", "sora", "flux", "seedream",
             "seedance", "kolors", "stable-diffusion")


def _model(model_id: str, note: str) -> dict:
    return {"id": model_id, "note": note}


PROVIDERS: list[dict] = [
    # 国内
    {"id": "deepseek", "name": "DeepSeek", "region": "国内", "endpoint": "https://api.deepseek.com/v1",
     "keySite": "platform.deepseek.com", "note": "",
     "models": [_model("deepseek-v4-pro", "旗舰"), _model("deepseek-flash", "快速 · 便宜")]},
    {"id": "qwen", "name": "通义千问", "region": "国内", "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "keySite": "bailian.console.aliyun.com", "note": "API Key 需在北京地域创建。",
     "models": [_model("qwen4-max", "旗舰"), _model("qwen-plus", "均衡"), _model("qwen3.5-flash", "快速 · 便宜")]},
    {"id": "glm", "name": "智谱 GLM", "region": "国内", "endpoint": "https://open.bigmodel.cn/api/paas/v4",
     "keySite": "open.bigmodel.cn", "note": "",
     "models": [_model("glm-5.4", "旗舰"), _model("glm-5.3-flash", "快速")]},
    {"id": "kimi", "name": "Kimi", "region": "国内", "endpoint": "https://api.moonshot.cn/v1",
     "keySite": "platform.moonshot.cn", "note": "",
     "models": [_model("kimi-k3.1-pro", "旗舰"), _model("kimi-k3.1-pro-highspeed", "高速"),
                _model("kimi-k3", "上一代")]},
    {"id": "doubao", "name": "豆包", "region": "国内", "endpoint": "https://ark.cn-beijing.volces.com/api/v3",
     "keySite": "console.volcengine.com/ark", "note": "先在火山方舟控制台开通所选模型。",
     "models": [_model("doubao-seed-2-1-pro-260915", "Pro"), _model("doubao-seed-2-1-lite-260915", "Lite")]},
    {"id": "siliconflow", "name": "硅基流动", "region": "国内", "endpoint": "https://api.siliconflow.cn/v1",
     "keySite": "cloud.siliconflow.cn", "note": "汇集多家开源模型，填好密钥后获取模型列表。", "models": []},
    # 海外
    {"id": "openai", "name": "OpenAI", "region": "海外", "endpoint": "https://api.openai.com/v1",
     "keySite": "platform.openai.com", "note": "需能直连海外服务。",
     "models": [_model("gpt-6.3-astra", "旗舰"), _model("gpt-6.2-sol", "均衡"), _model("gpt-6-luna", "便宜")]},
    {"id": "claude", "name": "Claude", "region": "海外", "endpoint": "https://api.anthropic.com/v1",
     "keySite": "platform.claude.com", "note": "需能直连海外服务。",
     "models": [_model("claude-opus-5-5", "旗舰"), _model("claude-sonnet-5-5", "均衡"),
                _model("claude-haiku-5-5", "快速 · 便宜")]},
    {"id": "gemini", "name": "Gemini", "region": "海外",
     "endpoint": "https://generativelanguage.googleapis.com/v1beta/openai",
     "keySite": "aistudio.google.com", "note": "需能直连海外服务。",
     "models": [_model("gemini-3.8-flash", "均衡"), _model("gemini-3.5-flash-lite", "便宜")]},
    {"id": "openrouter", "name": "OpenRouter", "region": "海外", "endpoint": "https://openrouter.ai/api/v1",
     "keySite": "openrouter.ai", "note": "一个密钥调用多家模型，获取模型列表后选择。", "models": []},
    # 本机
    {"id": "ollama", "name": "Ollama", "region": "本机", "endpoint": "http://127.0.0.1:11434/v1",
     "keySite": "", "note": "先在本机启动 Ollama 并下载模型，无需密钥。", "models": [], "local": True},
    {"id": "lmstudio", "name": "LM Studio", "region": "本机", "endpoint": "http://127.0.0.1:1234/v1",
     "keySite": "", "note": "先在 LM Studio 里启动本地服务，无需密钥。", "models": [], "local": True},
]


def _same(a: str, b: str) -> bool:
    return a.strip().rstrip("/").lower() == b.strip().rstrip("/").lower()


def provider_for(endpoint: str) -> dict | None:
    """The preset whose address this is; None for a custom API."""
    for provider in PROVIDERS:
        if _same(provider["endpoint"], endpoint or ""):
            return provider
    return None


def public() -> list[dict]:
    return [{**p, "local": bool(p.get("local"))} for p in PROVIDERS]


def _is_chat(model_id: str) -> bool:
    lowered = model_id.lower()
    return not any(marker in lowered for marker in _NOT_CHAT)


def _ids(envelope) -> list[str]:
    """OpenAI-style {"data": [{"id"}]}; also {"models": [{"name"|"id"}]} and bare lists."""
    rows = envelope.get("data", envelope.get("models")) if isinstance(envelope, dict) else envelope
    if not isinstance(rows, list):
        raise ModelError("模型列表的格式无法识别，请从推荐里选，或直接输入模型名。")
    seen, ids = set(), []
    for row in rows:
        value = row.get("id") or row.get("name") if isinstance(row, dict) else row
        if not isinstance(value, str):
            continue
        value = value.strip().removeprefix("models/")   # Gemini lists "models/gemini-…"
        if value and len(value) <= 200 and value not in seen and _is_chat(value):
            seen.add(value)
            ids.append(value)
    return sorted(ids, key=str.casefold)[:MAX_MODELS]


def list_models(endpoint: str, api_key: str = "") -> list[str]:
    """GET <address>/models with this key: the model names the service offers this account."""
    scheme, host, port, chat_path = validate_config(ModelConfig(endpoint, "list", api_key))
    path = chat_path[: -len("/chat/completions")] + "/models"
    key = api_key.strip()
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
        if host.lower() == "api.anthropic.com":    # the native model list reads its own header
            headers["x-api-key"] = key
            headers["anthropic-version"] = "2023-06-01"
    connection_type = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    connection = connection_type(host, port=port, timeout=LIST_TIMEOUT_SECONDS)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        status = response.status
        data = response.read(MAX_LIST_BYTES + 1)
    except TimeoutError:
        raise ModelError("获取模型列表超时，请稍后重试，或直接输入模型名。") from None
    except ssl.SSLError:
        raise ModelError("模型服务的 HTTPS 证书或 TLS 连接验证失败。") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        local = scheme == "http"
        raise ModelError("连不上本机模型服务，请先启动它再获取。" if local
                         else "无法连接模型服务，请核对网络和服务地址。") from None
    finally:
        connection.close()
    if status in (401, 403):
        raise ModelError("服务拒绝了这个密钥，请核对密钥后再获取。" if key else "请先填写 API 密钥，再获取模型列表。")
    if status == 404:
        raise ModelError("这个服务不提供模型列表，请从推荐里选，或直接输入模型名。")
    if not 200 <= status < 300:
        raise ModelError(f"获取模型列表失败（HTTP {status}），可直接输入模型名。")
    if len(data) > MAX_LIST_BYTES:
        raise ModelError("模型列表过大，请直接输入模型名。")
    try:
        return _ids(json.loads(data))
    except (ValueError, RecursionError):
        raise ModelError("模型列表的格式无法识别，请从推荐里选，或直接输入模型名。") from None
