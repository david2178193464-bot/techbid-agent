# -*- coding: utf-8 -*-
"""OpenAI 兼容接口调用（火山方舟 / DeepSeek / 通义千问 / 智谱 等）。"""
import time
import requests

PROVIDERS = {
    "火山方舟（豆包）": {"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seed-2-1-lite-260915"},
    "DeepSeek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "通义千问（DashScope）": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "智谱 GLM": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-plus"},
    "自定义（OpenAI 兼容）": {"base_url": "", "model": ""},
}

# 可重试的 HTTP 状态码：限流 / 服务端临时故障 / 网关超时
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
_MAX_RETRY = 4


def _parse_err(r) -> str:
    msg = r.text[:300]
    try:
        j = r.json()
        msg = j.get("error", {}).get("message", msg) or j.get("message", msg)
    except Exception:
        pass
    return msg


def chat(base_url: str, api_key: str, model: str, messages: list, temperature: float = 0.5,
         max_tokens: int = 8192, timeout: int = 300) -> str:
    """调用 /chat/completions，返回文本内容；带 429/5xx/网络错误自动退避重试；失败抛出 RuntimeError。"""
    if not base_url or not api_key or not model:
        raise RuntimeError("请先填写 API Base URL、API Key 和模型名称")
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "max_tokens": max_tokens, "stream": False}

    last_err = ""
    for attempt in range(_MAX_RETRY + 1):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as e:
            last_err = f"网络请求失败：{e}"
            if attempt < _MAX_RETRY:
                time.sleep(min(2 ** attempt * 2, 20))
                continue
            raise RuntimeError(last_err)
        if r.status_code < 400:
            try:
                data = r.json()
                msg = data["choices"][0]["message"]
                content = msg.get("content") or ""
                if not content.strip():
                    content = (msg.get("reasoning_content") or "").strip()
                if not content.strip():
                    raise KeyError("empty content")
                return content
            except Exception as e:
                raise RuntimeError(f"接口返回格式异常：{r.text[:200]}") from e
        last_err = f"接口返回 {r.status_code}：{_parse_err(r)}"
        if r.status_code in _RETRY_STATUS and attempt < _MAX_RETRY:
            wait = min(2 ** attempt * 3, 30)
            ra = r.headers.get("Retry-After")
            if ra and str(ra).isdigit():
                wait = min(int(ra), 60)
            time.sleep(wait)
            continue
        raise RuntimeError(last_err)
    raise RuntimeError(last_err)
