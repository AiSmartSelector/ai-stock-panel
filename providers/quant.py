"""NewToken-gated access for the quant indicator workspace."""

import json
import math
import re
from collections import OrderedDict
from concurrent.futures import Future
from email.utils import parsedate_to_datetime
from functools import lru_cache
from hashlib import sha256
from threading import Lock
from time import monotonic, time
from urllib.parse import urlsplit

import requests
import urllib3

from providers.ai import AnalysisError, endpoint


NEW_TOKEN_BASE_URL = "https://newtoken.aiymt.com"
NEW_TOKEN_HOST = "newtoken.aiymt.com"
_NON_TEXT = re.compile(
    r"图片|图像|视频|音频|语音|向量|重排|音乐|seedance|seedream|happywan|"
    r"(?:^|[^a-z0-9])(?:image|video|audio|tts|asr|embedding|rerank|realtime|speech)(?:[^a-z0-9]|$)",
    re.I,
)


def auth_header(key):
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,1024}", key):
        raise AnalysisError("请填写有效的 NewToken API Key", 400)
    return "Bearer " + key


_lock = Lock()
_inflight = {}
_cooldowns = OrderedDict()


def _retry_delay(value):
    if isinstance(value, str):
        try:
            return max(1, int(value))
        except ValueError:
            try:
                return max(1, math.ceil(parsedate_to_datetime(value).timestamp() - time()))
            except (TypeError, ValueError, OverflowError):
                pass
    return 60


def _limited(delay, path):
    operation = {"/api/usage/token/": "额度查询", "/v1/models": "模型权限查询",
                 "/api/pricing": "模型广场查询"}.get(path, "请求")
    error = AnalysisError(f"NewToken {operation}受限，请在 {delay} 秒后重试", 429)
    error.retry_after = delay
    return error


def _newtoken_get(path, headers, failure):
    """Share concurrent checks only. Never reuse a previous positive balance."""
    if not headers:
        return _fetch(path, headers, failure)
    key = path, sha256(headers["Authorization"].encode()).digest()
    with _lock:
        remaining = _cooldowns.get(key, 0) - monotonic()
        if remaining > 0:
            raise _limited(math.ceil(remaining), path)
        _cooldowns.pop(key, None)
        pending = _inflight.get(key)
        if pending is None:
            future = _inflight[key] = Future()
    if pending is not None:
        return pending.result()
    try:
        payload = _fetch(path, headers, failure)
        future.set_result(payload)
        return payload
    except Exception as exc:
        if getattr(exc, "retry_after", None):
            with _lock:
                _cooldowns[key] = monotonic() + exc.retry_after
                if len(_cooldowns) > 1024:
                    _cooldowns.popitem(last=False)
        future.set_exception(exc)
        raise
    finally:
        with _lock:
            _inflight.pop(key, None)


def _fetch(path, headers, failure):
    try:
        response = requests.get(NEW_TOKEN_BASE_URL + path, headers=headers,
                                timeout=(5, 10), allow_redirects=False)
        if headers and response.status_code in (401, 403):
            raise AnalysisError("NewToken API Key 已失效或没有访问权限", response.status_code)
        if response.status_code == 429:
            raise _limited(_retry_delay(response.headers.get("Retry-After")), path)
        if response.status_code == 200:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
    except (requests.RequestException, ValueError):
        pass
    raise AnalysisError(failure, 502)


def _model_data(path, headers=None):
    failure = "暂时无法读取 NewToken 模型，请稍后重试"
    data = _newtoken_get(path, headers, failure).get("data")
    if not isinstance(data, list):
        raise AnalysisError(failure, 502)
    return data


def require_positive_balance(key):
    """Check both wallet and token on each request, independent of model caching."""
    failure = "暂时无法核实 NewToken 余额，请稍后重新检查"
    payload = _newtoken_get("/api/usage/token/", {
        "Authorization": auth_header(key), "Cache-Control": "no-cache",
    }, failure)
    usage = payload.get("data")
    if payload.get("code") is not True or not isinstance(usage, dict):
        raise AnalysisError(failure, 502)
    if "user_quota" not in usage:
        raise AnalysisError("请在 NewToken 的密钥设置中开启「允许查询用户额度」，再重新检查", 403)
    wallet = usage["user_quota"]
    balance = wallet.get("total_available") if isinstance(wallet, dict) else None
    if type(balance) is not int:
        raise AnalysisError(failure, 502)
    if balance <= 0:
        raise AnalysisError("NewToken 账户余额不足，请充值后重新检查", 402)

    # The read-only usage endpoint can also return expired or exhausted keys.
    expires = usage.get("expires_at")
    unlimited = usage.get("unlimited_quota")
    remaining = usage.get("total_available")
    if type(expires) is not int or type(unlimited) is not bool or type(remaining) is not int:
        raise AnalysisError(failure, 502)
    if expires != 0 and expires <= time():
        raise AnalysisError("NewToken API Key 已过期，请更新配置", 403)
    if not unlimited and remaining <= 0:
        raise AnalysisError("该 API Key 的额度已用完，请在 NewToken 调整额度后重新检查", 403)


