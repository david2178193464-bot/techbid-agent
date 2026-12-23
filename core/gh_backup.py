# -*- coding: utf-8 -*-
"""可选功能：把正文断点临时备份到 GitHub 仓库（建议使用私有仓库）。

Streamlit Community Cloud 的容器磁盘是临时的：应用重启、休眠唤醒或代码重新部署后，
服务器上的 userdata/ 会被清空。启用本模块后：
- 每完成 1 个小节，就把当前全部断点上传到指定仓库（默认主站仓库之外的独立私有仓库）；
- 重新打开页面/切换项目时，自动读取云端最新断点并按时间戳与本地合并（云端较新则自动恢复，本地较新则保留本地并补齐缺失）；
- 分节断点只是临时缓存：完整导出技术标 Word 后自动删除对应文件，7 天前未更新的
  过期文件也会自动清理，避免多人长期使用占满仓库。
"""
import base64
import json
import re
import time

import requests

_API = "https://api.github.com"
_UNSET = object()


def _headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _friendly_error(status: int, text: str, action: str = "访问") -> str:
    """把 GitHub 原始报错翻译成可操作的中文提示（尤其 403 令牌权限问题）。"""
    raw = (text or "").strip()
    try:
        j = json.loads(raw)
        raw = str(j.get("message") or raw)
    except Exception:
        pass
    low = raw.lower()
    if status == 401 or "bad credentials" in low:
        return ("GitHub 访问失败 401：访问令牌无效或已过期。请重新生成细粒度令牌，"
                "并确认已粘贴完整（github_pat_ 开头）且未多复制空格。")
    if status == 403 and ("resource not accessible by personal access token" in low
                          or "resource not accessible by integration" in low):
        return ("GitHub 访问被拒绝 403：访问令牌权限不足（与仓库公开/私有无关）。"
                "请检查细粒度令牌：① Resource owner 为仓库所有者；② Repository access 选中 techbid-progress；"
                "③ Repository permissions → Contents 设为 Read and write；④ 若令牌已过期请重新生成。"
                "改好后点「测试云端连接」验证。")
    if status == 403:
        return ("GitHub 访问被拒绝 403：" + raw[:140] +
                "。请确认令牌未过期且对备份仓库有 Contents 读写权限（私有/公开不影响权限）。")
    if status == 404:
        return ("GitHub 未找到仓库或分支（404）：请确认仓库名为“所有者/仓库名”且拼写正确、令牌已选中该仓库；"
                "新仓库请确认分支为 main。")
    if status == 409:
        return "GitHub 写入冲突 409：云端文件刚被其他操作更新，请稍后重试一次。"
    if status == 422:
        return "GitHub 请求无效 422：" + raw[:140] + "（常见原因：分支不存在或缺少文件 sha）"
    return f"GitHub {action}失败 {status}：{raw[:160]}"


def _url(repo: str, path: str) -> str:
    return f"{_API}/repos/{repo.strip().strip('/')}/contents/{path.lstrip('/')}"


def normalize_workspace_id(workspace: str) -> str:
    """规范化云端工作区编号：仅保留小写字母、数字、短横线、下划线，最长 24 位。"""
    ws = re.sub(r"[^a-zA-Z0-9_-]", "", str(workspace or "").strip().lower())
    return ws[:24]


def section_path(workspace: str, pid: str) -> str:
    """多人隔离的云端断点路径：工作区编号 + 项目 id，每人每项目独立文件。

    特殊工作区编号 ``legacy`` 指向 v1.12 及以前的旧版共享路径，仅供升级后
    手动恢复旧断点（不自动启用，避免多人互相读到旧共享文件）。
    """
    ws = normalize_workspace_id(workspace) or "default"
    if ws == "legacy":
        return legacy_section_path(pid)
    safe_pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(pid or "project")) or "project"
    return f"progress/sections_{ws}__{safe_pid}.json"


def legacy_section_path(pid: str) -> str:
    """v1.12 及以前的共享路径（仅用于兼容清理旧缓存）。"""
    safe_pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(pid or "project")) or "project"
    return f"progress/sections_{safe_pid}.json"


