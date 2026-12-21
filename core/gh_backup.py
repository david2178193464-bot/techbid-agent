# -*- coding: utf-8 -*-
"""可选功能：把正文断点备份到 GitHub 仓库（建议使用私有仓库）。

Streamlit Community Cloud 的容器磁盘是临时的：应用重启、休眠唤醒或代码重新部署后，
服务器上的 userdata/ 会被清空。启用本模块后：
- 每完成 1 个小节，就把当前全部断点上传到指定仓库（默认主站仓库之外的独立私有仓库）；
- 重新打开页面时，自动从该仓库恢复断点，与本地/会话内容合并（已有内容不覆盖）。
"""
import base64
import json
import time

import requests

_API = "https://api.github.com"


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _url(repo: str, path: str) -> str:
    return f"{_API}/repos/{repo.strip().strip('/')}/contents/{path.lstrip('/')}"


def fetch_sections(cfg: dict, path: str, timeout: int = 15) -> tuple:
    """从 GitHub 读取断点文件。返回 (sections dict, sha)；文件不存在返回 ({}, None)。"""
    r = requests.get(_url(cfg["repo"], path), headers=_headers(cfg["token"]),
                     params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 404:
        return {}, None
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub 读取失败 {r.status_code}：{r.text[:160]}")
    j = r.json()
    if isinstance(j, list):
        raise RuntimeError("备份路径是目录，请把路径写到具体文件")
    raw = base64.b64decode(j.get("content", "") or "", validate=False)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        obj = {}
    sec = obj.get("sections", obj) if isinstance(obj, dict) else {}
    return (sec if isinstance(sec, dict) else {}), j.get("sha")


def push_sections(cfg: dict, path: str, sections: dict, project: str = "", timeout: int = 20) -> str:
    """把当前全部断点写入 GitHub（自动获取 sha 并更新）。成功返回 commit sha。"""
    clean = {k: v for k, v in (sections or {}).items()
             if isinstance(v, dict) and str(v.get("text") or "").strip()}
    payload = {"project": project, "sections": clean, "updated": int(time.time())}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    content = base64.b64encode(data).decode("ascii")
    url = _url(cfg["repo"], path)
    headers = _headers(cfg["token"])

    sha = None
    r = requests.get(url, headers=headers, params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 200:
        sha = r.json().get("sha")
    elif r.status_code not in (404,):
        raise RuntimeError(f"GitHub 读取失败 {r.status_code}：{r.text[:160]}")

    body = {
        "message": f"chore: 同步技术标正文断点（{project or 'project'}，{len(clean)} 节）",
        "content": content,
        "branch": cfg["branch"],
    }
    if sha:
        body["sha"] = sha
    r = requests.put(url, headers=headers, json=body, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub 写入失败 {r.status_code}：{r.text[:160]}")
    try:
        return (r.json().get("commit") or {}).get("sha", "")
    except Exception:
        return ""
