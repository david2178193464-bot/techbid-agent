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
    safe = "".join(c for c in name if c.isalnum() or c in "-_ .")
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


def load_sections(pid: str) -> dict:
    """返回 {"sections": {uid: {"text","source"}}, "updated": ts}"""
    data = load_json(_sections_file(pid), None)
    if not isinstance(data, dict):
        return {"sections": {}, "updated": 0}
    if "sections" not in data:
        data = {"sections": data, "updated": 0}
    return data


def save_section(pid: str, uid: str, text: str, source: str = "") -> bool:
    """保存单个小节（线程安全，供生成线程直接调用）。"""
    with _LOCK:
        data = load_sections(pid)
        data["sections"][uid] = {"text": text, "source": source}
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
    """删除本地所有项目的分节断点缓存，返回删除的文件数。"""
    n = 0
    with _LOCK:
        for pid in list_section_projects():
            path = _path(_sections_file(pid))
            try:
                if os.path.exists(path):
                    os.remove(path)
                    n += 1
            except OSError:
                pass
    return n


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