def test_connection(cfg: dict, timeout: int = 20) -> str:
    """校验备份仓库、分支与令牌 Contents 读写权限；成功返回说明文字，失败抛出友好异常。"""
    repo = str(cfg.get("repo") or "").strip().strip("/")
    branch = str(cfg.get("branch") or "main").strip() or "main"
    token = str(cfg.get("token") or "").strip()
    if not repo or "/" not in repo:
        raise RuntimeError("备份仓库格式应为：所有者/仓库名（例如 david2178193464-bot/techbid-progress）")
    if not token:
        raise RuntimeError("尚未填写访问令牌")
    headers = _headers(token)

    # 1) 仓库可读（同时验证令牌是否被授权访问该仓库）
    r = requests.get(f"{_API}/repos/{repo}", headers=headers, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取仓库"))
    info = r.json() if isinstance(r.json(), dict) else {}
    visibility = "私有" if info.get("private") else "公开"

    # 2) 目标分支存在
    rb = requests.get(f"{_API}/repos/{repo}/branches/{branch}", headers=headers, timeout=timeout)
    if rb.status_code == 404:
        raise RuntimeError(f"GitHub 分支不存在（404）：仓库 {repo} 没有分支 {branch}，请填写正确的分支名（通常为 main）。")
    if rb.status_code >= 400:
        raise RuntimeError(_friendly_error(rb.status_code, rb.text, "读取分支"))

    # 3) 实际写入并删除一个测试文件（验证 Contents 写权限，不依赖猜测权限）
    test_path = "progress/.techbid_connection_test"
    url = _url(repo, test_path)
    content = base64.b64encode(f"techbid connection test {int(time.time())}".encode("utf-8")).decode("ascii")
    rg = requests.get(url, headers=headers, params={"ref": branch}, timeout=timeout)
    sha = rg.json().get("sha") if rg.status_code == 200 and isinstance(rg.json(), dict) else None
    body = {"message": "chore: 测试技术标云备份连接", "content": content, "branch": branch}
    if sha:
        body["sha"] = sha
    rp = requests.put(url, headers=headers, json=body, timeout=timeout)
    if rp.status_code >= 400:
        raise RuntimeError(_friendly_error(rp.status_code, rp.text, "写入"))
    new_sha = None
    try:
        new_sha = ((rp.json() or {}).get("content") or {}).get("sha")
    except Exception:
        pass
    if new_sha:
        try:
            requests.delete(url, headers=headers,
                            json={"message": "chore: 清理连接测试文件", "sha": new_sha, "branch": branch},
                            timeout=timeout)
        except Exception:
            pass
    return f"云端连接成功：仓库 {repo}（{visibility}）分支 {branch} 可读写，访问令牌 Contents 权限正常。"


def _fmt_ts(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts)))
    except Exception:
        return "未知时间"


def _decode_remote(r) -> tuple:
    """解析 contents 接口响应，返回 (sections dict, sha, updated 时间戳)。"""
    j = r.json() if isinstance(r.json(), dict) else {}
    raw = base64.b64decode(j.get("content", "") or "", validate=False)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        obj = {}
    sec = obj.get("sections", obj) if isinstance(obj, dict) else {}
    updated = obj.get("updated") if isinstance(obj, dict) else 0
    try:
        updated = int(updated or 0)
    except Exception:
        updated = 0
    return (sec if isinstance(sec, dict) else {}), j.get("sha"), updated


