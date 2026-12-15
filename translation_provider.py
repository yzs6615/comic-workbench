"""Direct transport for a chat-completions-compatible translation model."""

import http.client
import ipaddress
import json
import re
import ssl
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from emphasis import model_ranges
from font_catalog import is_allowed_font

TIMEOUT_SECONDS = 120
MAX_REPLY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)


@dataclass(frozen=True)
class ModelReply:
    texts: dict[int, str]
    input_tokens: int | None
    output_tokens: int | None
    details: dict[int, dict] = field(default_factory=dict)


class ModelError(ValueError):
    def __init__(self, message, input_tokens=None, output_tokens=None):
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


def _is_loopback(host):
    if host.lower() in {"localhost", "localhost."}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _endpoint(config):
    raw_url = config.base_url.strip()
    if not raw_url or any(c.isspace() or ord(c) < 32 or c == "\\" for c in raw_url):
        raise ModelError("请填写有效的模型 API 地址。")
    try:
        url = urlsplit(raw_url)
        host, port = url.hostname, url.port
    except ValueError:
        raise ModelError("模型 API 地址或端口无效。") from None
    if (not host or url.scheme not in {"http", "https"} or url.username is not None
            or url.password is not None or url.query or url.fragment or port == 0):
        raise ModelError("模型 API 地址需使用 HTTP 或 HTTPS；账号、密钥及查询参数须从地址中移除。")
    if url.scheme == "http" and not _is_loopback(host):
        raise ModelError("远程模型服务需要 HTTPS。本机服务可使用 http://127.0.0.1。")
    path = url.path.rstrip("/") or "/v1"
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return url.scheme, host, port, path


def _token_count(usage, name):
    value = usage.get(name) if isinstance(usage, dict) else None
    return value if type(value) is int and value >= 0 else None


def _translation_entries(content: str, ids: list[int]) -> dict[int, dict]:
    _validate_ids(ids)
    if not isinstance(content, str) or not content.strip():
        raise ModelError("模型返回了空内容，请检查所选模型是否支持文本翻译。")
    text = content.strip()
    # Many local models wrap an otherwise valid JSON object in a Markdown fence.
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].strip().lower() in {"```", "```json"} and lines[-1].strip() == "```":
        text = "\n".join(lines[1:-1])
    try:
        answer = json.loads(text)
    except (ValueError, RecursionError):
        raise ModelError("模型译文缺少有效的 JSON 格式，请用支持结构化输出的模型重试。") from None
    entries = answer.get("translations") if isinstance(answer, dict) else None
    if not isinstance(entries, list):
        raise ModelError("模型结果缺少 translations 对白列表。")
    expected_ids = set(ids)
    result = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ModelError("模型返回了无效的对白条目。")
        ident, translated = entry.get("id"), entry.get("text")
        if type(ident) is not int or ident not in expected_ids or ident in result:
            raise ModelError("模型返回了重复或意外的对白编号。")
        if not isinstance(translated, str) or not translated.strip():
            raise ModelError("模型返回了空白或无效的译文。")
        result[ident] = entry
    if result.keys() != expected_ids:
        raise ModelError("模型遗漏了部分对白，当前批次未生成完整译文。")
    return result


def decode_translations(content: str, ids: list[int]) -> dict[int, str]:
    """Read texts from an archived response, including the older id/text format."""
    return {i: row["text"].strip() for i, row in _translation_entries(content, ids).items()}


def _source_check(value) -> dict | None:
    """The optional doubt about a machine-read source line; anything malformed is dropped, not fatal."""
    if not isinstance(value, dict):
        return None
    quote, fix, reason = (value.get(key) for key in ("quote", "fix", "reason"))
    if not all(isinstance(v, str) for v in (quote, fix, reason)):
        return None
    quote, fix, reason = quote.strip(), fix.strip(), reason.strip()
    if not quote or not fix or quote == fix or len(quote) > 40 or len(fix) > 40:
        return None
    check = {"quote": quote, "fix": fix, "reason": reason[:120]}
    for key in ("quote_meaning", "fix_meaning"):        # what the stretch means as read, and as corrected
        meaning = value.get(key)
        if isinstance(meaning, str) and meaning.strip():
            check[key] = meaning.strip()[:80]
    return check


