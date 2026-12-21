# -*- coding: utf-8 -*-
"""云端 DWG 直接解析（纯 Python，Streamlit Community Cloud 可用）。

原理：自动拉取开源项目 pydwg（MIT，纯 Python 的 DWG R18/R21 解析实现，约 300KB）到
本地缓存目录 `userdata/_vendor/`，并对其打上 GBK/UTF-8 中文解码补丁，从而在云端
无需 AutoCAD / ODA 即可从 DWG 二进制中提取 TEXT / MTEXT / ATTRIB 文字对象。

支持版本：AC1018（AutoCAD 2004/2005/2006，R18）、AC1021（AutoCAD 2007，R21）。
不支持的版本（AC1015/AC1024/AC1027/AC1032 等）会抛出 UnsupportedDwgVersion，
由调用方回退为“按文件名整理图纸清单”，并提示使用本地小助手 `tools/cad_text_agent`
（借助本机 AutoCAD accoreconsole，任意版本 DWG 均可提取全文）。
"""
import logging
import os
import shutil
import sys
import tempfile
import threading
import zipfile

import requests

VERSION_LABEL = {"AC1018": "AutoCAD 2004/2005/2006 (R18)", "AC1021": "AutoCAD 2007 (R21)"}
SUPPORTED = tuple(VERSION_LABEL.keys())

VENDOR_URLS = [
    "https://codeload.github.com/mghohoo/pydwg/zip/refs/heads/master",
    "https://github.com/mghohoo/pydwg/archive/refs/heads/master.zip",
]

_PYDWG_FILES = ["__init__.py", "dwg_bit_codes.py", "dwg_common.py", "dwg_format_base.py", "dwg_format_r18.py",
                "dwg_format_r21.py", "dwg_object.py", "dwg_parser.py", "dwg_report.py",
                "dwg_section_decoder.py", "dwg_utils.py"]
_FILE_MIRRORS = ["https://cdn.jsdelivr.net/gh/mghohoo/pydwg@master/pydwg/",
                 "https://raw.githubusercontent.com/mghohoo/pydwg/master/pydwg/"]


def _download_files(dest: str) -> bool:
    """兜底：按文件从 CDN（jsDelivr / GitHub Raw）逐个下载 pydwg 源码。"""
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "pydwg"), exist_ok=True)
    for fn in _PYDWG_FILES:
        ok = False
        for base in _FILE_MIRRORS:
            try:
                r = requests.get(base + fn, timeout=30)
                if r.status_code == 200 and len(r.content) > 50:
                    with open(os.path.join(tmp, "pydwg", fn), "wb") as f:
                        f.write(r.content)
                    ok = True
                    break
            except Exception:
                continue
        if not ok:
            shutil.rmtree(tmp, ignore_errors=True)
            return False
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    return True

_LOCK = threading.RLock()
_STATE = None  # None=未初始化, True=可用, False=不可用


class UnsupportedDwgVersion(Exception):
    pass


class DwgReaderUnavailable(Exception):
    pass


def _vendor_dir() -> str:
    from core import storage
    d = os.path.join(storage.USER_DIR, "_vendor", "pydwg_pkg")
    os.makedirs(d, exist_ok=True)
    return d


def _patched_read_tv(self):
    """替换 pydwg 的 read_tv：原实现把 >=0x7F 的字节一律变成 '*'，中文全部丢失；改为按 GBK/UTF-8 解码。"""
    raw = b""
    length = self.read_bs()
    for _ in range(length):
        char = self.read_rc()
        if char == 0x00:
            continue
        raw += char.to_bytes(1, "little")
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def _download_pydwg(dest: str) -> bool:
    """下载并解压 pydwg 源码包到 dest（dest 下应有 pydwg/__init__.py）。"""
    if os.path.isfile(os.path.join(dest, "pydwg", "__init__.py")):
        return True
    for url in VENDOR_URLS:
        try:
            r = requests.get(url, timeout=60)
            if r.status_code != 200 or len(r.content) < 50000:
                continue
            zf = zipfile.ZipFile(__import__("io").BytesIO(r.content))
            names = [n for n in zf.namelist() if n.endswith("pydwg/dwg_parser.py")]
            if not names:
                continue
            prefix = names[0].split("pydwg/")[0]
            tmp = dest + ".tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            for info in zf.infolist():
                if not info.filename.startswith(prefix) or info.is_dir():
                    continue
                rel = info.filename[len(prefix):]
                if not rel:
                    continue
                target = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    f.write(zf.read(info))
            if os.path.isdir(dest):
                shutil.rmtree(dest, ignore_errors=True)
            os.replace(tmp, dest)
            return True
        except Exception:
            continue
    try:
        return _download_files(dest)
    except Exception:
        return False


def ensure_pydwg() -> bool:
    """确保 pydwg 已就绪并完成中文补丁；返回是否可用。"""
    global _STATE
    with _LOCK:
        if _STATE is not None:
            return _STATE
        try:
            dest = _vendor_dir()
            if not _download_pydwg(dest):
                _STATE = False
                return False
            if dest not in sys.path:
                sys.path.insert(0, dest)
            logging.getLogger("pydwg").setLevel(logging.CRITICAL)
            import pydwg.dwg_bit_codes as _bc  # noqa
            _bc.DWGBitCodes.read_tv = _patched_read_tv
            _STATE = True
        except Exception:
            _STATE = False
        return _STATE


def dwg_version(data: bytes) -> str:
    try:
        return data[:6].decode("ascii", "ignore")
    except Exception:
        return ""


def extract_dwg_texts(filename: str, data: bytes) -> dict:
    """从 DWG 二进制提取文字对象。返回 {"version": 版本签名, "label": 版本说明, "texts": [str,...]}。"""
    if not data or len(data) < 128:
        raise RuntimeError("文件为空或不是有效的 DWG")
    sig = dwg_version(data)
    if sig not in SUPPORTED:
        raise UnsupportedDwgVersion(
            f"{filename}：DWG 版本 {sig or '未知'}（{VERSION_LABEL.get(sig, 'AutoCAD 2010 及以上或过旧版本')}）暂不支持云端直接解析；"
            "请使用本地小助手 tools/cad_text_agent 提取文字包（任意版本），或在 CAD 中另存为 2004/2007 格式 DWG / DXF 后再上传")
    if not ensure_pydwg():
        raise DwgReaderUnavailable("云端 DWG 解析组件（pydwg）下载/加载失败，请检查服务器网络后重试")
    from pydwg.dwg_parser import DWGParser

    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".dwg", prefix="tb_dwg_")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        logging.disable(logging.CRITICAL)
        try:
            p = DWGParser(tmp)
            ok = p.parse()
            ver = p.get_version()
            fm = p.get_result() if ok else None
            if not ok or fm is None:
                raise RuntimeError(f"{filename}：DWG 解析失败（文件可能损坏或含不支持的对象），请改用本地小助手提取文字包")
            texts = []
            for o in getattr(fm, "dwg_objects", None) or []:
                if str(o.get("type")) not in ("1", "44", "2"):
                    continue
                body = o.get("body") or {}
                t = body.get("text")
                if t is None:
                    continue
                t = str(t).strip()
                if t:
                    texts.append(t)
        finally:
            logging.disable(logging.NOTSET)
        return {"version": sig, "label": VERSION_LABEL.get(sig, str(ver)), "texts": texts}
    finally:
        try:
            if tmp and os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