def fetch_sections_meta(cfg: dict, path: str, timeout: int = 15) -> tuple:
    """从 GitHub 读取断点文件与元信息。返回 (sections dict, sha, updated 时间戳)。

    文件不存在返回 ({}, None, 0)。
    """
    r = requests.get(_url(cfg["repo"], path), headers=_headers(cfg["token"]),
                     params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 404:
        return {}, None, 0
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取"))
    j = r.json()
    if isinstance(j, list):
        raise RuntimeError("备份路径是目录，请把路径写到具体文件")
    return _decode_remote(r)


def fetch_sections(cfg: dict, path: str, timeout: int = 15) -> tuple:
    """从 GitHub 读取断点文件。返回 (sections dict, sha)；文件不存在返回 ({}, None)。"""
    sec, sha, _updated = fetch_sections_meta(cfg, path, timeout=timeout)
    return sec, sha


_CONFLICT_MSG = (
    "云端断点版本冲突：该工作区的断点已被其他标签页或设备更新，为防旧内容覆盖新进度，本次上传已取消。"
    "请刷新页面，或点「🔄 从 GitHub 拉取断点（按时间戳取较新）」同步最新版本后再继续。")


def push_sections_meta(cfg: dict, path: str, sections: dict, project: str = "",
                       local_updated: int = None, timeout: int = 20,
                       expected_sha=_UNSET) -> dict:
    """把当前全部断点写入 GitHub，返回 {commit_sha, content_sha, updated}。

    - expected_sha 传入上次读取/写入后云端文件的 blob sha（None 表示预期云端文件尚不存在），
      写入前校验云端当前 sha 是否一致，防止本标签页/旧会话覆盖其他标签页刚写入的新内容；
      未传 expected_sha 时保持旧行为（以最新 sha 覆盖，仅做时间戳校验）。
    - local_updated 传入本地正文最近更新时间；若云端文件时间戳明显更新，拒绝旧内容覆盖。
    """
    clean = {k: v for k, v in (sections or {}).items()
             if isinstance(v, dict) and str(v.get("text") or "").strip()}
    payload = {"project": project, "sections": clean, "updated": int(time.time())}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    content = base64.b64encode(data).decode("ascii")
    url = _url(cfg["repo"], path)
    headers = _headers(cfg["token"])

    sha = None
    remote_updated = 0
    r = requests.get(url, headers=headers, params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 200:
        try:
            sha = r.json().get("sha")
            _, _, remote_updated = _decode_remote(r)
        except Exception:
            pass
    elif r.status_code not in (404,):
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取"))

    if expected_sha is not _UNSET:
        if expected_sha is None:
            if sha:
                raise RuntimeError(_CONFLICT_MSG)
        elif sha != expected_sha:
            raise RuntimeError(_CONFLICT_MSG)

    if local_updated is not None and remote_updated > int(local_updated or 0) + 1:
        raise RuntimeError(
            f"GitHub 云端已有更新版本（云端 {_fmt_ts(remote_updated)} 晚于本地 {_fmt_ts(local_updated)}），"
            "已拒绝用较旧本地内容覆盖云端。请刷新页面或点「从 GitHub 拉取断点」获取云端最新版本后再继续。")

    body = {
        "message": f"chore: 同步技术标正文断点（{project or 'project'}，{len(clean)} 节）",
        "content": content,
        "branch": cfg["branch"],
    }
    if expected_sha is not _UNSET:
        if expected_sha:
            body["sha"] = expected_sha
    elif sha:
        body["sha"] = sha
    r = requests.put(url, headers=headers, json=body, timeout=timeout)
    if r.status_code >= 400:
        if expected_sha is not _UNSET and r.status_code in (409, 422):
            raise RuntimeError(_CONFLICT_MSG)
        raise RuntimeError(_friendly_error(r.status_code, r.text, "写入"))
    try:
        resp = r.json()
    except Exception:
        resp = {}
    new_sha = ((resp.get("content") or {}).get("sha") or (expected_sha if isinstance(expected_sha, str) else sha))
    return {
        "commit_sha": (resp.get("commit") or {}).get("sha", ""),
        "content_sha": new_sha,
        "updated": payload["updated"],
    }


def push_sections(cfg: dict, path: str, sections: dict, project: str = "",
                  local_updated: int = None, timeout: int = 20,
                  expected_sha=_UNSET) -> str:
    """兼容接口：返回 commit sha（细节见 push_sections_meta）。"""
    return push_sections_meta(cfg, path, sections, project, local_updated=local_updated,
                              timeout=timeout, expected_sha=expected_sha)["commit_sha"]


def delete_sections(cfg: dict, path: str, timeout: int = 20) -> bool:
    """删除 GitHub 上的指定断点文件。文件不存在返回 False，删除成功返回 True。"""
    url = _url(cfg["repo"], path)
    headers = _headers(cfg["token"])
    r = requests.get(url, headers=headers, params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 404:
        return False
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取"))
    j = r.json()
    if isinstance(j, list):
        raise RuntimeError("备份路径是目录，无法删除")
    sha = j.get("sha")
    if not sha:
        return False
    body = {"message": "chore: 清理技术标分节断点缓存", "sha": sha, "branch": cfg["branch"]}
    r = requests.delete(url, headers=headers, json=body, timeout=timeout)
    if r.status_code == 404:
        return False
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "删除"))
    return True


def _list_section_files(cfg: dict, prefix: str = "progress", timeout: int = 15,
                        name_prefix: str = "sections_") -> list:
    """列出云端 progress 目录下的分节断点文件，返回 [{name, path, sha, url}]。"""
    r = requests.get(_url(cfg["repo"], prefix.strip("/")), headers=_headers(cfg["token"]),
                     params={"ref": cfg["branch"]}, timeout=timeout)
    if r.status_code == 404:
        return []
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取目录"))
    items = r.json()
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict) or it.get("type") != "file":
            continue
        name = str(it.get("name") or "")
        if name.startswith(name_prefix) and name.endswith(".json"):
            out.append({"name": name, "path": it.get("path") or f"{prefix.strip('/')}/{name}",
                        "sha": it.get("sha"), "url": it.get("url")})
    return out


def _delete_by_sha(cfg: dict, url: str, sha: str, message: str, timeout: int = 20) -> bool:
    body = {"message": message, "sha": sha, "branch": cfg["branch"]}
    r = requests.delete(url, headers=_headers(cfg["token"]), json=body, timeout=timeout)
    if r.status_code == 404:
        return False
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "删除"))
    return True