@lru_cache(maxsize=1)
def _catalog(interval):
    names = set()
    for item in _model_data("/api/pricing"):
        if not isinstance(item, dict):
            continue
        name = item.get("model_name")
        types = item.get("supported_endpoint_types")
        if not isinstance(name, str) or not 1 <= len(name) <= 160 or not isinstance(types, list):
            continue
        if "openai" in types and not _NON_TEXT.search(f"{name} {item.get('tags', '')} {types}"):
            names.add(name)
    if not names:
        raise AnalysisError("模型广场暂未返回可选文本模型", 502)
    return tuple(sorted(names, key=str.casefold))


def text_models():
    return _catalog(int(monotonic() // 300))


def verify_saved(model, key):
    models = _model_data("/v1/models", {"Authorization": auth_header(key)})
    if not any(isinstance(item, dict) and item.get("id") == model for item in models):
        raise AnalysisError("该 API Key 已无法访问所选模型，请更新配置", 403)


def _completion_text(payload):
    """Extract text from Chat Completions and Responses-compatible payloads."""
    if not isinstance(payload, (dict, list)):
        return ""
    if isinstance(payload, dict) and payload.get("error"):
        return ""

    def collect(value):
        if isinstance(value, str):
            return [value] if value.strip() else []
        if isinstance(value, list):
            parts = []
            for item in value:
                parts.extend(collect(item))
            return parts
        if not isinstance(value, dict):
            return []
        parts = []
        for key in ("text", "value", "output_text", "reasoning_content"):
            if isinstance(value.get(key), str) and value[key].strip():
                parts.append(value[key])
        for key in ("content", "message", "output", "choices", "data", "result"):
            if key in value:
                parts.extend(collect(value[key]))
        return parts

    parts = collect(payload)
    return "".join(parts).strip()


def _completion_shape_is_valid(payload):
    if not isinstance(payload, dict) or payload.get("error"):
        return False
    choices = payload.get("choices")
    output = payload.get("output")
    if ((isinstance(choices, list) and bool(choices) and isinstance(choices[0], dict))
            or (isinstance(output, list) and bool(output))):
        return True
    return any(_completion_shape_is_valid(payload[key]) for key in ("data", "result")
               if isinstance(payload.get(key), dict))


def authorize(base_url: str, model: str, auth: str) -> dict[str, str]:
    """Verify a NewToken API key with a minimal Chat Completions request."""
    try:
        host = urlsplit(base_url).hostname
    except (AttributeError, ValueError):
        host = None
    if host != NEW_TOKEN_HOST:
        raise AnalysisError("量化指标必须使用 https://newtoken.aiymt.com 算力平台", 403)
    if not isinstance(model, str) or not model.strip() or len(model) > 160:
        raise AnalysisError("请填写 NewToken 模型名称", 400)
    if not isinstance(auth, str) or not auth.startswith("Bearer ") or len(auth) <= 7:
        raise AnalysisError("请填写 NewToken API Key", 401)

    pool, path = endpoint(base_url, allow_local=False)
    try:
        payload = json.dumps({
            "model": model.strip(),
            "messages": [
                {"role": "system", "content": "Reply with OK."},
                {"role": "user", "content": "quant_access_probe"},
            ],
            "temperature": 0,
            # DeepSeek reasoning models can spend a small token budget before
            # writing content. Disable thinking for the connectivity probe so
            # a valid key is not mistaken for an empty response.
            "enable_thinking": False,
            "max_tokens": 32,
        }).encode()
        with pool:
            response = pool.urlopen(
                "POST", path, body=payload,
                headers={**pool.headers, "Authorization": auth, "Content-Type": "application/json"},
                timeout=urllib3.Timeout(connect=5, read=30), redirect=False, retries=False,
            )
    except (OSError, urllib3.exceptions.HTTPError):
        raise AnalysisError("无法连接 NewToken 算力平台，请检查网络和证书", 502) from None
    if response.status in (401, 403):
        raise AnalysisError("NewToken API Key 无效或模型无权限", response.status)
    if response.status == 429:
        raise AnalysisError("NewToken 请求受限，请检查额度或稍后重试", 429)
    if response.status != 200:
        raise AnalysisError(f"NewToken 返回 HTTP {response.status}，请检查模型名称", 502)
    try:
        response_payload = json.loads(response.data)
        content = _completion_text(response_payload)
    except (ValueError, IndexError, KeyError, TypeError):
        raise AnalysisError("NewToken 未返回有效的 Chat Completions 响应", 502) from None
    if not content and not _completion_shape_is_valid(response_payload):
        raise AnalysisError("NewToken 未返回有效的算力响应", 502)
    return {"base_url": base_url.rstrip("/"), "model": model.strip()}
