# -*- coding: utf-8 -*-
"""生成结果的持久化存储（断点续跑）。

- 默认写到项目根目录下 `userdata/`（可用环境变量 TECHBID_USER_DATA 覆盖）；
- 逐节落盘：每完成一节立即原子写入 JSON，浏览器刷新、WebSocket 断开或点击其它控件
  导致脚本中断时，已生成的小节不会丢失，再次点击生成会从剩余未生成小节继续；
- 同时保存图纸分析结果（drawings_{pid}.json）和元信息。
"""
import json
import os
import tempfile
import threading
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve_user_dir() -> str:
    """选择可写的持久化目录：环境变量 > 项目 userdata（可写时） > 系统临时目录。"""
    env = os.environ.get("TECHBID_USER_DATA")
    if env:
        return env
    for cand in (os.path.join(BASE_DIR, "userdata"),
                 os.path.join(tempfile.gettempdir(), "techbid_userdata")):
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".write_test")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return cand
        except Exception:
            continue
    return os.path.join(tempfile.gettempdir(), "techbid_userdata")


USER_DIR = _resolve_user_dir()

_LOCK = threading.RLock()


def _dir():
    os.makedirs(USER_DIR, exist_ok=True)
    return USER_DIR


def _path(name: str) -> str:
    safe = "".join(c for c in name if c.isalnum() or c in "-_.")
    return os.path.join(_dir(), safe)