# The model's word on a pun it had to rework: a sentence or two, shown beside the translation.
PUN_NOTE_LIMIT = 400
# And the translator's note for readers, printed small outside the panel frames.
READER_NOTE_LIMIT = 120


def decode_model_reply(content: str, ids: list[int], input_tokens=None, output_tokens=None, *, language=None) -> ModelReply:
    entries = _translation_entries(content, ids)
    texts, details = {}, {}
    for ident, row in entries.items():
        speaker, listener = row.get("speaker"), row.get("listener")
        if not isinstance(speaker, str) or not isinstance(listener, str):
            raise ModelError(f"对白 {ident} 缺少有效的 speaker 或 listener。身份未知时请填空字符串。")
        lettering = row.get("lettering")
        if not isinstance(lettering, dict):
            raise ModelError(f"对白 {ident} 缺少 lettering 排字建议。")
        tone, style = lettering.get("tone"), lettering.get("style")
        weight, size = lettering.get("weight"), lettering.get("size_percent")
        if not isinstance(tone, str) or not tone.strip():
            raise ModelError(f"对白 {ident} 缺少 tone 语气说明。")
        if style not in ("dialogue", "handwritten", "serif", "display"):
            raise ModelError(f"对白 {ident} 的 style 须为 dialogue、handwritten、serif 或 display。")
        if weight not in ("normal", "bold"):
            raise ModelError(f"对白 {ident} 的 weight 须为 normal 或 bold。")
        if type(size) is not int or not 80 <= size <= 125:
            raise ModelError(f"对白 {ident} 的 size_percent 须为 80 到 125 之间的整数。")
        family, reason = lettering.get("family"), lettering.get("font_reason")
        if not isinstance(family, str) or not is_allowed_font(family, language):
            raise ModelError(f"对白 {ident} 的 family 须逐字使用本批 font_catalog 中的一项字体名称。")
        if not isinstance(reason, str) or not reason.strip():
            raise ModelError(f"对白 {ident} 缺少 font_reason 选字依据。")
        texts[ident] = row["text"].strip()
        details[ident] = {"speaker": speaker.strip(), "listener": listener.strip(),
                          "lettering": {"tone": tone.strip(), "style": style, "weight": weight, "size_percent": size,
                                        "family": family, "font_reason": reason.strip()}}
        check = _source_check(row.get("source_check"))
        if check:
            details[ident]["source_check"] = check
        for key, limit in (("pun_note", PUN_NOTE_LIMIT), ("reader_note", READER_NOTE_LIMIT)):
            note = row.get(key)
            if isinstance(note, str) and note.strip():
                details[ident][key] = note.strip()[:limit]
        if "emphasis" in lettering:
            try:
                spans = model_ranges(texts[ident], lettering["emphasis"])
            except ValueError as exc:
                raise ModelError(f"对白 {ident} 的 emphasis 无效：{exc}") from None
            details[ident]["lettering"]["emphasis"] = spans
            details[ident]["lettering"]["weight"] = "normal"
        if "emphasis_cue" in lettering or "emphasis_rank" in lettering:
            cue = lettering.get("emphasis_cue")
            rank = lettering.get("emphasis_rank")
            spans = details[ident]["lettering"].get("emphasis")
            if cue not in ("none", "correction", "contrast", "urgent") or type(rank) is not int or spans is None:
                raise ModelError(f"对白 {ident} 的强调建议需要 emphasis、有效的 emphasis_cue 和整数 emphasis_rank。")
            if cue == "none":
                if spans or rank != 0:
                    raise ModelError(f"对白 {ident} 属于普通对白，请使用空 emphasis 和 emphasis_rank=0。")
            elif len(spans) != 1 or rank < 1:
                raise ModelError(f"对白 {ident} 的局部重音需要恰好一个短词，emphasis_rank 从 1 开始。")
            details[ident]["lettering"].update(emphasis_cue=cue, emphasis_rank=rank)
    return ModelReply(texts, input_tokens, output_tokens, details)


