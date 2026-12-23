# -*- coding: utf-8 -*-
"""OpenAI 兼容接口调用（火山方舟 / DeepSeek / 通义千问 / 智谱 等）。"""
import time
import requests

# 写作风格（用普通人看得懂的选项代替“生成温度”术语）
WRITING_STYLE_TEMPS = {
    "稳重严谨（推荐）": 0.05,
    "均衡自然": 0.35,
    "灵活发散": 0.75,
}


def style_temperature(style: str = None, fallback: float = 0.05) -> float:
    """把界面上的写作风格选项转换为模型温度值。"""
    return float(WRITING_STYLE_TEMPS.get(style, fallback))


PROVIDERS = {
    "火山方舟（豆包）": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-seed-2-1-lite-260915",
        "fast_model": "doubao-seed-2-0-mini-260428",
    },
    "DeepSeek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "fast_model": ""},
    "通义千问（DashScope）": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "fast_model": ""},
    "智谱 GLM": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-plus", "fast_model": ""},
    "自定义（OpenAI 兼容）": {"base_url": "", "model": "", "fast_model": ""},
}

# 火山方舟公开在线推理单价（元 / 百万 token，输入非音频 / 输出，按输入长度 <=32K 档估算）
PRICE_TABLE = [
    ("doubao-seed-2-1-pro", 6.00, 30.00),
    ("doubao-seed-2-1-turbo", 3.00, 15.00),
    ("doubao-seed-2-1-lite", 0.80, 2.70),
    ("doubao-seed-2-0-mini", 0.10, 1.00),
    ("doubao-seed-2-0-lite", 0.30, 1.80),
    ("doubao-seed-2-0-pro", 1.60, 8.00),
]


def get_price(model: str):
    """按模型名称子串匹配估算单价，返回 (输入单价, 输出单价) 元/百万 token；未知返回 None。"""
    m = (model or "").lower()
    for key, pin, pout in PRICE_TABLE:
        if key in m:
            return pin, pout
    return None


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int):
    """估算单次/累计调用费用（元）；未知模型返回 None。"""
    price = get_price(model)
    if not price:
        return None
    pin, pout = price
    return (int(prompt_tokens or 0) * pin + int(completion_tokens or 0) * pout) / 1_000_000.0

# 可重试的 HTTP 状态码：限流 / 服务端临时故障 / 网关超时
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
_MAX_RETRY = 2


def _parse_err(r) -> str:
    msg = r.text[:300]
    try:
        j = r.json()
        msg = j.get("error", {}).get("message", msg) or j.get("message", msg)
    except Exception:
        pass
    return msg


def chat(base_url: str, api_key: str, model: str, messages: list, temperature: float = 0.5,
         max_tokens: int = 8192, timeout: int = 120, usage_out: dict = None) -> str:
    """调用 /chat/completions，返回文本内容；带 429/5xx/网络错误自动退避重试；失败抛出 RuntimeError。
    usage_out 传入 dict 时，会把接口返回的 token 用量写回其中（用于费用统计）。
    """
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
                if usage_out is not None:
                    u = data.get("usage") or {}
                    usage_out.update({
                        "prompt_tokens": int(u.get("prompt_tokens") or 0),
                        "completion_tokens": int(u.get("completion_tokens") or 0),
                        "total_tokens": int(u.get("total_tokens") or 0),
                    })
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