def load_json(name: str, default=None):
    path = _path(name)
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name: str, obj) -> bool:
    """原子写：先写临时文件再替换，避免并发读到半个文件。"""
    path = _path(name)
    try:
        with _LOCK:
            fd, tmp = tempfile.mkstemp(dir=_dir(), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 正文小节
# --------------------------------------------------------------------------- #
def _sections_file(pid: str) -> str:
    return f"sections_{pid}.json"


def _final_file(pid: str) -> str:
    return f"final_sections_{pid}.json"


def load_final_sections(pid: str) -> dict:
    """读取“最近一次完整正文快照”（导出清理断点后仍保留，刷新页面也可恢复）。"""
    data = load_json(_final_file(pid), None)
    if not isinstance(data, dict):
        return {"sections": {}, "updated": 0}
    if "sections" not in data:
        data = {"sections": data, "updated": 0}
    return data


def save_final_sections(pid: str, sections: dict) -> bool:
    """保存最近一次正文快照（每项目单文件覆盖，不随用户数量累积，不进入 GitHub 仓库）。"""
    with _LOCK:
        clean = {k: v for k, v in (sections or {}).items()
                 if isinstance(v, dict) and str(v.get("text") or "").strip()}
        if not clean:
            return False
        data = {"sections": clean, "updated": int(time.time())}
        return save_json(_final_file(pid), data)


def clear_final_sections(pid: str) -> bool:
    with _LOCK:
        path = _path(_final_file(pid))
        try:
            if os.path.exists(path):
                os.remove(path)
            return True
        except OSError:
            return False


def load_sections(pid: str) -> dict:
    """返回 {"sections": {uid: {"text","source"}}, "updated": ts}"""
    data = load_json(_sections_file(pid), None)
    if not isinstance(data, dict):
        return {"sections": {}, "updated": 0}
    if "sections" not in data:
        data = {"sections": data, "updated": 0}
    return data


def save_section(pid: str, uid: str, text: str, source: str = "", meta: dict = None) -> bool:
    """保存单个小节（线程安全，供生成线程直接调用）。meta 可保存规范自动核验结果等附加信息。"""
    with _LOCK:
        data = load_sections(pid)
        item = {"text": text, "source": source}
        if isinstance(meta, dict):
            for k, v in meta.items():
                if k not in ("text", "source"):
                    item[k] = v
        data["sections"][uid] = item
        data["updated"] = int(time.time())
        return save_json(_sections_file(pid), data)


def save_all_sections(pid: str, sections: dict) -> bool:
    with _LOCK:
        data = {"sections": {k: v for k, v in (sections or {}).items() if isinstance(v, dict) and v.get("text")},
                "updated": int(time.time())}
        return save_json(_sections_file(pid), data)


def clear_sections(pid: str) -> bool:
    """删除指定项目的分节断点缓存文件（不存在也视为成功）。"""
    with _LOCK:
        path = _path(_sections_file(pid))
        try:
            if os.path.exists(path):
                os.remove(path)
            return True
        except OSError:
            return False


def list_section_projects() -> list:
    """列出本地已有分节断点缓存的项目 id。"""
    out = []
    try:
        for name in os.listdir(_dir()):
            if name.startswith("sections_") and name.endswith(".json"):
                out.append(name[len("sections_"):-len(".json")])
    except Exception:
        pass
    return out


def clear_all_sections() -> int:
    """删除本地所有项目的分节断点缓存与成品快照，返回删除的文件数。"""
    n = 0
    with _LOCK:
        try:
            names = os.listdir(_dir())
        except Exception:
            names = []
        for name in names:
            if (name.startswith("sections_") or name.startswith("final_sections_")) and name.endswith(".json"):
                path = _path(name)
                try:
                    if os.path.exists(path):
                        os.remove(path)
                        n += 1
                except OSError:
                    pass
    return n


def clear_workspace_data(namespace: str) -> int:
    """只清理指定工作区的本地断点/成品快照/图纸缓存，避免多人共用容器时互相误删。

    多人隔离后文件名形如 sections_{workspace}__{pid}.json、final_sections_{workspace}__{pid}.json、
    drawings_{workspace}__{pid}.json；本函数只删除带 ``{namespace}__`` 前缀的这三类文件。
    """
    safe_ns = "".join(c for c in str(namespace or "") if c.isalnum() or c in "-_")
    if not safe_ns:
        return 0
    prefixes = (f"sections_{safe_ns}__", f"final_sections_{safe_ns}__", f"drawings_{safe_ns}__", f"directions_{safe_ns}__",
                f"outline_{safe_ns}__", f"tables_{safe_ns}__", f"plandrawing_{safe_ns}__", f"hazards_ai_{safe_ns}__",
                f"direction_{safe_ns}__")
    n = 0
    with _LOCK:
        try:
            names = os.listdir(_dir())
        except Exception:
            names = []
        for name in names:
            if name.endswith(".json") and name.startswith(prefixes):
                path = _path(name)
                try:
                    if os.path.exists(path):
                        os.remove(path)
                        n += 1
                except OSError:
                    pass
    return n


def normalize_backup_sections(obj) -> tuple:
    """兼容多种 JSON 备份结构，返回 (规范化 sections 字典, 诊断说明)。

    支持：{"sections": {uid: {"text": ...}}}、{uid: {"text": ...}}、{uid: "正文"}、
    {"sections": [{"id"/"uid": ..., "text"/"content": ...}, ...]}、{"data": ...} 包装。
    """
    raw = obj
    if isinstance(raw, dict):
        if "sections" in raw:
            raw = raw.get("sections")
        elif isinstance(raw.get("data"), dict) and "sections" in raw["data"]:
            raw = raw["data"].get("sections")
        elif isinstance(raw.get("data"), dict):
            raw = raw.get("data")
    out = {}
    if isinstance(raw, dict):
        for uid, item in raw.items():
            if uid in ("project", "plan", "updated", "meta"):
                continue
            if isinstance(item, str):
                if item.strip():
                    out[str(uid)] = {"text": item.strip(), "source": "restore"}
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content") or item.get("正文") or ""
                if isinstance(text, str) and text.strip():
                    out[str(uid)] = {"text": text, "source": item.get("source", "restore")}
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            uid = item.get("id") or item.get("uid") or item.get("unit_id") or item.get("key")
            text = item.get("text") or item.get("content") or item.get("正文") or ""
            if uid and isinstance(text, str) and text.strip():
                out[str(uid)] = {"text": text, "source": item.get("source", "restore")}
    if isinstance(obj, dict):
        top_keys = list(obj.keys())
        sec_obj = obj.get("sections")
        if "sections" in obj:
            sec_desc = f"{type(sec_obj).__name__}（{len(sec_obj) if hasattr(sec_obj, '__len__') else 0} 项）"
        else:
            sec_desc = "无 sections 字段"
    else:
        top_keys, sec_desc = [type(obj).__name__], "非字典顶层"
    diag = f"顶层字段：{top_keys}；sections：{sec_desc}；解析出正文 {len(out)} 节"
    return out, diag


def merge_sections(session_sections: dict, disk_sections: dict) -> bool:
    """把磁盘上会话中没有的小节合并回 session；返回是否有变化。"""
    changed = False
    for uid, item in (disk_sections or {}).items():
        if not isinstance(item, dict) or not item.get("text"):
            continue
        cur = session_sections.get(uid) or {}
        if not cur.get("text"):
            session_sections[uid] = item
            changed = True
    return changed


# --------------------------------------------------------------------------- #
# 图纸分析结果
# --------------------------------------------------------------------------- #
def _drawings_file(pid: str) -> str:
    return f"drawings_{pid}.json"


def load_drawings(pid: str):
    data = load_json(_drawings_file(pid), None)
    return data if isinstance(data, dict) and data.get("sheets") or (isinstance(data, dict) and data.get("ai_summary")) else None


def save_drawings(pid: str, data: dict) -> bool:
    with _LOCK:
        data = dict(data or {})
        data["updated"] = int(time.time())
        return save_json(_drawings_file(pid), data)


def clear_drawings(pid: str) -> bool:
    path = _path(_drawings_file(pid))
    try:
        if os.path.exists(path):
            os.remove(path)
        return True
    except OSError:
        return False

# --------------------------------------------------------------------------- #
# 章节/小节写作方向（手动或 AI 生成，跟随工作区+项目持久化）
# --------------------------------------------------------------------------- #
def _directions_file(pid: str) -> str:
    return f"directions_{pid}.json"


def load_directions(pid: str) -> dict:
    data = load_json(_directions_file(pid), {})
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if isinstance(v, str) and v.strip():
            out[str(k)] = v.strip()
    return out


def save_directions(pid: str, data: dict) -> bool:
    clean = {str(k): str(v).strip() for k, v in (data or {}).items() if str(v).strip()}
    with _LOCK:
        return save_json(_directions_file(pid), clean)


def clear_directions(pid: str) -> bool:
    path = _path(_directions_file(pid))
    try:
        if os.path.exists(path):
            os.remove(path)
        return True
    except OSError:
        return False

# --------------------------------------------------------------------------- #
# v1.16：可编辑目录 / 资源表自定义 / 施工平面图解读 / 危大AI复核结果
# --------------------------------------------------------------------------- #
def load_outline(pid: str):
    data = load_json(f"outline_{pid}.json", None)
    return data if isinstance(data, list) and data else None


def save_outline(pid: str, outline: list) -> bool:
    with _LOCK:
        return save_json(f"outline_{pid}.json", outline or [])


def clear_outline(pid: str) -> bool:
    return _remove_file(f"outline_{pid}.json")


def load_tables(pid: str) -> dict:
    data = load_json(f"tables_{pid}.json", {})
    return data if isinstance(data, dict) else {}


def save_tables(pid: str, tables: dict) -> bool:
    with _LOCK:
        return save_json(f"tables_{pid}.json", tables or {})


def clear_tables(pid: str) -> bool:
    return _remove_file(f"tables_{pid}.json")


def load_plan_drawing(pid: str):
    data = load_json(f"plandrawing_{pid}.json", None)
    return data if isinstance(data, dict) and data else None


def save_plan_drawing(pid: str, data: dict) -> bool:
    with _LOCK:
        d = dict(data or {})
        d["updated"] = int(time.time())
        return save_json(f"plandrawing_{pid}.json", d)


def clear_plan_drawing(pid: str) -> bool:
    return _remove_file(f"plandrawing_{pid}.json")


def load_hazards_ai(pid: str):
    data = load_json(f"hazards_ai_{pid}.json", None)
    return data if isinstance(data, dict) and data.get("hazards") else None


def save_hazards_ai(pid: str, data: dict) -> bool:
    with _LOCK:
        d = dict(data or {})
        d["updated"] = int(time.time())
        return save_json(f"hazards_ai_{pid}.json", d)


def clear_hazards_ai(pid: str) -> bool:
    return _remove_file(f"hazards_ai_{pid}.json")


# --------------------------------------------------------------------------- #
# v1.17：技术标行业方向（按工作区 + 项目单独保存，互不覆盖）
# --------------------------------------------------------------------------- #
def load_direction(pid: str) -> str:
    data = load_json(f"direction_{pid}.json", {})
    if isinstance(data, dict):
        return str(data.get("direction") or "").strip()
    if isinstance(data, str):
        return data.strip()
    return ""


def save_direction(pid: str, direction: str) -> bool:
    with _LOCK:
        return save_json(f"direction_{pid}.json", {"direction": str(direction or "").strip(),
                                                    "updated": int(time.time())})


def clear_direction(pid: str) -> bool:
    return _remove_file(f"direction_{pid}.json")


def _remove_file(name: str) -> bool:
    path = _path(name)
    try:
        if os.path.exists(path):
            os.remove(path)
        return True
    except OSError:
        return False