def _http_error(status, data):
    if 300 <= status <= 399:
        return "模型服务返回了重定向，请填写服务最终的 API 地址。"
    if status in {401, 403}:
        return f"模型服务拒绝访问（HTTP {status}），请检查密钥和模型权限。"
    if status == 429:
        return "模型服务限流或额度不足（HTTP 429），请查看服务端用量或稍后重试。"
    if status == 404:
        return "找不到模型或翻译接口（HTTP 404），请核对模型名与 API 地址。"
    # Use the remote body for classification only. It can echo credentials, URLs or dialogue.
    detail = data.decode("utf-8", "replace").lower()
    if status == 413 or any(marker in detail for marker in
                            ("context_length", "context window", "context length", "too many tokens")):
        return f"输入超出模型上下文容量（HTTP {status}），请换用更长上下文的模型或调整档位。"
    if "content_filter" in detail or "content policy" in detail:
        return f"模型服务因内容限制未返回译文（HTTP {status}）。"
    return f"模型服务返回 HTTP {status}，请检查模型设置或服务状态。"


def _validate_ids(ids):
    if not ids or any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
        raise ModelError("待翻译的对白编号无效或重复。")


def validate_config(config):
    endpoint = _endpoint(config)
    if not config.model.strip():
        raise ModelError("请填写模型名称。")
    key = config.api_key.strip()
    if key and (not key.isascii() or any(ord(c) <= 32 or ord(c) >= 127 for c in key)):
        raise ModelError("模型密钥含有无效字符。")
    return endpoint


def request_chat(config: ModelConfig, messages: list[dict], on_reply=None,
                 pictures=()) -> tuple[str, int | None, int | None]:
    """Send a chat request and return the assistant content and reported token counts.

    on_reply(received, thinking): with it the reply is streamed, and it hears how many translations
    (rows carrying an "id") have arrived so far and whether the model is still only reasoning. A
    service that refuses streaming is asked again the plain way.
    pictures: (id, image data URL) pairs shown to the model after the request's text. A service that
    turns them away is asked again with the text alone, and from then on gets text only.
    """
    service = (config.base_url.strip(), config.model.strip())
    if pictures and service not in _TEXT_ONLY:
        try:
            return _request_chat(config, with_pictures(messages, pictures), on_reply, pictured=True)
        except _NoPictures:
            answer = _request_chat(config, messages, on_reply)
            _TEXT_ONLY.add(service)         # the text alone went through: the pictures were refused
            return answer
    return _request_chat(config, messages, on_reply)


def _request_chat(config, messages, on_reply, *, pictured=False):
    if on_reply is not None:
        try:
            return _request_streamed(config, messages, on_reply, pictured)
        except _NoStreaming:
            pass
    body = {"model": config.model.strip(), "messages": messages, "stream": False}
    with _connection(config, body, pictured=pictured) as response:
        data = response.read(MAX_REPLY_BYTES + 1)
        if len(data) > MAX_REPLY_BYTES:
            raise ModelError("模型响应超出单次读取上限，请减少单批译文数量。")
    return _envelope_content(data)


PICTURES_NOTE = ("下面附上部分原文所在的画面截图（橙色框标出该句原文的位置）。请据此判断这些字是对白、"
                 "内心独白、旁白、拟声拟态词，还是印在衣服、招牌、包装、屏幕上的字；看清图上与文字相关的"
                 "画面笑点和双关，再按前面的要求翻译。截图只作参考，输出格式不变。")


