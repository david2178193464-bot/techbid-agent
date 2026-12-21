# -*- coding: utf-8 -*-
"""OpenAI 兼容接口调用（火山方舟 / DeepSeek / 通义千问 / 智谱 等）。"""
import json
import requests

PROVIDERS = {
    "火山方舟（豆包）": {"base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-seed-1-6-250615"},
    "DeepSeek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "通义千问（DashScope）": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "智谱 GLM": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-plus"},
    "自定义（OpenAI 兼容）": {"base_url": "", "model": ""},
}


def chat(base_url: str, api_key: str, model: str, messages: list, temperature: float = 0.5,
         max_tokens: int = 4096, timeout: int = 300) -> str:
    """调用 /chat/completions，返回文本内容；失败时抛出 RuntimeError。"""
    if not base_url or not api_key or not model:
        raise RuntimeError("请先填写 API Base URL、API Key 和模型名称")
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "max_tokens": max_tokens, "stream": False}
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise RuntimeError(f"网络请求失败：{e}") from e
    if r.status_code >= 400:
        msg = r.text[:300]
        try:
            j = r.json()
            msg = j.get("error", {}).get("message", msg) or j.get("message", msg)
        except Exception:
            pass
        raise RuntimeError(f"接口返回 {r.status_code}：{msg}")
    try:
        data = r.json()
        return data["choices"][0]["message"]["content"] or ""
    except Exception as e:
        raise RuntimeError(f"接口返回格式异常：{r.text[:200]}") from e