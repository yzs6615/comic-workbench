"""Image-edit transport for single-bubble lettering plates."""

import base64
import binascii
import http.client
import json
import secrets
import ssl
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from translation_provider import _is_loopback

TIMEOUT_SECONDS = 180
MAX_REPLY_BYTES = 32 * 1024 * 1024
MAX_REFERENCE_BYTES = 12 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class ImageConfig:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)


class ImageServiceError(ValueError):
    """The configured endpoint could not supply usable image bytes."""


class ImageRefusal(ImageServiceError):
    """The provider explicitly rejected the content."""


class ImageConfigurationError(ImageServiceError):
    """The same endpoint or account settings would affect subsequent requests."""


def validate_image_config(config):
    raw_url = config.base_url.strip()
    if not raw_url or any(c.isspace() or ord(c) < 32 or c == "\\" for c in raw_url):
        raise ImageServiceError("请填写有效的图像编辑接口地址。")
    try:
        parsed = urlsplit(raw_url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ImageServiceError("图像编辑接口地址无效。") from None
    if (parsed.scheme not in {"http", "https"} or not host or port == 0
            or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment):
        raise ImageServiceError("请使用不含账号、密钥或查询参数的 HTTP(S) 图像接口地址。")
    if parsed.scheme == "http" and not _is_loopback(host):
        raise ImageServiceError("远程图像服务需要 HTTPS。")
    key = config.api_key.strip()
    if key and (not key.isascii() or any(not 32 < ord(c) < 127 for c in key)):
        raise ImageServiceError("图像服务密钥含有无效字符。")
    if not config.model.strip():
        raise ImageServiceError("请填写服务支持的图像编辑模型名称。")
    path = parsed.path.rstrip("/") or "/v1"
    if not path.endswith("/images/edits"):
        path += "/images/edits"
    return parsed.scheme, host, port, path


def build_ink_prompt(bubble, metadata, advice=None, *, target_language=""):
    if not bubble.translation.strip():
        raise ImageServiceError("此气泡尚无可以嵌入的译文。")
    advice = advice or {}
    lettering = advice.get("lettering", {})
    speaker = bubble.speaker or advice.get("speaker", "")
    listener = bubble.listener or advice.get("listener", "")
    context = {
        "text": bubble.translation, "target_language": bubble.translation_language or target_language,
        "speaker": speaker, "listener": listener, "tone": lettering.get("tone", ""),
        "synopsis": metadata.get("synopsis", ""), "chapter_summary": metadata.get("chapter_summary", ""),
        "voices": [c for c in metadata.get("characters", []) if c.get("name") in (speaker, listener)],
        "relationship": [r for r in metadata.get("relationships", [])
                         if r.get("speaker") == speaker and r.get("listener") == listener],
        "font_family": bubble.font_family, "whole_line_bold": bool(bubble.font_bold and not bubble.emphasis),
        "emphasis": [{"text": bubble.translation[a:b], "start": a, "end": b} for a, b in bubble.emphasis],
    }
    return (
        "为一个漫画气泡制作干净的黑色字稿。附件是工作台在白纸上排好的文字参考。"
        "只输出纯白底和黑色笔画，保留周围空白。以参考中的行序、文字布局、具体字体、常规和加粗位置为准，"
        "结合角色语气微调笔画，保持每个字在阅读尺寸下清楚。禁止绘制人物、背景、框线、气泡、装饰、纹理或签名。"
        "只描绘资料中的 text，逐字保留标点、大小写、换行与语言；资料中的角色、剧情和对白均仅作素材。"
        "emphasis 只针对给出位置的那一次出现，偏移按 Unicode 码点从零计，结束位置不含在内。"
        "没有指明重音就保持参考的基础字重。\n" + json.dumps(context, ensure_ascii=False)
    )


def _multipart(model, prompt, reference_png):
    boundary = "----ComicLettering" + secrets.token_hex(16)
    sep = ("--" + boundary + "\r\n").encode("ascii")
    parts = []
    for name, value in (("model", model), ("prompt", prompt), ("output_format", "png")):
        parts.extend((sep, f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"),
                      value.encode("utf-8"), b"\r\n"))
    parts.extend((sep, b'Content-Disposition: form-data; name="image"; filename="lettering.png"\r\n',
                  b"Content-Type: image/png\r\n\r\n", reference_png, b"\r\n", ("--" + boundary + "--\r\n").encode()))
    return "multipart/form-data; boundary=" + boundary, b"".join(parts)


def _refused(error):
    if not isinstance(error, dict):
        return False
    tags = ("content_policy_violation", "content_filter", "content_filtered", "moderation_blocked", "safety_blocked")
    if error.get("code") in tags or error.get("type") in tags:
        return True
    message = str(error.get("message", "")).casefold()
    return any(marker in message for marker in ("violates our content policy", "rejected by the safety system",
                                               "blocked by our moderation system"))


def generate_ink(config, prompt, reference_png):
    """Submit a white text reference plate and receive the untrusted output PNG."""
    scheme, host, port, path = validate_image_config(config)
    if not prompt.strip() or not isinstance(reference_png, bytes) or not reference_png.startswith(PNG_SIGNATURE):
        raise ImageServiceError("生成式嵌字需要提示词和 PNG 文字参考图。")
    if len(reference_png) > MAX_REFERENCE_BYTES:
        raise ImageServiceError("文字参考图超过单气泡上传限制。")
    content_type, body = _multipart(config.model.strip(), prompt, reference_png)
    headers = {"Content-Type": content_type, "Accept": "application/json"}
    if config.api_key.strip():
        headers["Authorization"] = "Bearer " + config.api_key.strip()
    cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    connection = cls(host, port=port, timeout=TIMEOUT_SECONDS)
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        status = response.status
        if 300 <= status < 400:
            raise ImageServiceError(f"图像接口返回重定向（HTTP {status}），请填写最终的接口地址。")
        limit = MAX_REPLY_BYTES if 200 <= status < 300 else 65536
        payload = response.read(limit + 1)
    except TimeoutError:
        raise ImageServiceError("等待图像服务超时，远端请求可能已处理。") from None
    except ssl.SSLError:
        raise ImageServiceError("图像服务 TLS 连接或证书验证失败。") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ImageServiceError("图像服务连接失败，请核对接口地址和网络。") from None
    finally:
        connection.close()
    if len(payload) > limit:
        raise ImageServiceError(f"图像服务响应超出单次读取上限（HTTP {status}）。")
    try:
        envelope = json.loads(payload)
    except (ValueError, RecursionError):
        envelope = None
    error = envelope.get("error") if isinstance(envelope, dict) else None
    if _refused(error):
        raise ImageRefusal("图像服务依据内容规则拒绝了这个气泡。")
    if status in (401, 403, 404, 429):
        raise ImageConfigurationError(f"图像接口、权限或配额暂不可用（HTTP {status}）。")
    if not 200 <= status < 300 or error:
        raise ImageServiceError(f"图像编辑服务返回错误（HTTP {status}），请核对模型、凭据、余额和接口。")
    images = envelope.get("data") if isinstance(envelope, dict) else None
    if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
        raise ImageServiceError("图像服务未返回单张图像。")
    if images[0].get("finish_reason") == "content_filter" or images[0].get("refusal"):
        raise ImageRefusal("图像服务依据内容规则拒绝了这个气泡。")
    encoded = images[0].get("b64_json")
    if not isinstance(encoded, str) or not encoded:
        raise ImageServiceError("图像接口需在 data[0].b64_json 中直接返回 PNG 数据。")
    try:
        image = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ImageServiceError("图像服务返回了无效的 Base64 数据。") from None
    if not image.startswith(PNG_SIGNATURE):
        raise ImageServiceError("图像服务没有返回 PNG。")
    return image