def with_pictures(messages: list[dict], pictures) -> list[dict]:
    """The messages with the pictures added to the last user message, each after its line's id."""
    last = max(i for i, message in enumerate(messages) if message.get("role") == "user")
    parts = [{"type": "text", "text": messages[last]["content"]}, {"type": "text", "text": PICTURES_NOTE}]
    for identifier, url in pictures:
        parts.append({"type": "text", "text": f"id {identifier} 所在的画面："})
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return [*messages[:last], {**messages[last], "content": parts}, *messages[last + 1:]]


# Services (address, model) that turned pictures away once; they get text only while the app runs.
_TEXT_ONLY: set[tuple[str, str]] = set()
# What a service that cannot take pictures answers to them (413: the pictures made it too large).
PICTURES_REFUSED = {400, 404, 413, 415, 422}


class _NoPictures(Exception):
    pass


class _NoStreaming(Exception):
    pass


# A streamed reply that the service rejects outright (no streaming, no stream_options) is retried plainly.
STREAM_REFUSED = {400, 404, 405, 415, 422}
ROW = re.compile(r'"id"\s*:')


class _connection:
    """POST one chat request; the response, or ModelError with the transport's failure in words."""

    def __init__(self, config, body, *, streaming=False, pictured=False):
        scheme, host, port, path = validate_config(config)
        key = config.api_key.strip()
        self.headers = {"Content-Type": "application/json",
                        "Accept": "text/event-stream" if streaming else "application/json"}
        if key:
            self.headers["Authorization"] = "Bearer " + key
        self.body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        connection_type = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        self.connection = connection_type(host, port=port, timeout=TIMEOUT_SECONDS)
        self.path = path
        self.streaming = streaming
        self.pictured = pictured

    def __enter__(self):
        try:
            self.connection.request("POST", self.path, body=self.body, headers=self.headers)
            response = self.connection.getresponse()
            if not 200 <= response.status < 300:
                data = response.read(65536)
                if self.streaming and response.status in STREAM_REFUSED:
                    raise _NoStreaming()
                if self.pictured and response.status in PICTURES_REFUSED:
                    raise _NoPictures()
                raise ModelError(_http_error(response.status, data))
            return response
        except BaseException as error:
            self.connection.close()
            raise _transport_error(error) from None

    def __exit__(self, kind, error, trace):
        self.connection.close()
        if error is not None and not isinstance(error, (ModelError, _NoStreaming, _NoPictures)):
            raise _transport_error(error) from None
        return False


def _transport_error(error):
    if isinstance(error, (ModelError, _NoStreaming, _NoPictures)):
        return error
    if isinstance(error, TimeoutError):
        return ModelError("等待模型响应超时。服务端可能已处理该请求，请查看任务记录后决定是否重试。")
    if isinstance(error, ssl.SSLError):
        return ModelError("模型服务的 HTTPS 证书或 TLS 连接验证失败。")
    if isinstance(error, (OSError, http.client.HTTPException, UnicodeError)):
        return ModelError("无法连接模型服务或连接中断，请核对服务地址、网络及本地模型是否已启动。")
    return error