def cleanup_stale_sections(cfg: dict, prefix: str = "progress", max_age_days: int = 7,
                           timeout: int = 20) -> list:
    """删除超过 max_age_days 天未更新的云端分节断点，返回已删除路径列表。"""
    cutoff = time.time() - max(1, int(max_age_days)) * 86400
    deleted = []
    for it in _list_section_files(cfg, prefix, timeout=timeout):
        try:
            r = requests.get(_url(cfg["repo"], it["path"]), headers=_headers(cfg["token"]),
                             params={"ref": cfg["branch"]}, timeout=timeout)
            if r.status_code != 200:
                continue
            j = r.json()
            raw = base64.b64decode(j.get("content", "") or "", validate=False)
            obj = json.loads(raw.decode("utf-8"))
            updated = obj.get("updated") if isinstance(obj, dict) else None
            if not isinstance(updated, (int, float)) or updated >= cutoff:
                continue
            sha = j.get("sha") or it.get("sha")
            if not sha:
                continue
            if _delete_by_sha(cfg, _url(cfg["repo"], it["path"]), sha,
                              f"chore: 清理过期技术标断点（{it['name']}）", timeout=timeout):
                deleted.append(it["path"])
        except Exception:
            continue
    return deleted


def cleanup_all_sections(cfg: dict, prefix: str = "progress", timeout: int = 20,
                         workspace: str = None) -> list:
    """删除云端分节断点，返回已删除路径列表。

    传 workspace 时只清理该工作区自己的文件（多人隔离，避免误删其他编制人的缓存）；
    不传时清理全部（仅兼容旧调用/管理员使用）。
    """
    deleted = []
    name_prefix = "sections_"
    legacy_only = False
    if workspace:
        ws = normalize_workspace_id(workspace)
        if not ws:
            return []
        if ws == "legacy":
            legacy_only = True
        else:
            name_prefix = f"sections_{ws}__"
    for it in _list_section_files(cfg, prefix, timeout=timeout, name_prefix=name_prefix):
        if legacy_only and "__" in str(it.get("name") or ""):
            continue
        sha = it.get("sha")
        if not sha:
            continue
        try:
            if _delete_by_sha(cfg, _url(cfg["repo"], it["path"]), sha,
                              f"chore: 清空技术标断点缓存（{it['name']}）", timeout=timeout):
                deleted.append(it["path"])
        except Exception:
            continue
    return deleted

def fetch_generic_json(cfg: dict, path: str, timeout: int = 20) -> tuple:
    """读取备份仓库中的任意 JSON 文件（如案例库 cases/case_library.json）。

    返回 (payload_dict | None, sha | None)；文件不存在返回 (None, None)。
    """
    if not (cfg and cfg.get("repo") and cfg.get("token")):
        raise RuntimeError("未配置 GitHub 备份仓库或访问令牌")
    r = requests.get(_url(cfg["repo"], path), headers=_headers(cfg["token"]),
                     params={"ref": cfg.get("branch") or "main"}, timeout=timeout)
    if r.status_code == 404:
        return None, None
    if r.status_code >= 400:
        raise RuntimeError(_friendly_error(r.status_code, r.text, "读取"))
    j = r.json() if isinstance(r.json(), dict) else {}
    if j.get("type") == "file" and j.get("content") is not None:
        try:
            raw = base64.b64decode(j.get("content", "") or "", validate=False)
            obj = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise RuntimeError(f"云端 JSON 文件解析失败：{str(e)[:120]}")
        return (obj if isinstance(obj, dict) else None), j.get("sha")
    if isinstance(j, list):
        raise RuntimeError("云端路径是目录，请填写具体 JSON 文件路径")
    return (j if isinstance(j, dict) else None), (j.get("sha") if isinstance(j, dict) else None)


def push_generic_json(cfg: dict, path: str, payload: dict, message: str,
                      sha: str = None, timeout: int = 30) -> dict:
    """以乐观锁 sha 写入任意 JSON 文件；sha 不匹配/已被更新时抛出含“冲突”的错误。"""
    if not (cfg and cfg.get("repo") and cfg.get("token")):
        raise RuntimeError("未配置 GitHub 备份仓库或访问令牌")
    body = {
        "message": message or "chore: 更新技术标备份文件",
        "content": base64.b64encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii"),
        "branch": cfg.get("branch") or "main",
    }
    if sha:
        body["sha"] = sha
    r = requests.put(_url(cfg["repo"], path), headers=_headers(cfg["token"]), json=body, timeout=timeout)
    if r.status_code >= 400:
        if r.status_code in (409, 422):
            raise RuntimeError("云端文件版本冲突（409/422）：其他标签页或设备刚更新了该文件，请稍后重试。")
        raise RuntimeError(_friendly_error(r.status_code, r.text, "写入"))
    try:
        j = r.json()
    except Exception:
        j = {}
    return {"commit_sha": ((j.get("commit") or {}).get("sha") or ""),
            "content_sha": ((j.get("content") or {}).get("sha") or sha or "")}