def _request_streamed(config, messages, on_reply, pictured=False):
    body = {"model": config.model.strip(), "messages": messages, "stream": True,
            "stream_options": {"include_usage": True}}
    with _connection(config, body, streaming=True, pictured=pictured) as response:
        if "text/event-stream" not in (response.getheader("Content-Type") or "").lower():
            data = response.read(MAX_REPLY_BYTES + 1)      # answered whole after all
            if len(data) > MAX_REPLY_BYTES:
                raise ModelError("模型响应超出单次读取上限，请减少单批译文数量。")
            return _envelope_content(data)
        parts, size = [], 0
        usage = finish = refusal = None
        thinking = False
        rows, tail = 0, ""
        said = (0, False)
        on_reply(*said)
        while True:
            line = response.readline(MAX_REPLY_BYTES + 1)
            if not line:
                break
            line = line.strip()
            if not line.startswith(b"data:"):
                continue                                  # keep-alive comments and blank separators
            payload = line[5:].strip()
            if payload == b"[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except (ValueError, RecursionError):
                raise ModelError("模型服务返回的流式响应格式无效，请核对 API 地址。") from None
            if not isinstance(chunk, dict):
                continue
            if isinstance(chunk.get("error"), dict):
                raise ModelError("模型服务在生成中途报错，请稍后重试。")
            if isinstance(chunk.get("usage"), dict):
                usage = chunk["usage"]
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            if delta.get("refusal"):
                refusal = delta["refusal"]
            text = delta.get("content")
            if isinstance(text, str) and text:
                parts.append(text)
                size += len(text)
                if size > MAX_REPLY_BYTES:
                    raise ModelError("模型响应超出单次读取上限，请减少单批译文数量。")
                # Count rows as they open; a key split across two pieces is counted once.
                window = tail + text
                rows += len(ROW.findall(window)) - len(ROW.findall(tail))
                tail = window[-16:]
            elif delta.get("reasoning_content"):
                thinking = True
            state = (rows, thinking and not parts)
            if state != said:
                said = state
                on_reply(*state)
    content = "".join(parts)
    if said != (rows, False):
        on_reply(rows, False)
    return _checked_content(content, finish, refusal, usage)


def _envelope_content(data: bytes) -> tuple[str, int | None, int | None]:
    try:
        envelope = json.loads(data)
    except (ValueError, RecursionError):
        raise ModelError("模型服务返回的响应格式无效，请核对 API 地址。") from None
    if not isinstance(envelope, dict):
        raise ModelError("模型服务响应缺少有效的结果对象。")
    usage = envelope.get("usage")
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        error = ModelError("模型服务未返回可读取的译文，请核对接口的兼容性。")
        error.input_tokens = _token_count(usage, "prompt_tokens")
        error.output_tokens = _token_count(usage, "completion_tokens")
        raise error
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        error = ModelError("模型结果缺少回复内容。")
        error.input_tokens = _token_count(usage, "prompt_tokens")
        error.output_tokens = _token_count(usage, "completion_tokens")
        raise error
    return _checked_content(message.get("content"), choice.get("finish_reason"), message.get("refusal"), usage)


def _checked_content(content, finish_reason, refusal, usage) -> tuple[str, int | None, int | None]:
    input_tokens = _token_count(usage, "prompt_tokens")
    output_tokens = _token_count(usage, "completion_tokens")
    try:
        if finish_reason == "content_filter" or refusal:
            raise ModelError("模型服务拒绝翻译此批对白。")
        if finish_reason == "length":
            raise ModelError("模型译文被长度上限截断，请调整模型容量或减少本次选择的对白。")
        if not isinstance(content, str) or not content.strip():
            raise ModelError("模型未返回可读取的文本内容。")
        return content, input_tokens, output_tokens
    except ModelError as error:
        error.input_tokens = input_tokens
        error.output_tokens = output_tokens
        raise


def complete(config: ModelConfig, messages: list[dict], ids: list[int], *, language=None,
             on_reply=None, pictures=()) -> ModelReply:
    """Send one batch. Return translations only if every requested ID occurs exactly once.

    on_reply(received, thinking), pictures: see request_chat; received never counts past the batch.
    """
    _validate_ids(ids)
    heard = None if on_reply is None else (lambda received, thinking: on_reply(min(received, len(ids)), thinking))
    content, input_tokens, output_tokens = request_chat(config, messages, heard, pictures)
    try:
        return decode_model_reply(content, ids, input_tokens, output_tokens, language=language)
    except ModelError as error:
        error.input_tokens = input_tokens
        error.output_tokens = output_tokens
        raise
