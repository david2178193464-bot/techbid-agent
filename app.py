# -*- coding: utf-8 -*-
"""技术标智能编制平台（Streamlit）。

功能：招标要求解析 → 工程量清单解析 → 评分权重目录/页数分配 → 正文生成（必须配置大模型接口）
→ 人材机/进度横道图/危大工程表 → 暗标合规 Word 导出 → 暗标体检。
"""
import copy
import hashlib
import html as html_lib
import io
import json
import os
import re
import secrets
import threading
import time
import uuid
import zipfile
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import pandas as pd
import streamlit as st

import core.analysis as analysis
import core.boq as boq_mod
import core.case_db as case_db
import core.checker as checker
import core.docx_export as docx_export
import core.drawings as drawings
import core.hazard_agent as hazard_agent
import core.helper_agent as helper_agent
import core.gh_backup as gh_backup
import core.kb as kb
import core.llm as llm
import core.parser as parser
import core.plan_drawing as plan_drawing
import core.pdf_check as pdf_check
import core.profiles as profiles
import core.reviewer as reviewer
import core.standards as standards
import core.storage as storage
import core.tables as tables
import core.table_import as table_import
import core.writer as writer

st.set_page_config(page_title="技术标智能编制平台", page_icon="📑", layout="wide")


def _init_workspace_id() -> str:
    """每浏览器会话独立云端工作区编号（多人同时用同一项目也不冲突）。

    首次打开自动生成 w+8 位十六进制编号并写入网址参数 ?ws=...；刷新/收藏该网址
    可自动回到同一工作区恢复断点；换设备可在左侧粘贴工作区编号切换恢复。
    """
    if st.session_state.get("ws_id"):
        return st.session_state["ws_id"]
    ws = ""
    try:
        ws = gh_backup.normalize_workspace_id(st.query_params.get("ws", ""))
    except Exception:
        pass
    if not ws:
        ws = "w" + secrets.token_hex(4)
    st.session_state["ws_id"] = ws
    try:
        if str(st.query_params.get("ws", "")) != ws:
            st.query_params["ws"] = ws
    except Exception:
        pass
    return ws


WORKSPACE_ID = _init_workspace_id()


def _gh_sha_state_key(path: str) -> str:
    return "gh_file_sha_" + re.sub(r"[^a-zA-Z0-9]", "_", str(path or ""))

# 界面视觉：参考 v1.14 原型（深海蓝渐变页头 + 浅灰底 + 白色圆角卡片 + 分段式标签）
WRITING_STYLE_TEMPS = llm.WRITING_STYLE_TEMPS
st.markdown("""
<style>
.stApp { background: #f3f5f8; }
[data-testid="stHeader"] { background: rgba(243,245,248,.86); backdrop-filter: blur(8px); }
[data-testid="stSidebar"] { background: #ffffff; border-right: 1px solid #e3e8ef; }
[data-testid="stSidebar"] > div:first-child { padding-top: 1.1rem; }
.main .block-container { padding-top: 1.35rem; padding-bottom: 4rem; max-width: 1420px; }
h1, h2, h3, h4 { color: #1d2733; letter-spacing: .2px; }
.tb-hero { background: linear-gradient(120deg, #113a5c 0%, #1769aa 62%, #2187c9 100%); border-radius: 16px; padding: 22px 26px 20px; color: #fff; margin: 0 0 16px 0; box-shadow: 0 6px 22px rgba(17,58,92,.18); }
.tb-hero-kicker { font-size: 11px; letter-spacing: 1.6px; opacity: .78; font-weight: 700; margin-bottom: 5px; }
.tb-hero h1 { margin: 0 0 5px; padding: 0; font-size: 25px; color: #fff; font-weight: 750; letter-spacing: .5px; }
.tb-hero p { margin: 0; font-size: 13px; opacity: .92; }
.tb-pill { display: inline-block; margin: 11px 7px 0 0; padding: 4px 11px; border-radius: 999px; background: rgba(255,255,255,.16); font-size: 11.5px; color: #fff; white-space: nowrap; }
.tb-wb-title { font-size: 17px; font-weight: 750; color: #1d2733; margin: 6px 0 2px; }
.tb-wb-sub { font-size: 12.5px; color: #617083; margin-bottom: 10px; }
[data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 5px; background: #e9eef4; padding: 5px; border-radius: 12px; overflow-x: auto; }
[data-testid="stTabs"] [data-baseweb="tab"] { border-radius: 9px; padding: 8px 13px; height: auto; background: transparent; color: #536273; font-weight: 600; font-size: 13px; }
[data-testid="stTabs"] [aria-selected="true"] { background: #fff !important; color: #1769aa !important; box-shadow: 0 1px 5px rgba(25,45,70,.12); }
[data-testid="stTabs"] [data-baseweb="tab-highlight"] { display: none; }
[data-testid="stExpander"] details { border: 1px solid #e3e8ef; border-radius: 12px; background: #fff; box-shadow: 0 2px 10px rgba(25,45,70,.035); }
[data-testid="stExpander"] summary { font-weight: 600; }
[data-testid="stMetric"] { background: #fff; border: 1px solid #e3e8ef; border-radius: 10px; padding: 11px 14px; box-shadow: 0 1px 6px rgba(25,45,70,.03); }
div[data-testid="stVerticalBlockBorderWrapper"] { background: #fff; border: 1px solid #e3e8ef; border-radius: 13px; box-shadow: 0 2px 12px rgba(25,45,70,.045); }
.stButton > button, .stDownloadButton > button { border-radius: 8px; border: 1px solid #b9d4ea; background: #f0f7fd; color: #115b92; font-weight: 600; }
.stButton > button:hover, .stDownloadButton > button:hover { border-color: #1769aa; color: #0d4c7e; background: #e8f3fc; }
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] { background: #1769aa; color: #fff; border-color: #1769aa; }
.stButton > button[kind="primary"]:hover, .stDownloadButton > button[kind="primary"]:hover { background: #125a94; color: #fff; }
[data-baseweb="input"] > div, [data-baseweb="textarea"] > div, [data-baseweb="select"] > div { border-radius: 8px; }
[data-testid="stFileUploaderDropzone"] { border-radius: 10px; background: #fbfcfe; border: 1px dashed #b9cee1; }
[data-testid="stDataFrame"] { border: 1px solid #e3e8ef; border-radius: 10px; overflow: hidden; background: #fff; }
[data-testid="stAlert"] { border-radius: 10px; }
[data-testid="stFileUploaderDropzoneInstructions"] > div { display: none !important; }
[data-testid="stFileUploaderDropzoneInstructions"]::after {
    content: "将文件拖拽到此处，或点击右侧“选择文件”按钮";
    font-size: 0.875rem;
    color: #4b5563;
    line-height: 1.5;
}
[data-testid="stFileUploaderDropzone"] button { font-size: 0 !important; }
[data-testid="stFileUploaderDropzone"] button p,
[data-testid="stFileUploaderDropzone"] button [data-testid="stMarkdownContainer"] { display: none !important; }
[data-testid="stFileUploaderDropzone"] button::after {
    content: "选择文件";
    font-size: 0.875rem !important;
    font-family: inherit;
    font-weight: 500;
}

/* v1.17 左侧功能栏新版视觉 */
[data-testid="stSidebar"] { background: linear-gradient(180deg, #eef6ff 0%, #f8fbff 34%, #ffffff 100%); border-right: 1px solid #d7e5f3; box-shadow: 2px 0 16px rgba(17,58,92,.05); }
[data-testid="stSidebar"] > div:first-child { padding-top: .85rem; }
.tb-side-brand { background: linear-gradient(135deg, #123f67 0%, #1769aa 65%, #2a92cf 100%); border-radius: 14px; padding: 15px 15px 13px; color: #fff; margin-bottom: 12px; box-shadow: 0 6px 18px rgba(23,105,170,.22); }
.tb-side-brand .kicker { font-size: 9.5px; letter-spacing: 1.4px; opacity: .75; font-weight: 700; }
.tb-side-brand h2 { color: #fff; font-size: 18px; margin: 3px 0 4px; font-weight: 750; letter-spacing: .3px; }
.tb-side-brand p { margin: 0; font-size: 11.5px; opacity: .9; line-height: 1.55; }
.tb-side-brand .brand-chip { display: inline-block; margin-top: 9px; padding: 3px 9px; border-radius: 999px; background: rgba(255,255,255,.18); font-size: 10.5px; color: #fff; }
.tb-side-section { font-size: 11px; font-weight: 700; color: #4a6b86; letter-spacing: .6px; margin: 2px 0 5px; }
[data-testid="stSidebar"] [data-testid="stExpander"] details { border: 1px solid #d7e5f3; border-radius: 12px; background: rgba(255,255,255,.88); box-shadow: 0 2px 9px rgba(23,105,170,.055); }
[data-testid="stSidebar"] [data-testid="stExpander"] summary { font-weight: 650; color: #1b527e; font-size: 12.8px; }
[data-testid="stSidebar"] label, [data-testid="stSidebar"] .stCaption { color: #365873; }
[data-testid="stSidebar"] input, [data-testid="stSidebar"] textarea { background: #fff !important; border-color: #c9dcec !important; }
[data-testid="stSidebar"] .stButton > button { background: linear-gradient(135deg, #1769aa, #258dcd); color: #fff; border: none; box-shadow: 0 2px 7px rgba(23,105,170,.18); }
[data-testid="stSidebar"] .stButton > button:hover { background: linear-gradient(135deg, #11578f, #1d7dbb); color: #fff; }
.tb-direction-box { background: linear-gradient(135deg, #ffffff 0%, #f3f9ff 100%); border: 1px solid #cfe2f3; border-left: 4px solid #258dcd; border-radius: 11px; padding: 10px 12px 9px; margin: 4px 0 10px; box-shadow: 0 2px 9px rgba(23,105,170,.06); }
.tb-direction-box .t { font-size: 12.5px; font-weight: 700; color: #155383; margin-bottom: 2px; }
.tb-direction-box .d { font-size: 10.8px; color: #5d788f; line-height: 1.5; }
</style>
""", unsafe_allow_html=True)

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
STATUS_ICON = {"pass": "✅ 通过", "warn": "⚠️ 警告", "fail": "❌ 不通过"}
_GH_LOCK = threading.Lock()


def cleanup_project_cache(pid_to_clear: str, cfg: dict = None, drop_session: bool = True,
                          clear_final: bool = False, workspace_id: str = None) -> dict:
    """清理指定项目的分节断点缓存（当前工作区本地 userdata + GitHub 云端）。

    默认只删分节断点（sections_{workspace}__{pid}.json），不删 final_sections 成品快照；
    clear_final=True 时连成品快照一并删除（清空项目/清空全部缓存时使用）。
    传 workspace_id 时只操作对应工作区的本地/云端文件，避免多人共用容器/仓库时互相误删。
    """
    res = {"local": False, "cloud": False, "final": False, "note": ""}
    ws = gh_backup.normalize_workspace_id(workspace_id) if workspace_id else ""
    store_pid = f"{ws}__{pid_to_clear}" if ws else pid_to_clear
    try:
        res["local"] = bool(storage.clear_sections(store_pid))
    except Exception as e:  # noqa
        res["note"] = f"本地清理失败：{e}"
    if clear_final:
        try:
            res["final"] = bool(storage.clear_final_sections(store_pid))
        except Exception as e:  # noqa
            res["note"] = (res["note"] + "；" if res["note"] else "") + f"成品快照清理失败：{e}"
    if cfg and cfg.get("on") and cfg.get("repo") and cfg.get("token"):
        try:
            with _GH_LOCK:
                cloud_path = gh_backup.section_path(ws, pid_to_clear) if ws else gh_backup.legacy_section_path(pid_to_clear)
                gh_backup.delete_sections(cfg, cloud_path)
            st.session_state.pop(_gh_sha_state_key(cloud_path), None)
            res["cloud"] = True
        except Exception as e:  # noqa
            res["note"] = (res["note"] + "；" if res["note"] else "") + f"云端清理失败：{e}"
    if drop_session:
        _secs = st.session_state.get("sections")
        if isinstance(_secs, dict):
            _secs.pop(pid_to_clear, None)
        st.session_state.pop(f"draft_sections_{pid_to_clear}", None)
        st.session_state.pop(f"export_sections_{pid_to_clear}", None)
        for _k in list(st.session_state.keys()):
            if str(_k).startswith(f"ta_{pid_to_clear}_"):
                st.session_state.pop(_k, None)
    return res


def cleanup_all_cache(cfg: dict = None, workspace_id: str = None) -> dict:
    """清理当前工作区全部项目的分节断点缓存（本地 + 云端 + 快照）。"""
    res = {"local_n": 0, "cloud_paths": [], "note": ""}
    ws = gh_backup.normalize_workspace_id(workspace_id) if workspace_id else ""
    try:
        res["local_n"] = (storage.clear_workspace_data(ws) if ws else storage.clear_all_sections())
    except Exception as e:  # noqa
        res["note"] = f"本地清理失败：{e}"
    if cfg and cfg.get("on") and cfg.get("repo") and cfg.get("token"):
        try:
            with _GH_LOCK:
                res["cloud_paths"] = gh_backup.cleanup_all_sections(cfg, workspace=ws or None)
        except Exception as e:  # noqa
            res["note"] = (res["note"] + "；" if res["note"] else "") + f"云端清理失败：{e}"
    st.session_state["sections"] = {}
    for _k in list(st.session_state.keys()):
        if str(_k).startswith(("ta_", "draft_sections_", "export_sections_", "gh_file_sha_")):
            st.session_state.pop(_k, None)
    return res


def normalize_backup_sections(obj) -> tuple:
    """兼容多种 JSON 备份结构（实现位于 core.storage，便于单元测试）。"""
    return storage.normalize_backup_sections(obj)


def section_snapshot(sections: dict) -> dict:
    """只保留有正文的小节，供会话级快照/本地成品快照使用。"""
    return {k: dict(v) for k, v in (sections or {}).items()
            if isinstance(v, dict) and str(v.get("text") or "").strip()}


def _fmt_cloud_ts(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts or 0)))
    except Exception:
        return "未知时间"


def _cloud_section_count(sec: dict) -> int:
    return sum(1 for v in (sec or {}).values()
               if isinstance(v, dict) and str(v.get("text") or "").strip())


def sync_cloud_sections(pid_key: str, sections: dict, cfg: dict, path: str,
                        store_pid: str = None) -> tuple:
    """从 GitHub 读取断点并按时间戳智能恢复（返回 (是否改动, 中文提示)）。

    规则：
    - 本地为空，或云端 updated 更新时间晚于本地（磁盘断点/成品快照取较新者）→ 用云端版本恢复覆盖；
    - 本地较新或时间相同 → 保留本地正文，只补齐本地缺失的小节，不覆盖本地已有内容；
    - 云端无文件 → 不修改，返回提示。
    恢复后会同时写入当前工作区磁盘断点、本地成品快照、会话草稿与导出快照；
    并把云端文件 blob sha 记入会话，供后续上传做乐观锁校验，防止覆盖其他标签页更新。
    """
    store_pid = store_pid or pid_key
    remote, _sha, remote_updated = gh_backup.fetch_sections_meta(cfg, path)
    _sha_key = _gh_sha_state_key(path)
    st.session_state[_sha_key] = _sha
    remote_clean = {k: dict(v) for k, v in (remote or {}).items()
                    if isinstance(v, dict) and str(v.get("text") or "").strip()}
    active_meta = storage.load_sections(store_pid)
    final_meta = storage.load_final_sections(store_pid)
    local_updated = max(int(active_meta.get("updated") or 0), int(final_meta.get("updated") or 0))
    local_n = _cloud_section_count(sections)
    if not remote_clean:
        return False, f"☁️ 已连接 GitHub 云备份（{cfg['repo']}），云端暂无该项目的断点备份，继续使用本地缓存"
    cloud_n = len(remote_clean)
    remote_updated = int(remote_updated or 0)
    if local_n == 0 or remote_updated > local_updated:
        sections.clear()
        sections.update(copy.deepcopy(remote_clean))
        storage.save_all_sections(store_pid, sections)
        storage.save_final_sections(store_pid, sections)
        _snap = copy.deepcopy(section_snapshot(sections))
        st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(_snap)
        st.session_state[f"export_sections_{pid_key}"] = copy.deepcopy(_snap)
        if local_n == 0:
            note = (f"☁️ 检测到云端历史断点：已自动从 GitHub 恢复 {cloud_n} 个小节"
                    f"（云端更新时间 {_fmt_cloud_ts(remote_updated)}），可继续生成或直接导出 Word")
        else:
            note = (f"☁️ 云端备份更新时间较新（云端 {_fmt_cloud_ts(remote_updated)}，"
                    f"本地 {_fmt_cloud_ts(local_updated)}），已自动用云端版本恢复 {cloud_n} 个小节")
        return True, note
    before = local_n
    storage.merge_sections(sections, remote_clean)
    after = _cloud_section_count(sections)
    added = max(0, after - before)
    if added > 0:
        storage.save_all_sections(store_pid, sections)
        storage.save_final_sections(store_pid, sections)
        st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(section_snapshot(sections))
        st.session_state[f"export_sections_{pid_key}"] = copy.deepcopy(section_snapshot(sections))
        note = (f"☁️ 本地版本较新（本地 {_fmt_cloud_ts(local_updated)}，"
                f"云端 {_fmt_cloud_ts(remote_updated)}），已保留本地正文并补齐云端中缺失的 {added} 个小节")
        return True, note
    return False, (f"☁️ 本地版本较新或一致（本地 {_fmt_cloud_ts(local_updated)}，"
                   f"云端 {_fmt_cloud_ts(remote_updated)}），已保留本地正文（共 {local_n} 节，云端 {cloud_n} 节已核对）")


def fmt_pages(x):
    return f"{x:g}"


def parse_duration_days(text: str, default: int = 360) -> int:
    nums = [int(n) for n in re.findall(r"(\d{2,4})\s*(?:日历天|天)", text or "")]
    return max(nums) if nums else default


def generic_schedule(days: int) -> list:
    """把 360 天的标准房建进度按总工期等比缩放。"""
    base = kb.get_project("jrxy")["schedule"]
    factor = days / 360.0
    out = []
    for s in base:
        st_ = max(1, int(round(s["start"] * factor)))
        en_ = max(st_, int(round((s["start"] + s["days"] - 1) * factor)))
        out.append({"name": s["name"], "start": st_, "days": en_ - st_ + 1})
    return out


def build_custom_project(parsed: dict, page_limit: int, rubric: list, meta: dict) -> dict:
    _proj_type = boq_mod.detect_project_type(meta)
    if _proj_type not in ("building", "epc", "other"):
        outline = profiles.default_outline(_proj_type)
    else:
        outline = profiles.default_outline("building")
    for r in rubric:
        for ch_no in str(r.get("chapters", "")).replace("，", ",").split(","):
            for ch in outline:
                if str(ch["no"]) == str(ch_no).strip():
                    ch["score"] = float(r.get("score") or ch["score"])
    days = parse_duration_days(meta.get("duration", ""), 360)
    is_open = "明标" in (meta.get("category") or "")
    return {
        "id": "custom",
        "short": meta.get("short") or "自定义项目",
        "name": meta.get("name") or "自定义项目",
        "category": meta.get("category") or "施工总承包（暗标）",
        "is_dark": not is_open,
        "page_limited": meta.get("page_limited", not is_open),
        "owner": meta.get("owner", ""),
        "agency": meta.get("agency", ""),
        "location": meta.get("location", ""),
        "scale": meta.get("scale", ""),
        "duration": meta.get("duration", ""),
        "duration_days": days,
        "quality": meta.get("quality", "合格"),
        "limit_price": meta.get("limit_price", ""),
        "scope": meta.get("scope", ""),
        "area_m2": meta.get("area_m2") or 15000,
        "buildings": meta.get("buildings") or 1,
        "bim": True,
        "page_limit": int(page_limit),
        "page_penalty": meta.get("page_penalty", ""),
        "tech_weight": meta.get("tech_weight", ""),
        "num_style": "arabic",
        "rubric": rubric,
        "mark_rubric": [],
        "dark": parser.DEFAULT_OPEN if is_open else (parsed.get("dark") or parser.DEFAULT_DARK),
        "outline": outline,
        "schedule": generic_schedule(days),
        "boq": None,
        "project_type": _proj_type,
        "source_note": "自定义项目：招标要求由上传的招标文件自动识别，评分项由用户确认/编辑。",
    }


def get_api_cfg():
    prov = st.session_state.get("prov") or next(iter(llm.PROVIDERS))
    d = llm.PROVIDERS[prov]
    return {
        "provider": prov,
        "base_url": st.session_state.get(f"base_{prov}", d["base_url"]),
        "model": st.session_state.get(f"model_{prov}", d["model"]),
        "fast_model": st.session_state.get(f"fast_model_{prov}", d.get("fast_model", "")),
        "tier_enabled": bool(st.session_state.get("tier_enabled", True)),
        "workers": int(st.session_state.get("gen_workers", 3)),
        "api_key": st.session_state.get("api_key", ""),
        "temperature": llm.style_temperature(st.session_state.get("writing_style"),
                                              float(st.session_state.get("temperature", 0.05))),
    }


def render_check_results(res: list):
    s = checker.summarize(res)
    c1, c2, c3 = st.columns(3)
    c1.metric("✅ 通过", s["pass"])
    c2.metric("⚠️ 警告", s["warn"])
    c3.metric("❌ 不通过", s["fail"])
    df = pd.DataFrame([{"检查项": r["item"], "结果": STATUS_ICON[r["status"]], "说明": r["detail"]} for r in res])
    st.dataframe(df, hide_index=True, width="stretch")
    for r in res:
        if r["samples"]:
            with st.expander(f"{STATUS_ICON[r['status']]} · {r['item']} — 问题示例"):
                for x in r["samples"]:
                    st.write("- " + x)


def render_audit_report(audit: dict, title: str = "审标与自动修正结果"):
    """显示审标前后对照、自动修正清单与仍需人工处理项。"""
    if not audit:
        return
    st.markdown(f"##### {title}")
    b, a = audit["before_summary"], audit["after_summary"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("修正前不通过", b["fail"], f"警告 {b['warn']} 项")
    c2.metric("已自动修正", audit.get("fixed_count", 0), "项规则问题")
    c3.metric("修正后不通过", a["fail"], f"警告 {a['warn']} 项")
    c4.metric("修正后通过", a["pass"], "项检查")
    if audit.get("fixed"):
        st.success(f"已按{'暗标' if audit.get('is_dark') else '明标'}规则自动修正 {len(audit['fixed'])} 项："
                   + "、".join(x["item"] for x in audit["fixed"]))
        with st.expander("查看自动修正明细（修正前问题 → 修正后结果）"):
            df_fix = pd.DataFrame([{
                "检查项": x["item"],
                "修正前问题": x["detail"],
                "修正后结果": x.get("after_detail", ""),
            } for x in audit["fixed"]])
            st.dataframe(df_fix, hide_index=True, width="stretch")
    else:
        st.info("本次审标未发现可自动修正的版式/标点类问题。")
    if audit.get("remaining"):
        st.warning("以下问题不能通过版式自动修正，需人工处理或补充正文："
                   + "；".join(f"{x['item']}（{x['detail'][:60]}）" for x in audit["remaining"]))
    st.markdown("###### 修正后复检结果")
    render_check_results(audit["after"])


def render_case_digest(case: dict):
    """展示单个已入库案例的 AI 消化结果。"""
    d = case.get("digest") or {}
    ptype = case.get("project_type") or d.get("project_type") or "other"
    st.markdown(f"#### {case.get('title', '未命名案例')}")
    try:
        _ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(case.get("updated_at") or 0)))
    except Exception:
        _ts = "—"
    st.caption(f"{case.get('case_type') or '案例资料'} ｜ {case_db.PROJECT_TYPES.get(ptype, '其他/通用')} ｜ "
               f"原文约 {int(case.get('raw_chars') or 0):,} 字 ｜ 文件：{case.get('source_files') or '—'} ｜ 更新：{_ts}")
    if d.get("parse_error"):
        st.warning("AI 返回格式未完全解析：" + str(d.get("parse_error")) + "（已保留原文摘要，可重新消化）")
    if d.get("summary"):
        st.markdown("**案例摘要**")
        st.write(d.get("summary"))
    _ct = st.tabs(["招标要求与评分", "目录结构", "高分写法", "可复用要点", "危大与特殊工艺", "平台优化建议"])
    with _ct[0]:
        reqs = d.get("tender_requirements") or []
        if reqs:
            st.markdown("**招标硬性要求**")
            for x in reqs:
                st.markdown("- " + str(x))
        else:
            st.caption("未提炼到招标硬性要求（若上传的是中标技术标，可忽略此项）。")
        scoring = d.get("scoring") or []
        if scoring:
            st.markdown("**评分办法**")
            st.dataframe(pd.DataFrame([{"评分项": x.get("item", ""), "分值": x.get("score", ""),
                                        "评分标准": x.get("criteria", "")} for x in scoring]),
                         hide_index=True, width="stretch")
    with _ct[1]:
        outline = d.get("outline") or []
        if outline:
            for ch in outline:
                secs = ch.get("sections") or []
                st.markdown(f"**{ch.get('chapter', '')}**")
                if secs:
                    st.write("；".join(str(x) for x in secs[:30]))
        else:
            st.caption("未提炼到章节目录。")
    with _ct[2]:
        hl = d.get("highlights") or []
        if hl:
            for x in hl:
                st.markdown("- " + str(x))
        else:
            st.caption("未提炼到高分写法。")
    with _ct[3]:
        pts = d.get("reusable_points") or []
        if pts:
            st.caption("这些要点已进入案例库，后续生成同类型标书正文或 AI 章节方向时会按关键词自动匹配并注入提示词。")
            st.dataframe(pd.DataFrame([{"匹配关键词": "、".join(rp.get("keywords") or []) or "（通用）",
                                        "可复用写作要点": rp.get("point", "")} for rp in pts]),
                         hide_index=True, width="stretch")
        else:
            st.caption("未提炼到可复用写作要点。")
    with _ct[4]:
        hz = d.get("hazards_special") or []
        if hz:
            for x in hz:
                st.markdown("- " + str(x))
        else:
            st.caption("未提炼到危大工程或特殊工艺。")
    with _ct[5]:
        sug = d.get("optimization_suggestions") or []
        if sug:
            for x in sug:
                st.markdown("- " + str(x))
            st.caption("说明：可复用要点已自动注入写作提示词；以上平台级优化建议会保留在案例库中供后续迭代参考。")
        else:
            st.caption("未生成平台优化建议。")
    if case.get("raw_excerpt"):
        with st.expander("查看原文节选（前 6000 字，便于核对 AI 是否提炼准确）"):
            st.text(case.get("raw_excerpt"))


def render_custom_setup():
    """自定义项目：上传招标文件并确认关键信息。"""
    st.markdown("""
<div class="tb-hero">
  <div class="tb-hero-kicker">TECHBID AGENT · 技术标智能编制</div>
  <h1>技术标智能编制平台</h1>
  <p>从招标文件、清单、施工图到合规 Word 的全流程助手：写得更全、更准、更快。</p>
  <span class="tb-pill">上传招标文件</span><span class="tb-pill">自动识别评分与页数</span><span class="tb-pill">生成完整技术标</span>
</div>
""", unsafe_allow_html=True)
    st.markdown("### 自定义项目 · 上传招标文件")
    st.caption("上传招标文件后，平台自动识别页数限制、暗标要求与项目基本信息；评分项与项目信息可在下方确认、修改。")
    up = st.file_uploader("招标文件（PDF / DOCX / TXT）", type=["pdf", "docx", "txt", "md"], key="tender_up")
    if up is not None:
        sig = f"{up.name}:{getattr(up, 'size', None) or len(up.getvalue())}"
        if st.session_state.get("tender_sig") != sig:
            try:
                text = parser.extract_text(up.name, up.getvalue(), max_pages=160)
                st.session_state["parsed"] = parser.parse_tender(text)
                st.session_state["tender_sig"] = sig
                st.success(f"已读取《{up.name}》，共 {len(text):,} 字。")
            except Exception as e:  # noqa
                st.error(f"解析失败：{e}")

    parsed = st.session_state.get("parsed") or {}
    c1, c2 = st.columns(2)
    with c1:
        meta = {
            "name": st.text_input("项目名称", value=parsed.get("name", ""), key="c_name"),
            "short": st.text_input("项目简称（用于表格/文件名）", value="", key="c_short"),
            "owner": st.text_input("招标人", value=parsed.get("owner", ""), key="c_owner"),
            "agency": st.text_input("招标代理机构", value=parsed.get("agency", ""), key="c_agency"),
            "location": st.text_input("建设地点", value=parsed.get("location", ""), key="c_loc"),
            "duration": st.text_input("计划工期", value=parsed.get("duration", ""), key="c_dur"),
            "quality": st.text_input("质量标准", value=parsed.get("quality", "合格"), key="c_qual"),
        }
    with c2:
        meta.update({
            "limit_price": st.text_input("最高投标限价", value=parsed.get("limit_price", ""), key="c_price"),
            "scope": st.text_area("承包范围", value=parsed.get("scope", ""), height=68, key="c_scope"),
            "scale": st.text_area("工程规模（层数、面积、单体组成等）", value="", height=68, key="c_scale"),
            "category": st.selectbox("承包类型", ["施工总承包（暗标）", "工程总承包EPC（暗标）", "施工总承包（明标）", "工程总承包EPC（明标）", "其他"], key="c_cat"),
        })
    c2n, c2b = st.columns(2)
    meta["area_m2"] = c2n.number_input("总建筑面积（㎡，用于资源表折算）", min_value=1000, max_value=2000000, value=15000, step=1000, key="c_area")
    meta["buildings"] = c2b.number_input("单体数量（用于塔吊/电梯数量）", min_value=1, max_value=20, value=2, key="c_bld")

    st.markdown("##### 技术标页数上限与评分项")
    c3, c4 = st.columns(2)
    page_limit = c3.number_input("技术标规划页数（暗标为页数上限；明标为建议篇幅）", min_value=20, max_value=500, value=int(parsed.get("page_limit") or 150), step=5, key="c_limit")
    c4.metric("暗标/明标识别", "识别到暗标条款" if parsed.get("has_dark") else "未识别到暗标（明标或需人工确认）")

    default_rub = pd.DataFrame(parser.default_rubric())
    default_rub["chapters"] = default_rub["chapters"].apply(
        lambda x: ",".join(str(i) for i in x) if isinstance(x, (list, tuple)) else str(x))
    edited_rub = st.data_editor(default_rub, num_rows="dynamic", width="stretch", key="c_rubric",
                                column_config={"chapters": st.column_config.TextColumn("对应章节号（逗号分隔）")})
    st.caption("评分项名称、分值、评分标准、对应章节号均可编辑；页数将按“分值权重”自动分配。")

    with st.expander("暗标/明标编制要求（自动识别的原文片段）"):
        st.text(parsed.get("dark_snippet") or "未识别到“技术暗标编制”段落。按承包类型处理：暗标按 A4、宋体四号、固定行距30磅、左对齐、首行缩进2字符、无页眉页脚页码、不设目录、不出现身份信息执行；明标按封面+目录+宋体小四+1.5倍行距+页码的通用格式执行。")

    if st.button("💾 保存为当前自定义项目", type="primary"):
        # 新建/替换自定义项目时，清理上一个自定义项目的本地与云端分节缓存
        if st.session_state.get("custom_project") is not None:
            cleanup_project_cache("custom", globals().get("gh_cfg"), drop_session=True, clear_final=True,
                                  workspace_id=WORKSPACE_ID)
            for _k in ("gen_queue_custom", "gen_target_custom", "gen_summary_custom", "gen_err_custom",
                       "docx_custom", "docx_check_custom", "dw_ai_show_custom"):
                st.session_state.pop(_k, None)
        rubric = []
        for _, row in edited_rub.iterrows():
            if not str(row.get("item", "")).strip():
                continue
            rubric.append({"no": int(row.get("no") or len(rubric) + 1), "item": str(row["item"]).strip(),
                           "score": float(row.get("score") or 0), "criteria": str(row.get("criteria") or ""),
                           "chapters": str(row.get("chapters") or len(rubric) + 1)})
        meta["tech_weight"] = ""
        meta["page_penalty"] = parsed.get("page_penalty", "")
        st.session_state["custom_project"] = build_custom_project(parsed, page_limit, rubric, meta)
        st.success("已保存。后续「目录与页数 / 正文生成 / 导出」将使用该项目信息。")
        st.rerun()


# --------------------------------------------------------------------------- #
# 侧边栏
# --------------------------------------------------------------------------- #
@st.cache_data(show_spinner=False)
def cached_parse_boq(data: bytes):
    return parser.parse_boq(data)


with st.sidebar:
    st.markdown("""
<div class="tb-side-brand">
  <div class="kicker">TECHBID AGENT · v1.17</div>
  <h2>📑 技术标智能编制平台</h2>
  <p>招标解析 · 目录配页 · 正文生成 · 行业规范核验 · 暗标合规导出</p>
  <span class="brand-chip">写得更全 · 更准 · 更快</span>
</div>
""", unsafe_allow_html=True)

    st.markdown('<div class="tb-side-section">📁 第一步：选择项目</div>', unsafe_allow_html=True)
    options = {f"{p['short']}｜{p['category']}": p["id"] for p in kb.PROJECTS}
    options["＋ 自定义项目（上传招标文件）"] = "custom"
    sel_label = st.selectbox("① 选择标的 / 项目", list(options.keys()), index=0, label_visibility="collapsed")
    pid = options[sel_label]

    # v1.17 技术标行业方向（按工作区 + 项目独立持久化；写作/目录方向/规范库全部跟随）
    _pre_pid = pid if pid != "custom" else ((st.session_state.get("custom_project") or {}).get("id") or "custom")
    _pre_store = f"{WORKSPACE_ID}__{_pre_pid}"
    _dir_key = f"industry_direction_input_{_pre_store}"
    if _dir_key not in st.session_state:
        try:
            st.session_state[_dir_key] = storage.load_direction(_pre_store) or ""
        except Exception:
            st.session_state[_dir_key] = ""
    st.markdown("""
<div class="tb-direction-box">
  <div class="t">🎯 第二步：填写技术标行业方向</div>
  <div class="d">写清楚这个标是哪个行业的，AI 会按这个方向写正文、生成章节方向；法律法规和标准规范库也会自动切换到对应行业并核验中文名称与编号。留空则按项目类型自动识别。</div>
</div>
""", unsafe_allow_html=True)
    _dir_val = st.text_input("技术标行业方向", key=_dir_key,
                             placeholder="如：水利工程 / 市政给排水 / 高标准农田",
                             label_visibility="collapsed")
    try:
        _dir_saved = storage.load_direction(_pre_store) or ""
    except Exception:
        _dir_saved = ""
    if str(_dir_val or "").strip() != _dir_saved:
        try:
            storage.save_direction(_pre_store, str(_dir_val or "").strip())
        except Exception:
            pass
    st.caption("常见方向：水利工程、房屋建筑工程、市政工程、给排水工程、高标准农田、电力工程、环境修复、园林绿化。")

    st.divider()
    with st.expander("⚙️ 大模型接口设置（生成正文必填）", expanded=False):
        prov = st.selectbox("模型服务商", list(llm.PROVIDERS.keys()), key="prov")
        d = llm.PROVIDERS[prov]
        st.text_input("接口地址", value=d["base_url"], key=f"base_{prov}")
        st.text_input("主模型名称 / 接入点编号", value=d["model"], key=f"model_{prov}")
        st.text_input("接口密钥", type="password", key="api_key",
                      help="仅保存在当前浏览器会话中，不会写入仓库或服务器。")
        st.radio("写作风格", list(WRITING_STYLE_TEMPS.keys()), key="writing_style",
                 help="用大白话选风格即可，不需要记数字：稳重严谨＝用词稳、少跑题，适合暗标和施工方案；灵活发散＝表达更多样。")
        st.caption("稳重严谨：推荐大多数技术标使用；均衡自然：兼顾稳定与变化；灵活发散：适合需要拓宽思路时。")
        tier_on_ui = st.checkbox("启用模型分层提速（同一密钥，通用章节改用轻量模型）",
                                 value=True, key="tier_enabled",
                                 help="核心方案/技术/措施类章节仍用主模型；通用管理类章节改用下面的轻量模型。"
                                      "轻量模型调用失败会自动降级主模型，不会中断生成。")
        if f"fast_model_{prov}" not in st.session_state:
            st.session_state[f"fast_model_{prov}"] = d.get("fast_model", "")
        st.text_input("轻量模型名称（通用章节用，留空或失败自动用主模型）",
                      key=f"fast_model_{prov}", disabled=not tier_on_ui,
                      placeholder="火山方舟示例：doubao-seed-2-0-mini-260428")
        st.slider("同时生成小节数（2~4 路并发，默认 3）", 2, 4, 3, 1, key="gen_workers",
                  help="并发越高越快；若遇到接口限流或超时，可调低到 2。每批会自动按小节篇幅智能控制数量。")
        st.caption("未填写接口密钥时不能生成小节正文；目录、配页、资源表、导出与体检功能不受影响。"
                   "分层调用仍使用同一个接口地址和一个密钥，不增加第二个 API。")
    with st.expander("☁️ 断点云备份（可选 · GitHub 私有仓库）", expanded=False):
        st.caption("分节断点只是临时缓存：生成时逐节上传 GitHub 以便中断续跑；完整导出 Word 成功后默认自动删除对应云端文件，"
                   "7 天前未更新的过期断点也会自动清理，不会长期占用仓库。")
        st.caption("已预置专用私有备份仓库：david2178193464-bot/techbid-progress（与主站仓库分离，不会触发重新部署）。")
        try:
            _gh_sec = dict(st.secrets.get("github", {}))
        except Exception:
            _gh_sec = {}
        if "gh_repo" not in st.session_state:
            st.session_state["gh_repo"] = _gh_sec.get("repo") or "david2178193464-bot/techbid-progress"
        if "gh_branch" not in st.session_state:
            st.session_state["gh_branch"] = _gh_sec.get("branch", "main")
        if "gh_on" not in st.session_state:
            st.session_state["gh_on"] = True
        gh_on = st.checkbox("启用云端断点备份", key="gh_on")
        gh_repo = st.text_input("备份仓库（所有者/仓库名，必须为私有仓库）", key="gh_repo",
                                placeholder="填写：你的用户名/仓库名")
        gh_branch = st.text_input("分支", key="gh_branch")
        st.text_input("访问令牌（仅存当前会话，不落盘）", type="password", key="gh_token",
                      help="细粒度访问令牌：仅授予备份私有仓库的“内容”读写权限")
        _gh_token = (st.session_state.get("gh_token") or _gh_sec.get("token", "")).strip()
        _gh_danger = (gh_repo.strip().lower().rstrip("/") == "david2178193464-bot/techbid-agent"
                      and gh_branch.strip() in ("main", "master"))
        if _gh_danger:
            st.warning("不要备份到主站仓库的主分支：推送会触发 Streamlit 重新部署并清空会话断点。请新建一个独立的私有仓库。")
        if gh_on and (not gh_repo.strip() or not _gh_token):
            st.caption("已勾选启用，但还缺少仓库或访问令牌。")
        gh_cfg = {"on": bool(gh_on and not _gh_danger), "repo": gh_repo.strip(),
                  "branch": (gh_branch.strip() or "main"), "token": _gh_token}
        gh_enabled = bool(gh_cfg["on"] and gh_cfg["repo"] and gh_cfg["token"])
        if gh_repo.strip() and _gh_token:
            if st.button("🔌 测试云端连接（检查令牌读写权限）", key="gh_test_btn"):
                try:
                    st.success(gh_backup.test_connection(gh_cfg))
                    for _k in list(st.session_state.keys()):
                        if str(_k).startswith(("gh_err_", "gh_synced_", "gh_file_sha_")):
                            st.session_state.pop(_k, None)
                except Exception as e:  # noqa
                    st.error("云端连接失败：" + str(e)[:360])
                    st.caption("提示：私有/公开不影响权限；403 多半是细粒度令牌没有给 techbid-progress 的 Contents 读写权限，"
                               "或令牌未选中该仓库。修改权限后无需重启，直接再点一次测试即可。")
        if gh_enabled:
            st.caption("自动恢复提示：关闭网页/重启后想自动从云端接续，需把访问令牌写入 Streamlit Secrets（[github] token=...），"
                       "再打开页面即可免粘贴自动拉取；否则重开页面需先重新粘贴令牌，再自动拉取。")
        if gh_enabled:
            if st.button("🧹 立即清理 7 天前过期云端缓存", key="gh_stale_btn"):
                try:
                    _rm = gh_backup.cleanup_stale_sections(gh_cfg, max_age_days=7)
                    st.success(f"已清理 {len(_rm)} 个过期云端断点文件。" if _rm else "没有超过 7 天未更新的云端断点。")
                except Exception as e:  # noqa
                    st.error(f"清理失败：{e}")
    if gh_enabled and not st.session_state.get("_gh_stale_checked"):
        st.session_state["_gh_stale_checked"] = True
        try:
            _rm_auto = gh_backup.cleanup_stale_sections(gh_cfg, max_age_days=7)
            if _rm_auto:
                st.session_state["_gh_cleanup_note"] = f"已自动清理 {len(_rm_auto)} 个 7 天前过期云端断点"
        except Exception as e:  # noqa
            st.session_state["_gh_cleanup_note"] = "过期缓存自动清理未完成：" + str(e)[:120]
    if st.session_state.get("_gh_cleanup_note"):
        st.caption("🧹 " + str(st.session_state["_gh_cleanup_note"]))
    with st.expander("👥 多人协作（我的云端工作区）", expanded=False):
        st.caption(f"当前工作区编号：{WORKSPACE_ID}（已自动写入网址 ?ws={WORKSPACE_ID}）")
        st.caption("多人同时打开同一个项目也不会互相覆盖：每个浏览器首次打开自动分配独立工作区编号，"
                   "本地缓存与云端断点都按“工作区 + 项目”分别保存。关闭网页后请用带 ?ws=... 的地址重新打开即可自动恢复；"
                   "换设备或地址参数丢失时，把原工作区编号粘贴到下方切换恢复。如需恢复升级前 v1.12 旧版共享云端断点，"
                   "可在下方输入 legacy 切换，恢复后建议切回自己的个人工作区。")
        _ws_in = st.text_input("切换到已有工作区编号", key=f"ws_switch_input_{WORKSPACE_ID}",
                               placeholder="例如 w1a2b3c4d")
        if st.button("切换工作区并恢复云端断点", key="ws_switch_btn"):
            _ws_clean = gh_backup.normalize_workspace_id(_ws_in)
            if not _ws_clean:
                st.error("请输入有效的工作区编号（字母、数字、短横线或下划线）。")
            elif _ws_clean == WORKSPACE_ID:
                st.info("已经是当前工作区，无需切换。")
            else:
                st.session_state["ws_id"] = _ws_clean
                try:
                    st.query_params["ws"] = _ws_clean
                except Exception:
                    pass
                for _k in list(st.session_state.keys()):
                    if (str(_k).startswith("gh_synced_") or str(_k).startswith("gh_file_sha_")
                            or str(_k).startswith(("draft_sections_", "export_sections_", "ta_",
                                                   "gen_queue_", "gen_target_", "gen_summary_", "gen_err_",
                                                   "gh_note_", "gh_err_"))):
                        st.session_state.pop(_k, None)
                st.session_state.pop("sections", None)
                st.rerun()
    st.divider()
    st.caption("数据来源：三套真实招标文件——河北金融学院学生宿舍一标段（施工总承包·暗标）、河北交通职业技术学院二标段（工程总承包·暗标）、广元市启明星危险废物渣场地下水污染综合防治工程（施工总承包·明标）的评分办法、编制要求与工程量清单。")

# --------------------------------------------------------------------------- #
# 读取当前项目
# --------------------------------------------------------------------------- #
custom = st.session_state.get("custom_project")
if pid == "custom" and custom is None:
    render_custom_setup()
    st.stop()
project = custom if pid == "custom" else kb.get_project(pid)
project = dict(project)
project["project_type"] = boq_mod.detect_project_type(project)

pid_key = project["id"]
# 本地断点/成品快照/图纸缓存按“工作区__项目”隔离，避免同一容器内多人互相读到/覆盖对方正文
STORE_PID = f"{WORKSPACE_ID}__{pid_key}"
# v1.17：读取当前工作区 + 项目的技术标行业方向
try:
    project["industry_direction"] = storage.load_direction(STORE_PID) or ""
except Exception:
    project["industry_direction"] = ""
# 当前项目清单按 GB50300 做单位工程/分部归并（已有缓存自动补算）
if project.get("boq"):
    try:
        project["boq"] = boq_mod.normalize_view(project["boq"], project)
    except Exception:
        pass
# 章节/小节写作方向：本地按工作区+项目持久化，供手动编辑与 AI 自动生成
try:
    _dirs_loaded = storage.load_directions(STORE_PID)
except Exception:
    _dirs_loaded = {}
project["wr_directions"] = _dirs_loaded
# v1.16：自定义目录、用户编辑资源表、施工平面图解读、危大AI复核结果（按工作区隔离持久化）
try:
    _custom_outline = storage.load_outline(STORE_PID)
    if _custom_outline:
        project["outline"] = kb.normalize_outline(_custom_outline)
except Exception:
    pass
try:
    project["custom_tables"] = storage.load_tables(STORE_PID)
except Exception:
    project["custom_tables"] = {}
try:
    project["plan_drawing"] = storage.load_plan_drawing(STORE_PID)
except Exception:
    project["plan_drawing"] = None
try:
    project["hazards_ai"] = storage.load_hazards_ai(STORE_PID)
except Exception:
    project["hazards_ai"] = None

if "sections" not in st.session_state:
    st.session_state["sections"] = {}
if pid_key not in st.session_state["sections"]:
    st.session_state["sections"][pid_key] = {}
sections = st.session_state["sections"][pid_key]

# 每次脚本运行都把多层备份合并回会话（只补空小节，不覆盖已有内容）：
# 1) 磁盘分节断点；2) 本地成品快照（导出清理/刷新后仍在）；3) 会话顶层快照；4) 上次导出快照。
# 后台线程刚写完、断线重连、刷新页面、会话嵌套字典意外丢失都能自动恢复。
try:
    _disk = storage.load_sections(STORE_PID).get("sections", {})
    if _disk:
        storage.merge_sections(sections, _disk)
except Exception:
    pass
try:
    _final = storage.load_final_sections(STORE_PID).get("sections", {})
    if _final:
        storage.merge_sections(sections, _final)
except Exception:
    pass
try:
    _draft = st.session_state.get(f"draft_sections_{pid_key}")
    if isinstance(_draft, dict) and _draft:
        storage.merge_sections(sections, _draft)
except Exception:
    pass
try:
    _snap = st.session_state.get(f"export_sections_{pid_key}")
    if isinstance(_snap, dict) and _snap:
        storage.merge_sections(sections, _snap)
except Exception:
    pass
if section_snapshot(sections):
    try:
        st.session_state[f"draft_sections_{pid_key}"] = section_snapshot(sections)
    except Exception:
        pass

# 可选：GitHub 云端断点自动恢复（每个会话每个项目拉取一次；按工作区隔离 + 时间戳取较新版本）
_gh_path = gh_backup.section_path(WORKSPACE_ID, pid_key)
_gh_sync_key = f"gh_synced_{WORKSPACE_ID}_{pid_key}_{gh_cfg['repo']}_{gh_cfg['branch']}"
if gh_cfg["on"] and gh_cfg["repo"] and gh_cfg["token"] and not st.session_state.get(_gh_sync_key):
    try:
        _changed, _note = sync_cloud_sections(pid_key, sections, gh_cfg, _gh_path, store_pid=STORE_PID)
        st.session_state[_gh_sync_key] = True
        st.session_state[f"gh_note_{pid_key}"] = _note
        st.session_state.pop(f"gh_err_{pid_key}", None)
    except Exception as e:  # noqa
        # 失败也标记本会话已尝试，避免每次点击操作都重复请求 GitHub 拖慢页面；
        # 修复令牌后点侧栏「测试云端连接」会清空标记并自动重试。
        st.session_state[_gh_sync_key] = True
        st.session_state[f"gh_err_{pid_key}"] = str(e)

# --------------------------------------------------------------------------- #
# 顶部项目头部（原型风格页头）
# --------------------------------------------------------------------------- #
_dir_chip = ""
if str(project.get("industry_direction") or "").strip():
    _dir_chip = f'<span class="tb-pill">🎯 行业方向：{html_lib.escape(str(project.get("industry_direction")).strip())}</span>'
st.markdown(f"""
<div class="tb-hero">
  <div class="tb-hero-kicker">TECHBID AGENT · 技术标智能编制</div>
  <h1>技术标智能编制平台</h1>
  <p>从招标文件、清单、施工图到合规 Word 的全流程助手：写得更全、更准、更快。</p>
  {_dir_chip}<span class="tb-pill">可编辑目录</span><span class="tb-pill">平面图AI识别</span><span class="tb-pill">危大识别Agent</span><span class="tb-pill">标准规范自动核验</span><span class="tb-pill">案例知识库</span><span class="tb-pill">资料助手</span>
</div>
""", unsafe_allow_html=True)
st.markdown(f"### {project['name']}")
DARK = kb.is_dark(project)
PAGE_LIMITED = kb.is_page_limited(project)
if PAGE_LIMITED:
    page_tag = f"技术标页数 ≤ {project['page_limit']} 页"
else:
    page_tag = f"明标不限页数（建议 {project['page_limit']} 页）"
tags = [f"**{project['category']}**", page_tag]
if project.get("tech_weight"):
    tags.append(project["tech_weight"])
st.caption(" ｜ ".join(tags))

tabs = st.tabs(["① 招标解析", "② 工程量清单", "③ 图纸分析", "④ 目录与页数", "⑤ 资源与进度",
                "⑥ 正文生成", "⑦ 审标与导出", "⑧ 案例知识库", "⑨ 平台说明", "⑩ 资料助手"])
t_tender, t_boq, t_dwg, t_plan, t_res, t_gen, t_check, t_case, t_about, t_helper = tabs
# 跨标签页可见的“正在生成”总进度条占位（仅在生成/自动补全时显示，空闲时清空）
global_gen_slot = st.empty()

# --------------------------------------------------------------------------- #
# v1.16 可编辑目录：草稿/已保存基线比较
# --------------------------------------------------------------------------- #
def _canon_outline(outline) -> str:
    try:
        return json.dumps(kb.normalize_outline(outline), ensure_ascii=False, sort_keys=True)
    except Exception:
        return ""


_OUTLINE_DRAFT_KEY = f"outline_draft_{STORE_PID}"
_OUTLINE_BASE_KEY = f"outline_base_{STORE_PID}"
try:
    _init_plan = kb.build_plan(project, page_limit=project.get("page_limit") or 100)
    _init_outline = kb.outline_from_plan(_init_plan)
    if _OUTLINE_DRAFT_KEY not in st.session_state or _OUTLINE_BASE_KEY not in st.session_state:
        st.session_state[_OUTLINE_DRAFT_KEY] = copy.deepcopy(_init_outline)
        st.session_state[_OUTLINE_BASE_KEY] = _canon_outline(_init_outline)
except Exception:
    pass


def outline_is_dirty(store_pid: str = STORE_PID) -> bool:
    draft = st.session_state.get(f"outline_draft_{store_pid}")
    base = st.session_state.get(f"outline_base_{store_pid}")
    if draft is None or base is None:
        return False
    return _canon_outline(draft) != base

# --------------------------------------------------------------------------- #
# ① 招标解析
# --------------------------------------------------------------------------- #
with t_tender:
    if pid == "custom":
        st.caption(project.get("source_note", ""))
        if st.button("🔄 重新上传招标文件 / 修改项目信息"):
            st.session_state.pop("custom_project", None)
            st.rerun()

    st.success(f"📌 {'自定义项目（已保存）' if pid == 'custom' else '已载入预置标的'}：{project['name']}")
    st.caption(project.get("source_note", ""))

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("技术标页数要求", f"{project['page_limit']} 页" if PAGE_LIMITED else f"不限（建议 {project['page_limit']} 页）")
    c2.metric("计划工期", project["duration"].split("（")[0])
    c3.metric("质量标准", str(project["quality"])[:12])
    c4.metric("最高投标限价", str(project.get("limit_price", "—")).split("（")[0])

    c5, c6 = st.columns([1.2, 1])
    with c5:
        st.markdown("##### 项目基本信息")
        info = pd.DataFrame([
            ("项目名称", project["name"]), ("招标人", project["owner"]), ("招标代理", project.get("agency", "")),
            ("建设地点", project["location"]), ("工程规模", project["scale"]), ("计划工期", project["duration"]),
            ("质量标准", project["quality"]), ("最高投标限价", project.get("limit_price", "")),
            ("承包范围", project.get("scope", "")), ("技术分权重", project.get("tech_weight", "")),
        ], columns=["项目", "内容"])
        st.dataframe(info, hide_index=True, width="stretch", height=330)
    with c6:
        st.markdown("##### 技术标评分标准（已结构化）")
        rub = pd.DataFrame([{"序号": r["no"], "评分项": r["item"], "标准分": r["score"],
                             "评分标准": r["criteria"], "对应章节": ",".join(r.get("chapters", []))}
                            for r in project.get("rubric", [])])
        st.dataframe(rub[["序号", "评分项", "标准分", "对应章节"]], hide_index=True, width="stretch")
        total = sum(r["score"] for r in project.get("rubric", []))
        if DARK:
            st.caption(f"暗标评分项合计 **{total:g} 分**；页数分配将按各项分值权重计算。")
        else:
            st.caption(f"施工组织设计评分项合计 **{total:g} 分**；页数分配按各项分值权重计算（附表章预留 1 分权重）。")
        if project.get("mark_rubric"):
            with st.expander("明标评分项（项目班子/业绩等，不参与暗标正文配页）" if DARK else "项目管理机构及其他评分因素（项目管理机构6分 + 其他因素10分，不参与正文配页）"):
                st.dataframe(pd.DataFrame(project["mark_rubric"])[["no", "item", "score", "criteria"]],
                             hide_index=True, width="stretch")

    st.markdown("##### 技术暗标编制要求（对照检查表）" if DARK else "##### 技术标编制要求（明标对照表）")
    dark_df = pd.DataFrame(project["dark"]["rules"]).rename(columns={"k": "要求项", "v": "具体要求"})
    st.dataframe(dark_df, hide_index=True, width="stretch")
    if project["dark"].get("penalty"):
        st.warning("⚠️ 违规后果：" + project["dark"]["penalty"])

# --------------------------------------------------------------------------- #
# ② 工程量清单
# --------------------------------------------------------------------------- #
with t_boq:
    st.markdown("#### 工程量清单解析")
    boq = None
    if project.get("boq"):
        boq = project["boq"]
        st.info("当前展示：预置标的已解析的工程量清单摘要（解析自招标文件所附工程量清单 PDF 或 CJZ 电子清单）。")
    else:
        if "工程总承包" in project.get("category", "") or "EPC" in project.get("category", ""):
            st.info("EPC 工程总承包项目未设置工程量清单，以招标文件“发包人要求”及初步设计批复为准。可上传清单 PDF 做补充分析。")
        up_boq = st.file_uploader("上传工程量清单（PDF）", type=["pdf"], key="boq_up")
        if up_boq is not None:
            with st.spinner("正在解析清单（按项目编码识别清单项）…"):
                try:
                    _raw_boq = cached_parse_boq(up_boq.getvalue())
                    boq = boq_mod.classify_boq(_raw_boq, project)
                    st.session_state[f"boq_{pid_key}"] = boq
                    project["boq"] = boq
                    if pid == "custom" and st.session_state.get("custom_project") is not None:
                        st.session_state["custom_project"]["boq"] = boq
                except Exception as e:  # noqa
                    st.error(f"清单解析失败：{e}")
        elif st.session_state.get(f"boq_{pid_key}"):
            boq = st.session_state[f"boq_{pid_key}"]
            project["boq"] = boq

    if boq:
        boq = boq_mod.normalize_view(boq, project)
        project["boq"] = boq
        units = boq.get("units") or []
        all_divs = [d for u in units for d in (u.get("divisions") or [])]
        biggest = max(all_divs, key=lambda d: d.get("items", 0)) if all_divs else None
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("清单项总数", f"{int(boq.get('item_count') or 0):,}")
        c2.metric("单位工程（单体/片区）", len(units))
        c3.metric("分部工程数", sum(len(u.get("divisions") or []) for u in units))
        c4.metric("项数最多分部", f"{biggest['name']}（{biggest['items']}项）" if biggest else "—")
        if boq.get("classification_note"):
            st.caption("📘 " + boq["classification_note"])

        # 按单位工程 → 分部工程归并后的主要工程量（保持稳定的分组顺序）
        grouped = boq.get("grouped_top_items") or []
        df_grouped = pd.DataFrame(grouped)
        if not df_grouped.empty:
            df_grouped = df_grouped[["unit_project", "division", "name", "unit", "qty"]].rename(
                columns={"unit_project": "单位工程", "division": "分部工程", "name": "项目名称", "unit": "单位", "qty": "数量"})

        col_a, col_b = st.columns([1, 1.35])
        with col_a:
            st.markdown("##### 单位工程 → 分部工程清单项数")
            hier_rows = []
            for u in units:
                for d in u.get("divisions") or []:
                    hier_rows.append({"单位工程": u["name"], "分部工程": d["name"], "清单项数": d["items"],
                                      "主要分项": "、".join((d.get("subitems") or [])[:3])})
            df_hier = pd.DataFrame(hier_rows) if hier_rows else pd.DataFrame(columns=["单位工程", "分部工程", "清单项数", "主要分项"])
            st.dataframe(df_hier, hide_index=True, width="stretch", height=300)
            if not df_hier.empty:
                _chart = df_hier.groupby("分部工程", as_index=False)["清单项数"].sum().sort_values("清单项数", ascending=False)
                st.caption("各分部工程清单项数（跨单体合计）")
                st.bar_chart(_chart.set_index("分部工程")["清单项数"].head(12))
            for u in units:
                with st.expander(f"🏢 {u['name']} — {u.get('items', 0)} 项 / {len(u.get('divisions') or [])} 个分部", expanded=False):
                    du = pd.DataFrame([{"分部工程": d["name"], "清单项数": d["items"],
                                        "主要分项": "、".join((d.get("subitems") or [])[:8])} for d in u.get("divisions") or []])
                    st.dataframe(du, hide_index=True, width="stretch")
        with col_b:
            st.markdown("##### 主要工程量（按单位工程 → 分部工程归并，组内按数量降序）")
            if not df_grouped.empty:
                unit_names = [u["name"] for u in units]
                if 1 <= len(unit_names) <= 8:
                    _utabs = st.tabs([f"{i+1}. {nm}" for i, nm in enumerate(unit_names)])
                    for _tab, u in zip(_utabs, units):
                        with _tab:
                            st.caption(f"{u['name']} 共 {u.get('items', 0)} 项清单，按分部工程归并；各分部内按数量从大到小排列。")
                            _divs = u.get("divisions") or []
                            if not _divs:
                                st.info("该单位工程暂无分部工程量数据。")
                            for d in _divs:
                                st.markdown(f"**{d['name']}**（{d['items']}项）")
                                tops = d.get("top_items") or []
                                if tops:
                                    _dfd = pd.DataFrame(tops).head(8)[["name", "unit", "qty"]].rename(
                                        columns={"name": "项目名称", "unit": "单位", "qty": "数量"})
                                    st.dataframe(_dfd, hide_index=True, width="stretch")
                                else:
                                    st.caption("主要分项：" + "、".join((d.get("subitems") or [])[:8]))
                else:
                    st.dataframe(df_grouped.head(100), hide_index=True, width="stretch", height=420)
                st.download_button("⬇️ 下载归并后主要工程量 CSV", df_grouped.to_csv(index=False).encode("utf-8-sig"),
                                   file_name=f"{project['short']}_主要工程量_按单体分部归并.csv", mime="text/csv")
            else:
                st.info("当前清单暂无可用工程量明细。")
        if boq.get("key_qty"):
            with st.expander("关键工程量汇总（按关键词粗聚合）", expanded=False):
                st.dataframe(pd.DataFrame(list(boq["key_qty"].items()), columns=["类别", "合计"]), hide_index=True)
        st.caption("说明：清单解析按项目编码识别清单项，并按 GB50300-2013（房建）或对应行业专业口径归并为“单位工程（单体/片区）→分部工程→分项/清单项”。名称/单位/数量为容错提取结果，用于写作与资源配置参考，不作为计价依据。")
    else:
        if not project.get("boq") and "工程总承包" not in project.get("category", ""):
            st.caption("上传工程量清单 PDF 后，平台将按项目编码识别清单项、汇总各单位工程及主要工程量。")

# --------------------------------------------------------------------------- #
# ③ 图纸分析
# --------------------------------------------------------------------------- #
with t_dwg:
    st.markdown("#### 施工图分析（图纸目录 · 设计参数 · 设计说明提炼）")
    st.caption("上传施工图 PDF、DWG、DXF 或本地小助手生成的「图纸文本包.zip」后，平台自动识别图纸目录、专业构成与主要设计参数；"
               "配置大模型后可一键提炼“图纸会审要点”，并在正文生成时自动注入写作提示词。")
    with st.expander("📐 DWG（CAD）图纸怎么处理？——两种方式，无需人工转 PDF", expanded=False):
        st.markdown("""
- **方式一（推荐，任意版本 DWG 都能读）**：在装有 AutoCAD 的电脑上运行本地小助手 `tools/cad_text_agent/一键提取图纸文字.bat`，
  把图纸文件夹拖进窗口回车（例如 `D:\\标`），它调用 AutoCAD 核心控制台（accoreconsole）无界面批量提取全部 DWG 的文字，
  生成 `*_图纸文本包.zip`；把该 zip 上传到本页即可得到图纸目录、设计参数与 AI 图纸要点。小助手只在本机运行，不上传、不修改原图纸。
- **方式二（直接上传 DWG）**：平台云端内置 DWG 文字解析（纯 Python，支持 AutoCAD 2004/2005/2006/2007 格式的 TEXT/MTEXT/ATTRIB）；
  更高版本（2010 及以上）DWG 直接上传时会自动回退为“按文件名整理图纸清单”，建议改用方式一，或在 CAD 中另存为 DXF / 2004 格式 DWG 后上传。
""")

    def _do_analyze_upload(uploaded):
        """解析上传的图纸文件（PDF / DWG / DXF / CAD 文字包 ZIP），返回单个分析结果。"""
        items, dwg_name_only, skipped = [], [], []
        direct_parsed = [0]

        def _short(e):
            msg = str(e) or "解析失败"
            return msg[:150] + ("…" if len(msg) > 150 else "")

        for up in uploaded or []:
            nm = up.name
            data = up.getvalue()
            low = nm.lower()
            try:
                if low.endswith(".pdf"):
                    with st.spinner(f"正在解析 {nm} …"):
                        items.append(drawings.analyze_pdf(nm, data))
                elif low.endswith(".zip"):
                    zf = zipfile.ZipFile(io.BytesIO(data))
                    pdf_in_zip, dwg_in_zip, dump_in_zip = [], [], []
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        base = os.path.basename(info.filename)
                        if base.startswith("~$") or base.startswith("."):
                            continue
                        inl = info.filename.lower()
                        if inl.endswith(".pdf"):
                            pdf_in_zip.append((info.filename, zf.read(info)))
                        elif inl.endswith((".dwg", ".dxf")):
                            dwg_in_zip.append((info.filename, base, zf.read(info)))
                        elif inl.endswith((".txt", ".md")):
                            try:
                                txt = zf.read(info).decode("utf-8", errors="ignore")
                            except Exception:
                                continue
                            if drawings.is_text_dump(txt):
                                dump_in_zip.append((info.filename, txt))
                            elif len(txt.strip()) > 30:
                                items.append({"source": "txt", "files": [{"name": info.filename, "pages": None, "type": "txt"}],
                                              "title": "", "design_unit": "", "sheets": [], "discipline_counts": {},
                                              "params": [], "keywords": [], "notes_excerpt": txt[:8000],
                                              "ai_summary": "", "summary": ""})
                    for fn, b in pdf_in_zip[:20]:
                        try:
                            with st.spinner(f"正在解析 {fn} …"):
                                items.append(drawings.analyze_pdf(fn, b))
                        except Exception as e:  # noqa
                            st.warning(f"{fn} 解析失败：{e}")
                    for arc, txt in dump_in_zip:
                        try:
                            items.append(drawings.analyze_text_dump(arc, txt, arc))
                        except Exception as e:  # noqa
                            st.warning(f"{arc} 解析失败：{e}")
                    for arc, base, b in dwg_in_zip:
                        if base.lower().endswith(".dxf"):
                            try:
                                items.append(drawings.analyze_dxf(base, b, arc))
                                direct_parsed[0] += 1
                            except Exception as e:  # noqa
                                skipped.append((base, _short(e)))
                                dwg_name_only.append({"name": base, "path": arc})
                            continue
                        if direct_parsed[0] >= 60:
                            dwg_name_only.append({"name": base, "path": arc})
                            continue
                        try:
                            with st.spinner(f"正在云端解析 DWG（{direct_parsed[0] + 1}）：{base} …"):
                                items.append(drawings.analyze_dwg_bytes(base, b, arc))
                            direct_parsed[0] += 1
                        except Exception as e:  # noqa
                            skipped.append((base, _short(e)))
                            dwg_name_only.append({"name": base, "path": arc})
                elif low.endswith(".dwg"):
                    try:
                        with st.spinner(f"正在云端解析 DWG：{nm} …"):
                            items.append(drawings.analyze_dwg_bytes(nm, data, nm))
                    except Exception as e:  # noqa
                        skipped.append((nm, _short(e)))
                        dwg_name_only.append({"name": nm, "path": nm})
                elif low.endswith(".dxf"):
                    try:
                        with st.spinner(f"正在解析 DXF：{nm} …"):
                            items.append(drawings.analyze_dxf(nm, data, nm))
                    except Exception as e:  # noqa
                        skipped.append((nm, _short(e)))
                        dwg_name_only.append({"name": nm, "path": nm})
                else:
                    st.warning(f"暂不支持的文件类型：{nm}")
            except Exception as e:  # noqa
                st.warning(f"{nm} 解析失败：{e}")
        if skipped:
            st.warning("以下图纸未能在云端直接提取文字，已自动回退为“按文件名整理清单”（可用本地小助手生成图纸文本包后上传）：\n\n"
                       + "\n".join(f"- {b}：{m}" for b, m in skipped[:6]) + (f"\n- …… 共 {len(skipped)} 个文件" if len(skipped) > 6 else ""))
        if dwg_name_only:
            items.append(drawings.analyze_dwg_names(dwg_name_only))
        return drawings.merge_analyses(items)

    up_dwg = st.file_uploader("上传图纸（支持 PDF / DWG / DXF / ZIP，可多选）",
                              type=["pdf", "dwg", "dxf", "zip"], accept_multiple_files=True,
                              key=f"dwg_up_{pid_key}")
    _sig = "|".join(f"{u.name}:{getattr(u, 'size', None) or len(u.getvalue())}" for u in (up_dwg or []))
    if up_dwg and st.session_state.get(f"dwg_sig_{pid_key}") != _sig:
        new_an = _do_analyze_upload(up_dwg)
        base_an = project.get("drawings") or storage.load_drawings(STORE_PID) or None
        merged = drawings.merge_analyses([base_an, new_an]) if base_an else new_an
        project["drawings"] = merged
        if pid == "custom" and st.session_state.get("custom_project") is not None:
            st.session_state["custom_project"]["drawings"] = merged
        try:
            storage.save_drawings(STORE_PID, merged)
        except Exception:
            pass
        st.session_state[f"dwg_sig_{pid_key}"] = _sig
        st.success(f"图纸解析完成：共 {len(merged.get('files', []))} 个文件、识别图纸 {len(merged.get('sheets', []))} 张，已保存到当前项目。")
        st.rerun()

    an = project.get("drawings") or storage.load_drawings(STORE_PID) or None
    cfg_d = get_api_cfg()
    llm_on_d = bool(cfg_d["api_key"] and cfg_d["base_url"] and cfg_d["model"])
    if an and not project.get("drawings"):
        project["drawings"] = an

    # 图纸提炼结果：工程概况（总/分）、危大/超危大工程、非常规工艺
    try:
        _ov = analysis.build_overview(project, project.get("boq"))
        with st.expander("🧭 工程概况提炼（招标文件 + 工程量清单 + 图纸融合：基本信息 / 总概况 / 具体工程概况）", expanded=True):
            oc1, oc2 = st.columns([1, 1.25])
            with oc1:
                st.markdown("**（一）工程基本信息**")
                if _ov.get("basic"):
                    st.dataframe(pd.DataFrame(_ov["basic"], columns=["项目", "内容"]), hide_index=True, width="stretch")
                else:
                    st.caption("项目基本信息以招标文件为准。")
            with oc2:
                st.markdown("**（二）总概况**")
                _ovr = _ov.get("overall") or {}
                _basic_rows = [
                    ("项目类型", _ovr.get("project_type", "")),
                    ("建设规模", _ovr.get("scale", "")),
                    ("单体/单位工程组成", _ovr.get("units", "")),
                    ("专业构成", _ovr.get("disciplines", "")),
                ]
                if _ovr.get("design_params"):
                    _basic_rows.append(("主要设计参数", "；".join(_ovr["design_params"][:6])))
                if _ovr.get("special_processes"):
                    _basic_rows.append(("非常规/特殊工艺", "、".join(_ovr["special_processes"])))
                st.dataframe(pd.DataFrame(_basic_rows, columns=["项目", "内容"]), hide_index=True, width="stretch")
            st.markdown("**（三）具体工程概况（按单体 → 分部工程）**")
            if _ov.get("specific"):
                for _sp in _ov["specific"]:
                    with st.expander(f"{_sp['unit']}（{_sp.get('items', 0)} 项清单 / {len(_sp.get('divisions') or [])} 个分部）", expanded=len(_ov["specific"]) <= 3):
                        _sp_rows = [{"分部工程": d["name"], "清单项数": d["items"],
                                     "主要分项": "、".join((d.get("subitems") or [])[:6]),
                                     "主要工程量": d.get("key_items", "")} for d in _sp.get("divisions") or []]
                        st.dataframe(pd.DataFrame(_sp_rows), hide_index=True, width="stretch")
            else:
                st.caption("暂无清单明细，可按图纸与招标文件在正文中补充。")
            st.caption("该结构化概况已在生成“工程概况”小节时自动注入提示词，按“工程基本信息 → 总概况 → 具体工程概况”组织正文。")
        _hz = hazard_agent.effective_hazards(project)
        with st.expander(f"🚧 危大工程 / 超危大工程识别（{len(_hz)} 项，按住建部令第37号、建办质〔2018〕31号、2024版重大隐患判定标准）", expanded=False):
            st.caption("规则初筛已包含房建常见危大“预控项”和待核实参数；可点击下方小 Agent 结合项目资料与法规规则库进一步复核补充。")
            if st.button("🤖 危大识别小Agent复核（结果同步到⑤资源与进度与正文）", key=f"dw_haz_ai_{pid_key}",
                         disabled=not llm_on_d):
                with st.spinner("危大识别小 Agent 正在复核（约20～60秒）…"):
                    try:
                        _hres = hazard_agent.run_ai_agent(project, project.get("boq"), cfg_d)
                        project["hazards_ai"] = _hres
                        storage.save_hazards_ai(STORE_PID, _hres)
                        st.success(f"复核完成：共 {len(_hres.get('hazards', []))} 项（AI补充 {_hres.get('ai_item_count', 0)} 条）。")
                        st.rerun()
                    except Exception as _e:  # noqa
                        st.error(f"AI 危大复核失败：{str(_e)[:240]}")
            if project.get("hazards_ai"):
                st.success("当前显示 AI 小 Agent 复核后的清单（已保存并用于危大表/正文/导出）。")
            if _hz:
                st.dataframe(pd.DataFrame([{"类别": h["level"], "工程名称": h["name"], "所在部位": h["part"],
                                            "判定条件/规模": h["trigger"], "主要管控要点": h["control"],
                                            "识别方式": h.get("confidence", "规则识别")} for h in _hz]),
                             hide_index=True, width="stretch")
                _qs_all = [(h.get("name"), h.get("questions") or []) for h in _hz if h.get("questions")]
                if _qs_all:
                    with st.expander("❓ 危大识别待核实参数（施工前必须确认）", expanded=False):
                        for _n, _qs in _qs_all[:14]:
                            st.markdown(f"- **{_n}**：" + "；".join(_qs[:3]))
                st.caption("说明：图纸/清单未给出具体深度、高度时按常见分部分项预控并提示复核；超危大工程须编制专项施工方案并组织专家论证（不少于5名专家）。上述清单会自动进入“危大工程安全管理措施”正文提示词和附表。")
            else:
                st.caption("暂未识别到危大工程（可上传施工图或完善工程规模后复核）。")
        _spp = _ov.get("special_processes") or []
        with st.expander(f"🧪 非常规工艺 / 特殊做法识别（{len(_spp)} 项）", expanded=False):
            if _spp:
                st.dataframe(pd.DataFrame([{"工艺/做法": s["name"], "所属专业": s["discipline"],
                                            "识别依据": "、".join(s.get("keywords", [])[:4]),
                                            "现有目录是否已覆盖": "是" if s.get("covered") else "否（写作时单独展开）"} for s in _spp]),
                             hide_index=True, width="stretch")
                st.caption("特殊工艺已在生成施工方案类小节时注入提示词；若现有目录未覆盖，请在②施工方案章节的写作方向中要求单列，或自动展开为独立条目。")
            else:
                st.caption("暂未识别到明显的非常规工艺。")
    except Exception as e:  # noqa
        st.caption(f"工程概况/危大/特殊工艺识别暂不可用：{str(e)[:120]}")

    if an:
        sheets = an.get("sheets") or []
        params = an.get("params") or []
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("图纸文件", f"{len(an.get('files', []))} 个")
        c2.metric("识别图纸", f"{len(sheets)} 张")
        c3.metric("提取参数", f"{len(params)} 条")
        c4.metric("AI 提炼", "已生成" if an.get("ai_summary") else "未生成")

        if an.get("title") or an.get("design_unit"):
            st.markdown(f"**图纸项目名称：** {an.get('title') or '—'}　　**设计单位：** {an.get('design_unit') or '—'}")

        _an_overview = an.get("ai_overview") or drawings.build_overview(an)
        if _an_overview:
            an["ai_overview"] = _an_overview
        st.markdown("##### 📌 图纸总概况")
        st.info(_an_overview or "暂无图纸总概况（上传施工图解析后自动生成）。")
        with st.expander("图纸解析摘要", expanded=True):
            st.write(an.get("summary") or "—")

        if sheets:
            st.markdown("##### 图纸目录（按专业识别）")
            df_s = pd.DataFrame([{"图号": str(s.get("no", "")), "图纸名称": str(s.get("name", "")), "专业": str(s.get("discipline", "")),
                                  "页码": str(s.get("page") or ""), "文件": str(s.get("file", ""))} for s in sheets])
            f1, f2 = st.columns([1.2, 2])
            with f1:
                disc_opts = ["全部"] + sorted(set(df_s["专业"].astype(str)))
                sel_disc = st.selectbox("按专业筛选", disc_opts, key=f"dw_disc_{pid_key}")
            with f2:
                st.caption("专业构成：" + "、".join(f"{k} {v} 张" for k, v in sorted((an.get("discipline_counts") or {}).items(), key=lambda x: -x[1])))
            df_show = df_s if sel_disc == "全部" else df_s[df_s["专业"] == sel_disc]
            st.dataframe(df_show, hide_index=True, width="stretch", height=320)
            st.download_button("⬇️ 下载图纸目录 CSV", df_s.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{project['short']}_图纸目录.csv", mime="text/csv")

        if params:
            st.markdown("##### 主要设计参数（自动提取）")
            df_p = pd.DataFrame([{"类别": str(p.get("k", "")), "参数内容": str(p.get("v", "")),
                                  "所在页": str(p.get("page") or "")} for p in params])
            st.dataframe(df_p, hide_index=True, width="stretch", height=280)
        if an.get("keywords"):
            st.markdown("##### 图纸关键词")
            st.write("、".join(an["keywords"]))

        if an.get("notes_excerpt"):
            with st.expander("设计说明原文摘录（用于 AI 提炼与正文引用）"):
                st.text(an["notes_excerpt"][:9000])

        st.markdown("##### AI 图纸要点提炼")
        if an.get("ai_summary"):
            _ai_total = ""
            _am = re.search(r"(?:一、|1[.、])\s*总概况[：:]?\s*(.{20,320}?)(?:\n\s*(?:二、|2[.、])|$)", str(an["ai_summary"]), flags=re.S)
            if _am:
                _ai_total = re.sub(r"\s+", "", _am.group(1))
            if _ai_total:
                st.success("**AI 提炼总概况：** " + _ai_total + "。")
            st.text_area("AI 提炼结果（自动注入正文写作提示词）", value=an["ai_summary"], height=300,
                         key=f"dw_ai_show_{pid_key}", disabled=False)
        if st.button("🤖 AI 提炼图纸要点" + ("" if llm_on_d else "（需先配置 API）"), type="primary",
                     disabled=not llm_on_d, key=f"dw_ai_btn_{pid_key}"):
            with st.spinner("正在调用大模型提炼图纸要点（约 30~90 秒）…"):
                try:
                    summary_ai = drawings.ai_summarize(an, cfg_d)
                    an["ai_summary"] = summary_ai
                    project["drawings"] = an
                    if pid == "custom" and st.session_state.get("custom_project") is not None:
                        st.session_state["custom_project"]["drawings"] = an
                    storage.save_drawings(STORE_PID, an)
                    st.success("图纸要点提炼完成，已保存并在正文生成时自动引用。")
                    st.rerun()
                except Exception as e:  # noqa
                    st.error(f"AI 提炼失败：{e}")

        if st.button("🗑 清除本项目图纸分析数据", key=f"dw_clr_{pid_key}"):
            try:
                storage.clear_drawings(STORE_PID)
            except Exception:
                pass
            project.pop("drawings", None)
            if pid == "custom" and st.session_state.get("custom_project") is not None:
                st.session_state["custom_project"].pop("drawings", None)
            st.session_state.pop(f"dwg_sig_{pid_key}", None)
            st.rerun()
    else:
        st.info("当前项目暂无图纸分析数据。可上传施工图 PDF、DWG、DXF，或用本地小助手（tools/cad_text_agent）生成的「图纸文本包.zip」，即可查看图纸目录、设计参数并用于正文生成。")

# --------------------------------------------------------------------------- #
# ④ 目录与页数
# --------------------------------------------------------------------------- #
with t_plan:
    st.markdown("#### 按评分分值分配页数，按经验权重安排章内篇幅与节数")
    c1, c2, c3 = st.columns([1.1, 1, 1.5])
    with c1:
        page_limit = st.number_input("技术标页数上限（页）" if PAGE_LIMITED else "规划页数（明标不限页数，默认建议值）",
                                     min_value=20, max_value=500,
                                     value=int(project["page_limit"]), step=5, key=f"limit_{pid_key}")
    with c2:
        st.metric("分配后总页数", f"{fmt_pages(page_limit)} 页")
    with c3:
        st.caption(("分配口径：一级章节按评分分值占比分配页数与目标字数（每页约780字）；章内各小节按经验权重分配页数"
                    "（工程概况、主要施工方案、危大工程等核心小节加权，附表类减权）；节数按常见中标技术标经验给出建议值，不以分值机械均分。")
                   if DARK else
                   ("分配口径：一级章节按施工组织设计评分分值占比分配（附表章预留1分权重）；章内小节按经验权重分配篇幅，"
                    "并给出经验建议节数；明标不限页数，此处为规划篇幅，可自行调大调小；每页按约780字估算。"))

    plan = kb.build_plan(project, page_limit=page_limit)
    plan["page_limit"] = int(page_limit)
    plan["page_limited"] = bool(PAGE_LIMITED)
    st.session_state[f"plan_{pid_key}"] = plan
    _ptype_now = project.get("project_type") or boq_mod.detect_project_type(project)
    st.caption(f"项目类型识别：**{boq_mod.TYPE_LABEL.get(_ptype_now, _ptype_now)}**。"
               f"配页与目录已按该类型适配；章节页数合计严格等于总页数，字数按每页约780字折算。")

    rows = []
    _score_sum = sum(c['score'] for c in plan['chapters']) or 1
    for ch in plan["chapters"]:
        rows.append({"章节": ch["no"], "章节名称": ch["title"], "分值": ch["score"],
                     "分值占比": f"{ch['score'] / _score_sum * 100:.1f}%",
                     "分配页数": fmt_pages(ch["pages"]), "目标字数": f"{ch['chars']:,}",
                     "实际节数": len(ch["units"]), "经验建议节数": ch.get("recommended_sections", "—")})
    dfp = pd.DataFrame(rows)
    st.dataframe(dfp, hide_index=True, width="stretch")
    st.caption("说明：页数/字数由评分分值决定；章内节数参考同类中标技术标经验（方案类章节建议 8～14 节、管理类 6～9 节），"
               "实际目录以现有小节为准；可在下方逐章填写或让 AI 生成本章针对性写作方向，用于解决通用套话、突出本项目特点。")

    # ===================== 写作方向工作台（方案 B：左章节目录 + 右编辑区） =====================
    cfg_plan = get_api_cfg()
    _llm_plan_on = bool(cfg_plan["api_key"] and cfg_plan["base_url"] and cfg_plan["model"])
    _dirs = project.setdefault("wr_directions", {})
    if not isinstance(_dirs, dict):
        _dirs = {}
        project["wr_directions"] = _dirs

    def _save_dir(key: str, val: str):
        val = (val or "").strip()
        if val:
            _dirs[key] = val
        else:
            _dirs.pop(key, None)
        project["wr_directions"] = _dirs
        try:
            storage.save_directions(STORE_PID, _dirs)
        except Exception:
            pass

    def _ch_dir_done(ch: dict) -> bool:
        if str(_dirs.get(f"ch_{ch['no']}", "") or "").strip():
            return True
        return any(str(_dirs.get(f"u_{u['id']}", "") or "").strip() for u in ch.get("units", []))

    st.markdown('<div class="tb-wb-title">✍️ 写作方向工作台</div>', unsafe_allow_html=True)
    st.markdown('<div class="tb-wb-sub">左侧选章节、右侧填方向；可手填也可让 AI 生成。写作方向会自动注入本章/本节正文提示词，减少通用套话、突出本项目特点。</div>', unsafe_allow_html=True)

    _wb_left, _wb_right = st.columns([0.32, 0.68], gap="medium")
    with _wb_left:
        with st.container(border=True):
            st.markdown("**六章写作方向**")
            _done_n = sum(1 for ch in plan["chapters"] if _ch_dir_done(ch))
            st.caption(f"已填写 {_done_n} / {len(plan['chapters'])} 章 · ● 已填写 / ○ 待填写")
            _wb_opts = []
            for _ch in plan["chapters"]:
                _st_txt = "●" if _ch_dir_done(_ch) else "○"
                _wb_opts.append(f"{_ch['no']}. {_ch['title']}（{_ch['score']:g}分 {_st_txt}）")
            _wb_sel_key = f"dir_wb_sel_{STORE_PID}"
            if st.session_state.get(_wb_sel_key) not in _wb_opts:
                st.session_state.pop(_wb_sel_key, None)
            _wb_sel = st.radio("选择章节", _wb_opts, key=_wb_sel_key, label_visibility="collapsed")
            _sel_i = _wb_opts.index(_wb_sel)
            _sel_ch = plan["chapters"][_sel_i]
            st.caption("修改后自动保存到当前工作区；生成正文时优先执行。")
            _all_auto = st.button("✨ 一键生成全部章节方向", key=f"auto_dir_all_{pid_key}",
                                  disabled=not _llm_plan_on, width="stretch",
                                  help="调用大模型依次为六章生成针对性写作方向，生成后可继续手动修改。")
    if _all_auto:
        _ok_n = 0
        with st.status("正在结合项目概况、图纸、清单与评分标准生成各章针对性写作方向…", expanded=True) as _st_auto:
            for _ch in plan["chapters"]:
                try:
                    _st_auto.write(f"正在生成第 {_ch['no']} 章：{_ch['title']} …")
                    _new_dir = writer.auto_chapter_directions(project, _ch, cfg_plan, boq=project.get("boq"))
                    if _new_dir.strip():
                        _save_dir(f"ch_{_ch['no']}", _new_dir)
                        st.session_state[f"dir_ch_{STORE_PID}_{_ch['no']}"] = _new_dir
                        _ok_n += 1
                except Exception as _e:  # noqa
                    _st_auto.write(f"第 {_ch['no']} 章生成失败：{str(_e)[:160]}")
            _st_auto.update(label=f"已生成 {_ok_n}/{len(plan['chapters'])} 章写作方向，可继续手动修改。",
                            state="complete" if _ok_n else "error")
        st.rerun()

    with _wb_right:
        with st.container(border=True):
            st.markdown(f"#### 第{_sel_ch['no']}章　{_sel_ch['title']}")
            st.caption(f"{_sel_ch['score']:g} 分 · 建议 {fmt_pages(_sel_ch['pages'])} 页 / {_sel_ch['chars']:,} 字 · 建议 {_sel_ch.get('recommended_sections', '—')} 节（实际 {len(_sel_ch['units'])} 节）")
            _crit = next((r["criteria"] for r in project.get("rubric", [])
                          if str(_sel_ch["no"]) in [str(x) for x in r.get("chapters", [])]), "—")
            st.caption("评分标准：" + str(_crit)[:500])
            st.markdown("**本章写作方向**")
            _ch_key = f"dir_ch_{STORE_PID}_{_sel_ch['no']}"
            _ch_saved = _dirs.get(f"ch_{_sel_ch['no']}", "")
            if _ch_key not in st.session_state:
                st.session_state[_ch_key] = _ch_saved
            _ch_val = st.text_area(
                "本章写作方向（评委关注点、必须结合本单体的内容、易失分点等）",
                key=_ch_key, height=130, label_visibility="collapsed",
                placeholder="例如：结合215#、216#两栋学生宿舍分别说明；主体结构突出装配式与阻尼器；质量措施按GB50300分部逐项展开……")
            if (_ch_val or "").strip() != (_dirs.get(f"ch_{_sel_ch['no']}", "") or "").strip():
                _save_dir(f"ch_{_sel_ch['no']}", _ch_val)
            _b1, _b2 = st.columns([0.34, 0.66])
            if _b1.button("🤖 AI 生成本章方向", key=f"auto_dir_ch_{pid_key}_{_sel_ch['no']}",
                          disabled=not _llm_plan_on, width="stretch"):
                with st.spinner(f"正在生成第 {_sel_ch['no']} 章写作方向…"):
                    try:
                        _new_dir = writer.auto_chapter_directions(project, _sel_ch, cfg_plan, boq=project.get("boq"))
                        _save_dir(f"ch_{_sel_ch['no']}", _new_dir)
                        st.session_state[_ch_key] = _new_dir
                        st.success("已生成并保存本章写作方向，可继续手动修改。")
                        st.rerun()
                    except Exception as _e:  # noqa
                        st.error(f"AI 生成失败：{str(_e)[:200]}")
            if _b2.button("💾 保存本章方向", key=f"save_dir_ch_{pid_key}_{_sel_ch['no']}", width="stretch"):
                _save_dir(f"ch_{_sel_ch['no']}", _ch_val)
                st.success("已保存到当前工作区，生成正文时生效。")
            if not _llm_plan_on:
                st.caption("未配置大模型接口：仍可手动填写写作方向；配置接口后可点“AI 生成本章方向”。")
            st.divider()
            st.markdown("**指定小节针对性写作方向**")
            _sel_key = f"dir_usel_{STORE_PID}_{_sel_ch['no']}"
            _opts = ["（整章通用，不单独指定小节）"] + [f"{u['num']} {u['title']}" for u in _sel_ch["units"]]
            _sel = st.selectbox("如需对某一小节单独补充针对性要求，请选择小节：", _opts, key=_sel_key)
            if _sel != _opts[0]:
                _idx = _opts.index(_sel) - 1
                _u_sel = _sel_ch["units"][_idx]
                _u_key = f"dir_u_{STORE_PID}_{_u_sel['id']}"
                _u_saved = _dirs.get(f"u_{_u_sel['id']}", "")
                if _u_key not in st.session_state:
                    st.session_state[_u_key] = _u_saved
                _u_val = st.text_area(f"「{_sel}」针对性写作要求（本节必须写到的内容）",
                                      key=_u_key, height=100,
                                      placeholder="例如：结合本单体清单写出钢筋、混凝土、模板工程量；补充阻尼器安装工艺与验收标准……")
                if (_u_val or "").strip() != (_dirs.get(f"u_{_u_sel['id']}", "") or "").strip():
                    _save_dir(f"u_{_u_sel['id']}", _u_val)
                for _uu in _sel_ch["units"]:
                    if _uu.get("id") == _u_sel["id"]:
                        _uu["direction"] = (_u_val or "").strip()
                st.caption("该小节方向会自动注入本节正文提示词；手改后即时保存。")
            else:
                st.caption("也可在上方选择某一小节，单独填写必须写到的内容。")

    # ===================== v1.16 可编辑目录工作台（章/节增删改 + 完成修改） =====================
    st.markdown("##### 📝 章节目录与二级小节明细（可直接编辑）")
    st.caption("可直接在表格中修改：① 章名/分值，表尾空行回车新增章、选中行删除整章；② 选择章节后编辑其小节标题、页数、本节方向，表尾空行回车新增小节、选中行删除小节。"
               "修改先进入草稿态，点击下方「✅ 完成修改」后才生效并解锁正文生成；改完目录不会丢失已有同名小节的正文。")
    _draft_key = _OUTLINE_DRAFT_KEY
    _base_sig_now = st.session_state.get(_OUTLINE_BASE_KEY, "")
    _draft = copy.deepcopy(st.session_state.get(_draft_key) or kb.outline_from_plan(plan))
    if not isinstance(_draft, list):
        _draft = kb.outline_from_plan(plan)

    st.markdown("**① 章节（增删章、改章名和分值）**")
    _ch_rows = [{"章ID": str(c.get("id") or f"ch_{i + 1}"), "章节名称": str(c.get("title") or ""),
                 "分值": float(c.get("score") or 0)} for i, c in enumerate(_draft)]
    if not _ch_rows:
        _ch_rows = [{"章ID": "", "章节名称": "", "分值": 5.0}]
    _ch_df = pd.DataFrame(_ch_rows, columns=["章ID", "章节名称", "分值"])
    _ch_sig_before = hashlib.md5(_canon_outline(_draft).encode("utf-8")).hexdigest()[:10]
    _edited_ch = st.data_editor(
        _ch_df, key=f"outline_ch_editor_{STORE_PID}_{_ch_sig_before}", num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "章ID": None,
            "章节名称": st.column_config.TextColumn("章节名称", help="修改章节名称；新增章请在表尾空行填写章名", width="large"),
            "分值": st.column_config.NumberColumn("分值", min_value=0.0, max_value=100.0, step=0.5),
        })
    # 把章节表编辑结果合入草稿
    _old_ch_map = {str(c.get("id")): c for c in _draft if c.get("id")}
    _new_draft = []
    _used_ch_ids = set()
    for _r in _edited_ch.to_dict("records"):
        _cid = str(_r.get("章ID") or "").strip()
        if _cid.lower() == "nan":
            _cid = ""
        _ctitle = str(_r.get("章节名称") or "").strip()
        if _ctitle.lower() == "nan":
            _ctitle = ""
        try:
            _cscore = float(_r.get("分值"))
            if pd.isna(_cscore):
                _cscore = 5.0
        except Exception:
            _cscore = 5.0
        if not _cid and not _ctitle:
            continue
        if _cid and _cid in _old_ch_map:
            _cobj = copy.deepcopy(_old_ch_map[_cid])
            _cobj["title"] = _ctitle
            _cobj["score"] = _cscore
            if not isinstance(_cobj.get("children"), list):
                _cobj["children"] = []
        else:
            _cid = "ch_" + uuid.uuid4().hex[:8]
            _cobj = {"id": _cid, "title": _ctitle or "新增章节（请修改名称）", "score": _cscore,
                     "children": [{"id": "u_" + uuid.uuid4().hex[:8], "title": "新增小节（请修改标题）", "pages": None}]}
        if _cobj["id"] in _used_ch_ids:
            continue
        _used_ch_ids.add(_cobj["id"])
        _new_draft.append(_cobj)
    if _canon_outline(_new_draft) != _canon_outline(_draft):
        _draft = _new_draft
        st.session_state[_draft_key] = copy.deepcopy(_draft)

    # 小节编辑区
    if _draft:
        st.markdown("**② 小节（选择章节 → 增删/改小节标题、页数、本节方向）**")
        _ch_id_labels = {}
        for _i, _c in enumerate(_draft):
            _ch_id_labels[str(_c.get("id"))] = f"{_i + 1}. {_c.get('title') or '（未命名章节）'}（{len(_c.get('children') or [])}节）"
        _sec_ch_key = f"outline_sec_ch_sel_{STORE_PID}"
        _ch_ids = list(_ch_id_labels.keys())
        if st.session_state.get(_sec_ch_key) not in _ch_ids:
            st.session_state.pop(_sec_ch_key, None)
        _sec_ch_id = st.selectbox("选择要编辑的章节", _ch_ids, key=_sec_ch_key,
                                  format_func=lambda x: _ch_id_labels.get(x, x))
        _sel_ch_obj = next((c for c in _draft if str(c.get("id")) == str(_sec_ch_id)), _draft[0])
        _old_children = copy.deepcopy(_sel_ch_obj.get("children") or [])
        _sec_rows = []
        for _u in _old_children:
            _uid = str(_u.get("id") or ("u_" + uuid.uuid4().hex[:8]))
            _pg = _u.get("pages")
            try:
                _pg_val = float(_pg) if _pg not in (None, "") else None
            except Exception:
                _pg_val = None
            _sec_rows.append({
                "节ID": _uid,
                "小节标题": str(_u.get("title") or ""),
                "页数": _pg_val,
                "本节方向": str(_dirs.get(f"u_{_uid}", "") or ""),
            })
        _sec_df = pd.DataFrame(_sec_rows, columns=["节ID", "小节标题", "页数", "本节方向"])
        _sec_sig_before = hashlib.md5(json.dumps(_old_children, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:10]
        _edited_sec = st.data_editor(
            _sec_df, key=f"outline_sec_editor_{STORE_PID}_{_sec_ch_id}_{_sec_sig_before}", num_rows="dynamic",
            hide_index=True, width="stretch",
            column_config={
                "节ID": None,
                "小节标题": st.column_config.TextColumn("小节标题", help="可直接修改标题；新增小节请在表尾空行填写", width="large"),
                "页数": st.column_config.NumberColumn("页数（留空自动分配）", min_value=0.5, max_value=200.0, step=0.5,
                                                     help="留空则按章节分值/经验权重自动分配；手工页数合计不能超过本章分配页数"),
                "本节方向": st.column_config.TextColumn("本节方向（可手填，生成正文时优先执行）", width="large"),
            })
        _old_sec_map = {str(x.get("id")): x for x in _old_children}
        _new_children = []
        _used_sec_ids = set()
        _dirs_changed = False
        for _r in _edited_sec.to_dict("records"):
            _uid = str(_r.get("节ID") or "").strip()
            if _uid.lower() == "nan":
                _uid = ""
            _utitle = str(_r.get("小节标题") or "").strip()
            if _utitle.lower() == "nan":
                _utitle = ""
            if not _uid and not _utitle:
                continue
            _pg_raw = _r.get("页数")
            try:
                _pg_new = float(_pg_raw) if _pg_raw not in (None, "") and not pd.isna(_pg_raw) else None
            except Exception:
                _pg_new = None
            if _pg_new is not None and _pg_new <= 0:
                _pg_new = None
            if _uid and _uid in _old_sec_map:
                _uobj = copy.deepcopy(_old_sec_map[_uid])
                _old_title = str(_uobj.get("title") or "")
                _uobj["title"] = _utitle
                _uobj["id"] = _uid
                if _pg_new is not None:
                    _uobj["pages"] = round(_pg_new, 2)
                else:
                    _uobj.pop("pages", None)
                if _utitle != _old_title:
                    _uobj["weight"] = round(kb.experience_unit_weight(_utitle, project.get("project_type") or ""), 2)
            else:
                _uid = "u_" + uuid.uuid4().hex[:8]
                _uobj = {"id": _uid, "title": _utitle or "新增小节（请修改标题）",
                         "weight": round(kb.experience_unit_weight(_utitle, project.get("project_type") or ""), 2)}
                if _pg_new is not None:
                    _uobj["pages"] = round(_pg_new, 2)
            if _uid in _used_sec_ids:
                continue
            _used_sec_ids.add(_uid)
            _new_children.append(_uobj)
            # 本节方向与上方写作方向工作台共用同一份保存
            _dtxt = str(_r.get("本节方向") or "").strip()
            if _dtxt.lower() == "nan":
                _dtxt = ""
            _dkey = f"u_{_uid}"
            _old_dtxt = str(_dirs.get(_dkey, "") or "").strip()
            if _dtxt != _old_dtxt:
                _dirs_changed = True
                if _dtxt:
                    _dirs[_dkey] = _dtxt
                else:
                    _dirs.pop(_dkey, None)
        # 被删除的小节同时清理其小节方向
        for _old_uid in _old_sec_map:
            if _old_uid not in _used_sec_ids and _dirs.pop(f"u_{_old_uid}", None) is not None:
                _dirs_changed = True
        if _dirs_changed:
            project["wr_directions"] = _dirs
            try:
                storage.save_directions(STORE_PID, _dirs)
            except Exception:
                pass
        if json.dumps(_old_children, ensure_ascii=False, sort_keys=True) != json.dumps(_new_children, ensure_ascii=False, sort_keys=True):
            for _c in _draft:
                if str(_c.get("id")) == str(_sec_ch_id):
                    _c["children"] = _new_children
                    break
            st.session_state[_draft_key] = copy.deepcopy(_draft)
    else:
        st.info("当前草稿没有章节；请在上方章节表新增一行并填写章名（自动带一个默认小节）。")

    # 预览（使用草稿构建，但不影响已保存目录；提交后才真正生效）
    _norm_draft = kb.normalize_outline(_draft)
    _preview_rows = []
    if _norm_draft:
        _preview_plan = kb.build_plan({**project, "outline": _norm_draft}, page_limit=page_limit)
        for _pch in _preview_plan["chapters"]:
            for _pu in _pch["units"]:
                _preview_rows.append({
                    "章节": f"{_pch['no']} {_pch['title']}",
                    "编号": _pu["num"], "小节标题": _pu["title"], "页数": fmt_pages(_pu["pages"]),
                    "目标字数": f"{_pu['chars']:,}", "经验权重": _pu.get("weight", 1.0),
                    "建议子结构": "；".join(_pu.get("hint", [])[:5]),
                    "写作要点数": len(_pu["points"]),
                    "本节方向": "已填写" if str(_dirs.get(f"u_{_pu['id']}", "") or "").strip() else "—",
                })
    if _preview_rows:
        with st.expander("👀 修改后预览（草稿态，点击“完成修改”后才正式生效）", expanded=False):
            st.dataframe(pd.DataFrame(_preview_rows), hide_index=True, width="stretch")

    _dirty_now = outline_is_dirty(STORE_PID)
    if _dirty_now:
        st.warning("✏️ 目录有未提交修改：预览已按新目录计算，但正文生成与 Word 导出暂时锁定。请检查后点击下方「✅ 完成修改」。")
    else:
        st.success("✅ 当前目录已定稿：可到「⑥ 正文生成」生成正文。")
    _bc1, _bc2, _bc3 = st.columns([1.3, 1, 1.1])
    _commit_outline = _bc1.button("✅ 完成修改", type="primary", key=f"outline_commit_{pid_key}", width="stretch")
    _discard_outline = _bc2.button("↩️ 放弃未保存修改", key=f"outline_discard_{pid_key}", disabled=not _dirty_now, width="stretch")
    _can_reset_default = pid_key in [p.get("id") for p in kb.PROJECTS]
    _reset_outline = _bc3.button("🔄 恢复预置默认目录", key=f"outline_reset_{pid_key}",
                                 disabled=not _can_reset_default, width="stretch")
    if _commit_outline:
        _errs = []
        _nd = kb.normalize_outline(_draft)
        if not _nd:
            _errs.append("至少保留1章，且每章至少保留1个小节。")
        for _ci, _c in enumerate(_draft, 1):
            if not str(_c.get("title") or "").strip():
                _errs.append(f"第{_ci}章名称为空，请填写。")
            _kids = _c.get("children") or []
            if not _kids:
                _errs.append(f"第{_ci}章「{_c.get('title') or '未命名'}」没有小节，至少保留1个小节。")
            for _si, _u in enumerate(_kids, 1):
                if not str(_u.get("title") or "").strip():
                    _errs.append(f"第{_ci}章第{_si}个小节标题为空，请填写。")
        if len(_nd) != len([c for c in _draft if str(c.get("title") or "").strip()]):
            _errs.append("存在空章节或没有有效小节的章节，请删除或补全后再完成修改。")
        _chk_plan = kb.build_plan({**project, "outline": _nd}, page_limit=page_limit) if _nd else {"chapters": []}
        for _pch in _chk_plan.get("chapters", []):
            _fixed = sum(float(_u.get("manual_pages") or 0) for _u in _pch["units"])
            if _fixed > float(_pch["pages"]) + 0.01:
                _errs.append(f"第{_pch['no']}章手工指定的小节页数合计 {fmt_pages(_fixed)} 页，超过本章分配页数 {fmt_pages(_pch['pages'])} 页；请调小小节页数或留空自动分配。")
        if _errs:
            st.error("目录校验未通过：\n" + "\n".join("· " + e for e in _errs))
        else:
            # 章写作方向键按章节 id 从旧编号迁移到新编号，避免增删/重排后方向串章
            _old_plan_ch = plan.get("chapters") or []
            _old_no_by_id = {str(c.get("id")): str(c.get("no")) for c in _old_plan_ch}
            # 先基于旧方向快照重建章方向（避免章节互换/重排时 pop 覆盖串章），小节方向按 id 保留
            _dirs_old_snapshot = dict(_dirs)
            _dirs_new = {k: v for k, v in _dirs_old_snapshot.items() if not str(k).startswith("ch_")}
            for _ni, _nch in enumerate(_nd, 1):
                _oid = str(_nch.get("id"))
                _oldno = _old_no_by_id.get(_oid)
                _mv = _dirs_old_snapshot.get(f"ch_{_oldno}") if _oldno else None
                if _mv:
                    _dirs_new[f"ch_{_ni}"] = _mv
            _valid_uids = {str(_u["id"]) for _c in _nd for _u in _c.get("children", [])}
            for _k in list(_dirs_new.keys()):
                if str(_k).startswith("u_") and str(_k)[2:] not in _valid_uids:
                    _dirs_new.pop(_k, None)
            _dirs.clear()
            _dirs.update(_dirs_new)
            project["wr_directions"] = _dirs
            try:
                storage.save_directions(STORE_PID, _dirs)
            except Exception:
                pass
            project["outline"] = _nd
            try:
                storage.save_outline(STORE_PID, _nd)
            except Exception:
                pass
            st.session_state[_OUTLINE_DRAFT_KEY] = copy.deepcopy(_nd)
            st.session_state[_OUTLINE_BASE_KEY] = _canon_outline(_nd)
            for _k in list(st.session_state.keys()):
                if str(_k).startswith((f"outline_ch_editor_{STORE_PID}", f"outline_sec_editor_{STORE_PID}")):
                    st.session_state.pop(_k, None)
            st.success(f"✅ 目录修改已生效：共 {len(_nd)} 章、{sum(len(c['children']) for c in _nd)} 节。正文生成已解锁，可到⑥正文生成继续写。")
            st.rerun()
    if _discard_outline:
        _fresh = kb.outline_from_plan(kb.build_plan(project, page_limit=page_limit))
        st.session_state[_OUTLINE_DRAFT_KEY] = copy.deepcopy(_fresh)
        for _k in list(st.session_state.keys()):
            if str(_k).startswith((f"outline_ch_editor_{STORE_PID}", f"outline_sec_editor_{STORE_PID}")):
                st.session_state.pop(_k, None)
        st.rerun()
    if _reset_outline and _can_reset_default:
        _default_proj = kb.get_project(pid_key)
        if _default_proj:
            _def_plan = kb.build_plan(_default_proj, page_limit=page_limit)
            _def_outline = kb.outline_from_plan(_def_plan)
            st.session_state[_OUTLINE_DRAFT_KEY] = copy.deepcopy(_def_outline)
            for _k in list(st.session_state.keys()):
                if str(_k).startswith((f"outline_ch_editor_{STORE_PID}", f"outline_sec_editor_{STORE_PID}")):
                    st.session_state.pop(_k, None)
            st.warning("已把草稿恢复为预置默认目录（尚未生效）；请点击「✅ 完成修改」应用，或点「放弃未保存修改」取消。")
            st.rerun()
    st.caption("说明：章节页数仍按评分分值占比自动分配；章内小节页数留空时按经验权重自动分配，手工填写则优先采用。已有正文按稳定小节ID保存，修改标题/顺序/新增章节不会丢失正文；被删除小节的正文不再参与生成与导出。")

    st.download_button("⬇️ 下载目录与页数分配 CSV",
                       dfp.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{project['short']}_目录与页数分配.csv", mime="text/csv")
    if any(_dirs.values()):
        _dir_export = "\n\n".join(f"[{k}]\n{v}" for k, v in _dirs.items())
        st.download_button("⬇️ 下载章节写作方向 txt", _dir_export.encode("utf-8"),
                           file_name=f"{project['short']}_章节写作方向.txt", mime="text/plain")

# --------------------------------------------------------------------------- #
# ⑥ 正文生成（逐节生成 + 断点续跑）
# --------------------------------------------------------------------------- #
with t_gen:
    st.markdown("#### 正文生成（分批生成 · 每节落盘 · 断点续跑）")
    cfg = get_api_cfg()
    _outline_dirty_gen = outline_is_dirty(STORE_PID)
    llm_on = bool(cfg["api_key"] and cfg["base_url"] and cfg["model"]) and not _outline_dirty_gen
    all_units = [(ch, u) for ch in plan["chapters"] for u in ch["units"]]
    total_u = len(all_units)

    # 渲染计数前再次对齐磁盘断点（覆盖后台线程刚写入 / 其他标签页写入的内容）
    try:
        _disk_now = storage.load_sections(STORE_PID).get("sections", {})
        if _disk_now:
            storage.merge_sections(sections, _disk_now)
    except Exception:
        pass

    done_u = sum(1 for _, u in all_units if (sections.get(u["id"]) or {}).get("text"))
    total_chars = sum(writer.estimate_chars((sections.get(u["id"]) or {}).get("text", "")) for _, u in all_units)
    est_pages = total_chars / kb.CHARS_PER_PAGE

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("已生成小节", f"{done_u} / {total_u}")
    m2.metric("正文字数（估算）", f"{total_chars:,}")
    m3.metric("折合页数（估算）", f"{est_pages:.1f} / {plan['page_limit']:g}")
    tier_active = bool(llm_on and cfg.get("tier_enabled", True) and cfg.get("fast_model")
                       and cfg.get("fast_model") != cfg.get("model"))
    if _outline_dirty_gen:
        mode_label = "目录待完成修改（暂不可生成）"
    elif not llm_on:
        mode_label = "未配置接口（不可生成）"
    elif tier_active:
        mode_label = f"分层 · {cfg['model']}（主） + {cfg['fast_model']}（轻）"
    else:
        mode_label = f"大模型 · {cfg['model']}"
    m4.metric("生成模式", mode_label)

    if _outline_dirty_gen:
        st.error("⚠️ 目录有未提交修改，正文生成已暂时锁定。请先到「④ 目录与页数」下方点击「✅ 完成修改」（或点「放弃未保存修改」取消草稿），"
                 "确认目录定稿后再生成正文，避免旧目录返工。")
    elif not llm_on:
        st.error("尚未配置大模型接口，不能生成小节正文。请先在左侧「⚙️ 大模型接口设置」填写接口地址、模型名称和接口密钥；"
                 "目录、配页、资源表、导出与体检功能仍可使用。")
    elif tier_active:
        st.success(f"已配置大模型：{cfg['provider']} / 主模型 {cfg['model']} / 轻量模型 {cfg['fast_model']}（同一接口密钥；"
                   "通用管理类章节用轻量模型，核心方案类仍用主模型，失败自动降级）")
    elif cfg.get("tier_enabled", True) and not (cfg.get("fast_model") or "").strip():
        st.success(f"已配置大模型：{cfg['provider']} / {cfg['model']}（未填写轻量模型，全部章节暂用主模型）")
    else:
        st.success(f"已配置大模型：{cfg['provider']} / {cfg['model']}（模型分层未启用，全部章节用主模型）")

    if tier_active:
        _tier_fast = sum(1 for _ch, _u in all_units if writer.classify_tier(project, _ch, _u) == "fast")
        _tier_core = total_u - _tier_fast
        st.caption(f"模型分层预览：核心方案/技术类 {_tier_core} 节用主模型，通用管理类 {_tier_fast} 节用轻量模型"
                   f"（同一接口地址与密钥；轻量模型失败自动降级主模型）。当前并发 {cfg.get('workers', 3)} 路，自动智能分批。")

    if st.session_state.get(f"gh_err_{pid_key}"):
        _ghe = str(st.session_state.get(f"gh_err_{pid_key}"))
        st.warning("GitHub 云备份提示：" + _ghe[:400])
        if any(_k in _ghe for _k in ("403", "401", "权限", "令牌")):
            st.caption("排查：左侧「☁️ 断点云备份」→ 点「🔌 测试云端连接」；确认细粒度令牌选中 techbid-progress 且 Contents 为 Read and write；"
                       "私有/公开不影响权限。未修好也不影响正文生成，本地成品快照与 JSON 备份会继续保护正文。")
    elif st.session_state.get(f"gh_note_{pid_key}"):
        st.caption(str(st.session_state.get(f"gh_note_{pid_key}")))

    queue_key = f"gen_queue_{pid_key}"
    err_key = f"gen_err_{pid_key}"
    err_map_key = f"gen_err_map_{pid_key}"
    retry_key = f"gen_retry_{pid_key}"
    retry_done_key = f"gen_retry_done_{pid_key}"
    retry_note_key = f"gen_retry_note_{pid_key}"
    target_key = f"gen_target_{pid_key}"
    summary_key = f"gen_summary_{pid_key}"
    stats_key = f"model_stats_{pid_key}"

    stt = st.session_state.get(stats_key) or {}
    if stt.get("by_model"):
        rows = []
        total_cost = 0.0
        saved_cost = 0.0
        unknown_price = False
        for _m, _v in stt["by_model"].items():
            _cost = llm.estimate_cost(_m, _v.get("prompt_tokens", 0), _v.get("completion_tokens", 0))
            if _cost is None:
                unknown_price = True
                _cost_txt = "未内置单价"
            else:
                total_cost += _cost
                _cost_txt = f"¥{_cost:.3f}"
                if _m != cfg.get("model"):
                    _alt = llm.estimate_cost(cfg.get("model"), _v.get("prompt_tokens", 0),
                                             _v.get("completion_tokens", 0))
                    if _alt is not None:
                        saved_cost += max(0.0, _alt - _cost)
            rows.append({
                "模型": _m,
                "生成节数": _v.get("calls", 0),
                "输入 tokens": _v.get("prompt_tokens", 0),
                "输出 tokens": _v.get("completion_tokens", 0),
                "估算费用": _cost_txt,
                "失败降级节数": _v.get("fallback", 0),
            })
        with st.expander("📊 模型分层与费用统计（当前会话）", expanded=False):
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            if total_cost > 0:
                st.caption(f"累计估算费用约 ¥{total_cost:.2f}（按火山方舟公开在线推理单价估算，实际以账单为准"
                           + (f"；分层调用相比全部使用主模型预计节省约 ¥{saved_cost:.2f}" if saved_cost > 0.001 else "")
                           + ("；部分模型未内置单价未计入" if unknown_price else "") + "）。")
            else:
                st.caption("费用按火山方舟公开在线推理单价估算，未知模型不显示金额，实际以火山方舟账单为准。")
            if stt.get("fallback_count"):
                st.warning(f"有 {stt['fallback_count']} 节调用轻量模型失败，已自动降级为主模型完成。")
            if st.button("清空本会话调用统计", key=f"clear_stats_{pid_key}"):
                st.session_state.pop(stats_key, None)
                st.rerun()

    if st.session_state.get(retry_note_key):
        st.info(str(st.session_state.get(retry_note_key)))
    if st.session_state.get(summary_key):
        _sm = st.session_state[summary_key]
        if _sm.get("ok") == _sm.get("total"):
            st.success(f"✅ 本轮生成完成：{_sm['ok']}/{_sm['total']} 节，已全部保存。")
        else:
            st.warning(f"本轮生成结束：成功 {_sm.get('ok', 0)}/{_sm.get('total', 0)} 节。未成功的小节保持“未生成”，"
                       "再次点击“继续生成剩余”只会补生成它们，不会重写已完成内容。")
        if _sm.get("errors"):
            st.error("以下小节未成功（已自动跳过，可稍后重试）：\n\n" + "\n".join(f"- {e}" for e in _sm["errors"][:12]))

    labels = [f"{u['num']}{u['title']}" for _, u in all_units]
    id_by_label = {lab: u["id"] for lab, (_, u) in zip(labels, all_units)}
    unit_by_id = {u["id"]: (ch, u) for ch, u in all_units}

    pending_labels = [lab for lab, (_, u) in zip(labels, all_units) if not (sections.get(u["id"]) or {}).get("text")]
    queue = [i for i in (st.session_state.get(queue_key) or [])
             if i in unit_by_id and not (sections.get(i) or {}).get("text")] if llm_on else []
    st.session_state[queue_key] = queue
    running = bool(queue)
    export_pending_key = f"export_pending_{pid_key}"

    # 页面内 + 顶部跨标签页进度条：随时看清是否还在生成、当前批次与总进度
    inline_gen_slot = st.empty()

    def current_phase_label() -> str:
        if st.session_state.get(export_pending_key):
            return "正在自动补全缺失小节（补齐后自动生成完整 Word，缓存暂不删除）"
        if st.session_state.get(retry_done_key):
            return "正在自动补跑失败/超时小节"
        return "正在生成正文"

    def show_gen_progress(status_text: str, batch_done: int = 0, batch_total: int = 0,
                          global_too: bool = False):
        _done = sum(1 for _ch, _u in all_units if (sections.get(_u["id"]) or {}).get("text"))
        _pct = min(1.0, max(0.0, _done / max(1, total_u)))
        _batch_txt = f" ｜ 本批 {batch_done}/{batch_total} 节" if batch_total else ""
        _status = str(status_text)

        def _paint(slot):
            with slot.container():
                st.markdown(f"**📊 总体生成进度：{_done} / {total_u} 节（{_pct * 100:.0f}%）**")
                st.progress(_pct)
                st.caption(f"状态：{_status}{_batch_txt}")

        _paint(inline_gen_slot)
        if global_too:
            _paint(global_gen_slot)

    if queue:
        show_gen_progress(current_phase_label(), global_too=True)
    else:
        _done_idle = sum(1 for _ch, _u in all_units if (sections.get(_u["id"]) or {}).get("text"))
        if _done_idle >= total_u and total_u > 0:
            show_gen_progress("✅ 全部小节已生成完成，可前往「⑦ 审标与导出」生成 Word")
        elif not llm_on:
            show_gen_progress("⏸ 未配置大模型接口，暂不能生成")
        else:
            show_gen_progress(f"⏸ 当前未在生成，还剩 {max(0, total_u - _done_idle)} 节待生成")
        global_gen_slot.empty()

    c_sel, c_btn = st.columns([2.4, 1])
    with c_sel:
        picked = st.multiselect("选择要生成的小节（可搜索）", options=labels, default=pending_labels[:1],
                                key=f"picked_{pid_key}", placeholder="输入关键词搜索小节，如：质量、进度、防水")
    with c_btn:
        st.write("")
        st.write("")
        go_sel = st.button("🚀 生成所选小节", width="stretch", disabled=running or not llm_on)
        go_all = st.button(f"▶️ 继续生成剩余（{len(pending_labels)} 节）", type="primary", width="stretch",
                           disabled=(not pending_labels) or running or not llm_on)
    st.caption("提速与防断线机制：按小节篇幅智能分批（短节约5节、常规约4节、长节约3节）并按左侧并发数同时生成，"
               "每节完成即落盘并刷新；失败小节先跳过、主队列结束后自动补跑一轮。生成期间请勿关闭页面；"
               "若断线/刷新，重新打开后只补剩余小节。完整导出 Word 后默认自动清理断点缓存。")

    def cloud_push_now():
        """把当前工作区磁盘断点上传 GitHub（带 SHA 乐观锁）；返回错误字符串或 None。"""
        if not gh_enabled:
            return None
        try:
            with _GH_LOCK:
                _cur_data = storage.load_sections(STORE_PID)
                cur = _cur_data.get("sections", {})
                _local_updated = int(_cur_data.get("updated") or 0)
                _sha_key = _gh_sha_state_key(_gh_path)
                _expected_sha = st.session_state.get(_sha_key)  # 未同步过时默认 None：仅允许创建新文件，不覆盖未知云端内容
                _res = gh_backup.push_sections_meta(
                    gh_cfg, _gh_path, cur, pid_key,
                    local_updated=_local_updated, expected_sha=_expected_sha)
                st.session_state[_sha_key] = _res.get("content_sha")
            return None
        except Exception as e:  # noqa
            return str(e)

    BATCH_SECONDS = 240

    def batch_size_for(ids):
        """按小节平均目标字数决定单批数量：短节多带、长节少带，减少 rerun 次数又不超单批时限。"""
        sample = [int(unit_by_id[i][1].get("chars") or 1500) for i in ids[:6] if i in unit_by_id]
        avg = (sum(sample) / len(sample)) if sample else 1500
        if avg <= 1200:
            base = 5
        elif avg <= 1800:
            base = 4
        else:
            base = 3
        workers = max(2, min(4, int(cfg.get("workers", 3))))
        return max(1, min(base, workers + 2, len(ids)))

    def record_model_meta(meta):
        """在主线程汇总每个模型的调用节数、token 与降级情况（供费用估算）。"""
        if not isinstance(meta, dict):
            return
        model = meta.get("model_used") or cfg.get("model") or "未知模型"
        usage = meta.get("usage") or {}
        data = st.session_state.get(stats_key) or {"by_model": {}, "fallback_count": 0, "sections": 0}
        ent = data["by_model"].setdefault(model, {
            "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "fallback": 0,
        })
        ent["calls"] += 1
        ent["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        ent["completion_tokens"] += int(usage.get("completion_tokens") or 0)
        if meta.get("fallback"):
            ent["fallback"] += 1
            data["fallback_count"] = int(data.get("fallback_count") or 0) + 1
        data["sections"] = int(data.get("sections") or 0) + 1
        st.session_state[stats_key] = data

    def run_batch(todo):
        """生成一小批小节，每节完成即写盘；返回 (完成数, [(uid,错误)], [失败uid])。"""
        _store_pid = STORE_PID
        show_gen_progress(current_phase_label(), 0, len(todo), global_too=True)
        errs = []
        failed_ids = []
        done_n = 0

        def one(ch, u):
            last_err = None
            for attempt in range(2):
                try:
                    cfg_call = dict(cfg)
                    meta = {}
                    cfg_call["_meta"] = meta
                    text, src = writer.generate_section(project, ch, u, cfg_call)
                    if text and text.strip():
                        # v1.17：正文写完后自动核验并修正法律/标准规范编号与中文名称（必要时查工标网/轻量AI复核）
                        try:
                            _std_res = standards.auto_correct_text(
                                text, direction=project.get("industry_direction") or "", cfg=cfg_call,
                                online=True, use_ai=True, compact=bool(project.get("is_dark", True)))
                            text = _std_res.get("text") or text
                            meta["std_audit"] = {
                                "fixed": len(_std_res.get("fixed") or []),
                                "pending": len(_std_res.get("pending") or []),
                                "details": (_std_res.get("fixed") or [])[:12],
                                "updated": int(time.time()),
                            }
                        except Exception as _se:  # noqa
                            meta["std_audit"] = {"fixed": 0, "pending": 0, "details": [], "error": str(_se)[:120]}
                        if not storage.save_section(_store_pid, u["id"], text, src,
                                                     meta={"std_audit": meta.get("std_audit")}):
                            raise RuntimeError("断点写入磁盘失败（存储目录不可写）")
                        return u["id"], text, src, meta
                    last_err = RuntimeError("模型返回空内容")
                except Exception as e:  # noqa
                    last_err = e
                if attempt + 1 < 2:
                    time.sleep(min(3 * (attempt + 1), 8))
            raise last_err if last_err else RuntimeError("生成失败")

        workers = max(1, min(4, int(cfg.get("workers", 3)), len(todo)))
        ex = ThreadPoolExecutor(max_workers=workers)
        futs = {ex.submit(one, ch, u): u for ch, u in todo}
        pending_futs = set(futs.keys())
        deadline = time.time() + BATCH_SECONDS
        try:
            while pending_futs:
                remain = deadline - time.time()
                if remain <= 0:
                    for fut in pending_futs:
                        u = futs[fut]
                        msg = f"超过 {BATCH_SECONDS} 秒未返回，已跳过并转入补跑"
                        errs.append((u["id"], msg))
                        failed_ids.append(u["id"])
                    break
                done_set, pending_futs = wait(pending_futs, timeout=min(5.0, remain), return_when=FIRST_COMPLETED)
                for fut in done_set:
                    u = futs[fut]
                    try:
                        uid, text, src, meta = fut.result()
                        sections[uid] = {"text": text, "source": src}
                        if isinstance(meta.get("std_audit"), dict):
                            sections[uid]["std_audit"] = meta["std_audit"]
                        record_model_meta(meta)
                    except Exception as e:  # noqa
                        errs.append((u["id"], str(e)))
                        failed_ids.append(u["id"])
                    done_n += 1
                    show_gen_progress(f"{current_phase_label()}｜最近：{u['num']}{u['title']}",
                                      done_n, len(todo), global_too=True)
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        # 云备份改为每批完成由主线程按顺序上传一次，避免多线程同时写同一文件造成冲突和冗余提交
        if gh_enabled and done_n > 0:
            _gerr = cloud_push_now()
            if _gerr:
                st.session_state[f"gh_err_{pid_key}"] = "云备份上传失败：" + _gerr
            else:
                st.session_state.pop(f"gh_err_{pid_key}", None)
        for uid in [u["id"] for _, u in todo]:
            if (sections.get(uid) or {}).get("text"):
                st.session_state.pop(f"ta_{pid_key}_{uid}", None)
        return done_n, errs, failed_ids

    # 按钮：入队（不直接跑完，统一走下面的分批自动推进）
    start_ids = None
    if go_sel:
        if picked:
            start_ids = [id_by_label[x] for x in picked]
    elif go_all and pending_labels:
        start_ids = [id_by_label[x] for x in pending_labels]
    if start_ids is not None:
        start_ids = [i for i in start_ids if i in unit_by_id and not (sections.get(i) or {}).get("text")]
        if start_ids:
            st.session_state[queue_key] = list(start_ids)
            st.session_state[target_key] = list(start_ids)
            st.session_state[err_key] = []
            st.session_state[err_map_key] = {}
            st.session_state[retry_key] = []
            st.session_state[retry_done_key] = False
            st.session_state.pop(retry_note_key, None)
            st.session_state.pop(summary_key, None)
            queue = list(start_ids)
        else:
            st.info("所选小节均已生成，无需重复生成。")

    # 自动智能分批推进：短节多节/批、长节少节/批 → 按并发数同时生成 → 落盘 → rerun 续下一批
    if queue and llm_on:
        _bs = batch_size_for(queue)
        batch_ids, rest = queue[:_bs], queue[_bs:]
        todo = [(unit_by_id[i][0], unit_by_id[i][1]) for i in batch_ids]
        _ok, _errs, _failed = run_batch(todo)
        emap = dict(st.session_state.get(err_map_key) or {})
        for uid, msg in _errs:
            emap[uid] = msg
        for uid in batch_ids:
            if (sections.get(uid) or {}).get("text"):
                emap.pop(uid, None)
        st.session_state[err_map_key] = emap
        # 每批完成立即同步会话顶层快照 + 本地成品快照（即使会话嵌套 sections 或断点文件被清，也能恢复）
        _draft_now = section_snapshot(sections)
        if _draft_now:
            st.session_state[f"draft_sections_{pid_key}"] = _draft_now
            try:
                storage.save_final_sections(STORE_PID, sections)
            except Exception:
                pass
        if _failed:
            deferred = list(dict.fromkeys((st.session_state.get(retry_key) or []) + list(_failed)))
            st.session_state[retry_key] = [i for i in deferred if not (sections.get(i) or {}).get("text")]
        st.session_state[queue_key] = rest
        if rest:
            st.rerun()
        else:
            targets = st.session_state.get(target_key) or batch_ids
            retry_ids = [i for i in (st.session_state.get(retry_key) or [])
                         if i in unit_by_id and not (sections.get(i) or {}).get("text")]
            if retry_ids and not st.session_state.get(retry_done_key):
                st.session_state[queue_key] = retry_ids
                st.session_state[retry_key] = []
                st.session_state[retry_done_key] = True
                st.session_state[retry_note_key] = (
                    f"主队列已完成；检测到 {len(retry_ids)} 个失败/超时小节，正在自动补跑一轮（仅补这些未完成小节）…")
                st.rerun()
            else:
                ok_total = sum(1 for uid in targets if (sections.get(uid) or {}).get("text"))
                errors = [f"{unit_by_id[uid][1]['num']}{unit_by_id[uid][1]['title']}：{msg}"
                          for uid, msg in emap.items() if uid in targets and not (sections.get(uid) or {}).get("text")]
                st.session_state[summary_key] = {"ok": ok_total, "total": len(targets), "errors": errors}
                st.session_state[queue_key] = []
                st.session_state[retry_key] = []
                st.session_state.pop(retry_note_key, None)
                st.rerun()

    # 数据管理：备份 / 恢复 / 清空
    restore_note_key = f"restore_note_{pid_key}"
    if st.session_state.get(restore_note_key):
        st.success(st.session_state[restore_note_key])
    with st.expander("💾 已保存正文管理（备份 / 恢复 / 清空）", expanded=False):
        saved = None
        try:
            saved = storage.load_sections(STORE_PID)
        except Exception:
            pass
        saved_final = None
        try:
            saved_final = storage.load_final_sections(STORE_PID)
        except Exception:
            pass
        saved_n = sum(1 for v in (saved or {}).get("sections", {}).values() if v.get("text"))
        final_n = sum(1 for v in (saved_final or {}).get("sections", {}).values() if v.get("text"))
        session_n = len(section_snapshot(sections))
        st.caption(f"当前会话已载入 {session_n} 个小节正文；磁盘断点 {saved_n} 节，本地成品快照 {final_n} 节。"
                   "刷新页面会自动从本地成品快照恢复；导出完整技术标后只清理仓库断点，本地成品快照保留用于再次导出。")
        if gh_enabled:
            g1, g2 = st.columns(2)
            if g1.button("☁️ 立即备份到 GitHub", key=f"gh_push_now_{pid_key}", width="stretch"):
                _gerr = cloud_push_now()
                if _gerr:
                    st.error("云备份失败：" + _gerr)
                else:
                    st.success(f"已上传 {session_n} 个小节到 {gh_cfg['repo']}（{gh_cfg['branch']}）。")
            if g2.button("🔄 从 GitHub 拉取断点（按时间戳取较新）", key=f"gh_pull_now_{pid_key}", width="stretch"):
                try:
                    _changed, _note = sync_cloud_sections(pid_key, sections, gh_cfg, _gh_path, store_pid=STORE_PID)
                    st.session_state[_gh_sync_key] = True
                    st.session_state.pop(f"gh_err_{pid_key}", None)
                    st.session_state[f"gh_note_{pid_key}"] = _note
                    st.session_state[restore_note_key] = _note
                    st.rerun()
                except Exception as e:  # noqa
                    st.error(f"拉取失败：{e}")
        else:
            st.caption("提示：未启用 GitHub 云备份。Streamlit 云端重新部署/重启会清空服务器断点文件，建议在左侧「☁️ 断点云备份」配置一个私有备份仓库。")
        b1, b2, b3 = st.columns(3)
        _snap_for_backup = section_snapshot(sections)
        backup = json.dumps({"project": pid_key, "sections": _snap_for_backup,
                             "plan": plan}, ensure_ascii=False, indent=1).encode("utf-8")
        b1.download_button(f"⬇️ 备份已生成正文（JSON，{len(_snap_for_backup)} 节）", backup,
                           file_name=f"{project['short']}_正文备份.json",
                           mime="application/json", width="stretch")
        up_restore = b2.file_uploader("恢复备份（JSON）", type=["json"], key=f"restore_up_{pid_key}")
        if up_restore is not None and b2.button("♻️ 恢复并合并到当前项目", key=f"restore_btn_{pid_key}"):
            try:
                obj = json.loads(up_restore.getvalue().decode("utf-8"))
                sec_norm, _diag = normalize_backup_sections(obj)
                if sec_norm:
                    n_before = len(section_snapshot(sections))
                    storage.merge_sections(sections, sec_norm)
                    st.session_state["sections"][pid_key] = sections
                    merged = section_snapshot(sections)
                    storage.save_all_sections(STORE_PID, sections)
                    storage.save_final_sections(STORE_PID, sections)
                    st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(merged)
                    st.session_state[f"export_sections_{pid_key}"] = copy.deepcopy(merged)
                    n_ok = len(merged)
                    st.session_state[restore_note_key] = (
                        f"✅ 备份恢复完成：文件解析出 {len(sec_norm)} 节，当前共 {n_ok} 节正文（新增 {max(0, n_ok - n_before)} 节），已写入本地断点与成品快照。")
                    st.rerun()
                else:
                    st.warning("未在备份文件中解析到正文，已取消恢复。诊断信息：" + _diag +
                               "。常见原因：该 JSON 是在正文为 0 节时点击“备份已生成正文”导出的（里面只有目录计划 plan，没有正文）；"
                               "请确认正文生成完成后重新下载备份，或直接上传正确的备份 JSON。")
            except Exception as e:  # noqa
                st.error(f"恢复失败：{e}")
        if b3.button("🧹 清理本项目分节缓存（本地+云端）", key=f"clear_btn_{pid_key}", width="stretch"):
            _cres = cleanup_project_cache(pid_key, gh_cfg if gh_enabled else None,
                                           drop_session=False, clear_final=True, workspace_id=WORKSPACE_ID)
            st.session_state["sections"][pid_key] = {}
            st.session_state.pop(f"draft_sections_{pid_key}", None)
            st.session_state.pop(f"export_sections_{pid_key}", None)
            st.session_state[queue_key] = []
            st.session_state[target_key] = []
            st.session_state.pop(summary_key, None)
            st.session_state.pop(err_key, None)
            st.session_state.pop(restore_note_key, None)
            for k in [k for k in st.session_state.keys() if str(k).startswith(f"ta_{pid_key}_")]:
                st.session_state.pop(k, None)
            if _cres.get("note"):
                st.warning("清理完成，但有以下提示：" + str(_cres["note"]))
            else:
                st.success("已清理本项目本地分节断点、成品快照" + ("和云端断点文件" if gh_enabled else "") + "。")
            st.rerun()
        with st.expander("🧹 清空当前工作区历史缓存（本地 + 云端）", expanded=False):
            st.caption("只删除当前工作区所有项目的分节断点、本地成品快照与图纸缓存，不影响其他编制人的工作区，也不影响已经下载到电脑的 Word 技术标。")
            _confirm_all = st.checkbox("我确认清空当前工作区的本地与云端分节缓存", key=f"confirm_clear_all_{pid_key}")
            if st.button("清空当前工作区历史缓存", disabled=not _confirm_all, key=f"clear_all_btn_{pid_key}"):
                _cres_all = cleanup_all_cache(gh_cfg if gh_enabled else None, workspace_id=WORKSPACE_ID)
                st.session_state[queue_key] = []
                st.session_state[target_key] = []
                st.session_state.pop(summary_key, None)
                st.session_state.pop(err_key, None)
                _msg = f"已清理本地缓存文件 {_cres_all.get('local_n', 0)} 个"
                if gh_enabled:
                    _msg += f"、云端断点文件 {len(_cres_all.get('cloud_paths') or [])} 个"
                if _cres_all.get("note"):
                    st.warning(_msg + "；提示：" + str(_cres_all["note"]))
                else:
                    st.success(_msg + "。")
                st.rerun()

    # 进度一览
    prog_rows = []
    for ch in plan["chapters"]:
        n = len(ch["units"])
        d = sum(1 for u in ch["units"] if (sections.get(u["id"]) or {}).get("text"))
        prog_rows.append({"章节": f"{ch['no']} {ch['title']}", "已生成/小节数": f"{d}/{n}", "完成率": f"{d / max(1, n) * 100:.0f}%"})
    st.dataframe(pd.DataFrame(prog_rows), hide_index=True, width="stretch")

    st.markdown("##### 分小节编辑（可直接修改后自动保存到当前会话）")
    for ch in plan["chapters"]:
        with st.expander(f"{ch['no']} {ch['title']}（{fmt_pages(ch['pages'])} 页）", expanded=False):
            for u in ch["units"]:
                item = sections.get(u["id"]) or {}
                text = item.get("text", "")
                src_tag = {"llm": "🤖 大模型生成", "offline": "📝 历史草稿", "manual": "✍️ 人工编辑"}.get(item.get("source", ""), "⬜ 未生成")
                _sa = item.get("std_audit") if isinstance(item.get("std_audit"), dict) else None
                _sa_tag = ""
                if _sa:
                    _sa_tag = f" · 🧭 规范自动核验：已修正 {int(_sa.get('fixed') or 0)} 处" + (f"，{int(_sa.get('pending') or 0)} 处待人工" if _sa.get("pending") else "")
                st.markdown(f"**{u['num']}{u['title']}**  · 目标 {u['chars']:,} 字 / {fmt_pages(u['pages'])} 页 · {src_tag} · 当前 {writer.estimate_chars(text):,} 字{_sa_tag}")
                with st.popover("查看写作要点 / 建议子结构") if hasattr(st, "popover") else st.container():
                    if u.get("hint"):
                        st.write("**建议子结构：** " + "；".join(u["hint"]))
                    st.write("**写作要点：**")
                    for p in u["points"]:
                        st.write("- " + p)
                new_text = st.text_area(f"正文_{u['id']}", value=text, height=240,
                                        key=f"ta_{pid_key}_{u['id']}", label_visibility="collapsed",
                                        placeholder="未生成：可点击上方按钮生成，或在这里直接粘贴/撰写正文")
                if new_text != text:
                    ns = "manual" if new_text else item.get("source", "")
                    sections[u["id"]] = {"text": new_text, "source": ns}
                    try:
                        storage.save_section(STORE_PID, u["id"], new_text, ns)
                    except Exception:
                        pass
                    _snap_edit = section_snapshot(sections)
                    if _snap_edit:
                        st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(_snap_edit)
                        st.session_state[f"export_sections_{pid_key}"] = copy.deepcopy(_snap_edit)
                        try:
                            storage.save_final_sections(STORE_PID, sections)
                        except Exception:
                            pass
                    else:
                        st.session_state.pop(f"draft_sections_{pid_key}", None)
                        st.session_state.pop(f"export_sections_{pid_key}", None)
                        try:
                            storage.clear_final_sections(STORE_PID)
                        except Exception:
                            pass

# --------------------------------------------------------------------------- #
# ⑤ 资源与进度（v1.16：可编辑资源表 + 施工平面图上传 + 危大AI复核）
# --------------------------------------------------------------------------- #
with t_res:
    st.markdown("#### 施工资源计划与进度横道图")
    st.caption("以下设备、仪器、劳动力、目标表均支持直接增删改行，并可通过「批量加行」上传表格截图或粘贴文字自动加入（重复项自动过滤并提示）；修改自动保存到当前工作区，导出 Word 时优先采用你的版本。")

    _cfg_res = get_api_cfg()
    _res_llm_on = bool(_cfg_res["api_key"] and _cfg_res["base_url"] and _cfg_res["model"])

    # ============ 1. 施工平面布置图上传与 AI 解读 ============
    st.markdown("##### 1. 施工平面布置图上传与 AI 识别（DWG / DXF / PDF / CAD 文字包 ZIP）")
    _pd = project.get("plan_drawing") or {}
    st.caption("技术标需要施工总平面布置图作为施工部署依据。推荐上传：总平面布置图（含图签、指北针、出入口、场内道路、加工区/堆场、临设、塔吊、临水临电、消防）/ 单体平面图；"
               "AI 会先给总概况和布置说明，再列出需要你确认的问题，回答后重新解读，结果自动进入相关章节正文。")
    with st.expander("📤 上传平面图 / 查看解析与 AI 问答", expanded=not bool(_pd)):
        _up_plans = st.file_uploader(
            "上传施工平面布置图文件（可多选；图片截图无法自动识别文字，请转 PDF 或使用 CAD 文字包 ZIP）",
            type=["pdf", "dwg", "dxf", "zip", "txt"], accept_multiple_files=True,
            key=f"plan_upload_{pid_key}")
        _pd_notes = st.text_area(
            "图纸补充说明 / 现场条件（推荐填写：场地形状、周边道路、拟设出入口、可用临设位置、塔吊位置、临水临电接入点、需注意的周边建筑/管线等）",
            value=str(_pd.get("extra_notes") or ""), height=100, key=f"plan_notes_{pid_key}",
            placeholder="例如：场地南侧为城市主干道，设1个主出入口和1个次出入口；北侧有一栋既有教学楼距基坑约8m；施工临设拟布置在场地东侧空地……")
        _pc1, _pc2, _pc3 = st.columns([1, 1.25, 0.8])
        _parse_plan_click = _pc1.button("📐 解析上传文件", key=f"parse_plan_{pid_key}", width="stretch",
                                        disabled=not bool(_up_plans))
        _ai_plan_click = _pc2.button("🤖 AI 识别并生成布置要点", key=f"ai_plan_{pid_key}", width="stretch",
                                     disabled=not _res_llm_on)
        _clear_plan_click = _pc3.button("🗑️ 清除平面图数据", key=f"clear_plan_{pid_key}", width="stretch",
                                        disabled=not bool(_pd))
        if not _res_llm_on:
            st.caption("未配置大模型接口：可先上传解析图纸文字；配置接口后点击 AI 识别并生成布置要点与待确认问题。")
        if _parse_plan_click and _up_plans:
            with st.spinner("正在解析平面图（PDF/DWG/DXF/CAD文字包）…"):
                _res_an = plan_drawing.analyze_files([{"name": f.name, "data": f.getvalue()} for f in _up_plans])
            if not _res_an.get("ok"):
                st.error("未能从上传文件中解析出图纸文字。请检查文件是否为可提取文字的 PDF/DWG/DXF，或查看下方提示。")
            for _w in _res_an.get("warnings", []):
                st.warning(_w)
            if _res_an.get("ok"):
                _pd = dict(_pd or {})
                _pd.update({"analysis": _res_an["analysis"], "files": _res_an.get("files", []),
                            "warnings": _res_an.get("warnings", []), "extra_notes": _pd_notes})
                project["plan_drawing"] = _pd
                try:
                    storage.save_plan_drawing(STORE_PID, _pd)
                except Exception:
                    pass
                st.success(f"已解析并保存平面图：{len(_res_an.get('files', []))} 个文件、{len((_res_an.get('analysis') or {}).get('sheets', []))} 张图纸。")
                st.rerun()
        if _clear_plan_click:
            project["plan_drawing"] = None
            try:
                storage.clear_plan_drawing(STORE_PID)
            except Exception:
                pass
            st.rerun()

        _pd = project.get("plan_drawing") or _pd or {}
        _pd_an = _pd.get("analysis") or {}
        if _pd_an:
            _pd_overview = _pd_an.get("ai_overview") or drawings.build_overview(_pd_an) or _pd_an.get("summary") or ""
            if _pd_overview:
                st.markdown("**📌 图纸总概况（本次上传平面图）**")
                st.info(_pd_overview)
            for _w in _pd.get("warnings") or []:
                st.warning(_w)
            st.caption("已解析文件：" + "、".join(str(f.get("name", "")) for f in (_pd.get("files") or _pd_an.get("files") or [])[:12]))
            if _ai_plan_click:
                if not (_pd_notes.strip() or _pd_an):
                    st.warning("请先上传平面图并填写补充说明，再让 AI 识别。")
                else:
                    with st.spinner("AI 正在识别施工平面布置图并生成布置说明与待确认问题（约20～60秒）…"):
                        try:
                            _qa_now = list(_pd.get("qa") or [])
                            _interp = plan_drawing.ai_interpret(_pd_an, project, _cfg_res, _pd_notes, qa=_qa_now)
                            _pd["interpretation"] = _interp
                            _pd["extra_notes"] = _pd_notes
                            project["plan_drawing"] = _pd
                            try:
                                storage.save_plan_drawing(STORE_PID, _pd)
                            except Exception:
                                pass
                            st.success("AI 已完成平面图解读。请查看下方“待确认问题”，补充回答后再点“保存问答并重新解读”，结果会更贴合现场。")
                            st.rerun()
                        except Exception as _e:  # noqa
                            st.error(f"平面图 AI 识别失败：{str(_e)[:260]}")
        elif _pd_notes.strip() and _ai_plan_click:
            st.info("未解析到图纸文字，将仅依据你的补充说明让 AI 生成初步布置要点与问题。")
            with st.spinner("AI 正在根据补充说明生成平面布置要点与待确认问题…"):
                try:
                    _interp = plan_drawing.ai_interpret({}, project, _cfg_res, _pd_notes, qa=list(_pd.get("qa") or []))
                    _pd = dict(_pd or {})
                    _pd["interpretation"] = _interp
                    _pd["extra_notes"] = _pd_notes
                    project["plan_drawing"] = _pd
                    storage.save_plan_drawing(STORE_PID, _pd)
                    st.rerun()
                except Exception as _e:  # noqa
                    st.error(f"AI 识别失败：{str(_e)[:260]}")

        _pd = project.get("plan_drawing") or _pd or {}
        _interp = _pd.get("interpretation") or {}
        if isinstance(_interp, dict) and any(_interp.get(k) for k in ("site_overview", "layout_description", "deployment_advice", "logistics_and_access")):
            st.markdown("**🤖 AI 平面图解读结果**")
            if _interp.get("site_overview"):
                st.markdown("**总概况**")
                st.write(_interp.get("site_overview"))
            if _interp.get("layout_description"):
                st.markdown("**施工总平面布置说明**")
                st.write(_interp.get("layout_description"))
            if _interp.get("deployment_advice"):
                st.markdown("**施工部署与流水段建议**")
                st.write(_interp.get("deployment_advice"))
            if _interp.get("logistics_and_access"):
                st.markdown("**场内运输、吊装与交通组织**")
                st.write(_interp.get("logistics_and_access"))
            if _interp.get("hazards_focus"):
                st.markdown("**平面布置相关风险关注**")
                st.markdown("\n".join("- " + str(x) for x in _interp.get("hazards_focus")[:10]))
            _questions = [str(q) for q in (_interp.get("questions") or []) if str(q).strip()]
            _qa_existing = {str(x.get("q")): str(x.get("a") or "") for x in (_pd.get("qa") or []) if isinstance(x, dict)}
            _ans_inputs = []
            if _questions:
                st.markdown("**❓ AI 需要你确认的问题（回答越具体，重解读越准）**")
                for _qi, _q in enumerate(_questions[:10]):
                    _qhash = hashlib.md5(_q.encode("utf-8")).hexdigest()[:8]
                    _aval = st.text_area(f"问题 {_qi + 1}：{_q}", value=_qa_existing.get(_q, ""),
                                         height=68, key=f"plandwg_ans_{pid_key}_{_qi}_{_qhash}",
                                         placeholder="请结合现场实际回答；确实不知道可填“待现场核实”")
                    _ans_inputs.append({"q": _q, "a": _aval})
            _ans_notes = st.text_area("补充/修正 AI 的布置要点（可选，重解读时生效）",
                                      value=str(_pd.get("extra_notes") or ""), height=80,
                                      key=f"plan_notes2_{pid_key}")
            _rcol1, _rcol2 = st.columns([1.3, 1])
            if _rcol1.button("💾 保存问答并用新信息重新解读", key=f"replan_{pid_key}", width="stretch",
                             disabled=not _res_llm_on):
                _qa_merged = plan_drawing.merge_answers(_pd, _ans_inputs)
                _pd["qa"] = _qa_merged
                _pd["extra_notes"] = _ans_notes
                with st.spinner("AI 正在结合你的回答重新解读平面图…"):
                    try:
                        _interp2 = plan_drawing.ai_interpret(_pd_an, project, _cfg_res, _ans_notes, qa=_qa_merged)
                        _pd["interpretation"] = _interp2
                        project["plan_drawing"] = _pd
                        storage.save_plan_drawing(STORE_PID, _pd)
                        st.success("已保存回答并更新平面图解读，相关章节写作时将自动引用。")
                        st.rerun()
                    except Exception as _e:  # noqa
                        st.error(f"重新解读失败：{str(_e)[:260]}")
            if _rcol2.button("💾 仅保存我的回答（不重新解读）", key=f"save_plan_qa_{pid_key}", width="stretch"):
                _pd["qa"] = plan_drawing.merge_answers(_pd, _ans_inputs)
                _pd["extra_notes"] = _ans_notes
                project["plan_drawing"] = _pd
                storage.save_plan_drawing(STORE_PID, _pd)
                st.success("已保存回答，下次生成正文时会作为已确认现场条件引用。")
        elif _pd and not _res_llm_on:
            st.caption("已保存图纸解析结果；配置大模型接口后可点击「AI 识别并生成布置要点」。")

    # ============ 2~5. 可编辑资源表与进度横道图 ============
    def _clean_cell(v):
        try:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return ""
        except Exception:
            pass
        if hasattr(v, "item"):
            try:
                v = v.item()
            except Exception:
                pass
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v

    def _rows_from_df(df):
        rows = []
        for r in df.astype(object).where(pd.notna(df), "").values.tolist():
            rows.append([_clean_cell(x) for x in r])
        return rows

    def _render_resource_editor(key: str, title_md: str, default_getter, height: int = 360):
        _default = default_getter(project)
        _spec = tables.get_table(project, key)
        _cols = _spec["columns"]
        _df = pd.DataFrame(_spec["rows"], columns=_cols)
        _cfg_cols = {}
        if _cols and _cols[0] == "序号":
            _cfg_cols[_cols[0]] = st.column_config.NumberColumn("序号", disabled=True, width="small")
        _imp_flash = st.session_state.pop(f"res_imp_msg_{pid_key}_{key}", None)
        if _imp_flash:
            st.success(_imp_flash)
        _edited = st.data_editor(
            _df, key=f"res_editor_{pid_key}_{key}", num_rows="dynamic", hide_index=True,
            width="stretch", height=height, column_config=_cfg_cols or None)
        _edited_rows = _rows_from_df(_edited)
        for _i, _row in enumerate(_edited_rows):
            if _cols and _cols[0] == "序号" and str(_row[0]).strip() == "":
                _row[0] = _i + 1
        _cur_rows = _rows_from_df(_df)
        if json.dumps(_edited_rows, ensure_ascii=False, sort_keys=True) != json.dumps(_cur_rows, ensure_ascii=False, sort_keys=True):
            _ct = dict(project.get("custom_tables") or {})
            _ct[key] = {"columns": _cols, "rows": _edited_rows}
            project["custom_tables"] = _ct
            try:
                storage.save_tables(STORE_PID, _ct)
            except Exception:
                pass
        # v1.17：图片OCR / 粘贴文本自动加行（自动去重并提示）
        with st.expander("📥 批量加行：上传表格图片识别，或粘贴文字自动加入（重复项自动过滤）", expanded=False):
            st.caption("支持 PNG/JPG 表格截图识别表格文字；也可直接复制 Excel、Word、网页表格文字粘贴。"
                       "同名同型号的设备/仪器、同工种、同目标维度会自动判为重复并跳过，不会覆盖已有行。")
            _imp_up = st.file_uploader("上传表格截图 / 照片（PNG / JPG / BMP / WEBP）",
                                       type=["png", "jpg", "jpeg", "bmp", "webp"],
                                       key=f"res_imp_img_{pid_key}_{key}", accept_multiple_files=False)
            _ic1, _ic2 = st.columns([1.1, 1.8])
            _ocr_click = _ic1.button("🔍 先识别图片文字", key=f"res_imp_ocr_{pid_key}_{key}", width="stretch",
                                     disabled=_imp_up is None)
            if _imp_up is None:
                _ic2.caption("先上传图片并识别文字；识别结果会填入下面文本框，可先核对修改再导入。")
            if _ocr_click and _imp_up is not None:
                with st.spinner("正在识别图片中的表格文字…"):
                    try:
                        _ocr_txt = table_import.ocr_image(_imp_up.getvalue())
                        st.session_state[f"res_imp_text_{pid_key}_{key}"] = _ocr_txt
                        st.session_state[f"res_imp_ocr_note_{pid_key}_{key}"] = "已识别图片文字，请核对下方文本后点击「解析并加入表格」。"
                        st.rerun()
                    except Exception as _oe:  # noqa
                        st.error(str(_oe))
            if st.session_state.get(f"res_imp_ocr_note_{pid_key}_{key}"):
                st.success(st.session_state.pop(f"res_imp_ocr_note_{pid_key}_{key}"))
            _imp_txt = st.text_area("或直接粘贴表格文字（每行一条；列之间用空格、制表符或竖线分隔）",
                                    key=f"res_imp_text_{pid_key}_{key}", height=130,
                                    placeholder="示例（设备表）：\n插入式混凝土振捣器 ZN-50 12 中国 2024 1.5 振捣半径300mm 混凝土浇筑振捣\n\n示例（劳动力表）：\n电工 0 3 6 8 19 24 8 2 24")
            _imp_use_ai = st.checkbox("用 AI 整理复杂格式（列错位、多行合并时可选；需配置大模型接口）",
                                      key=f"res_imp_ai_{pid_key}_{key}", value=False, disabled=not _res_llm_on)
            _imp_go = st.button("➕ 解析并加入表格", key=f"res_imp_go_{pid_key}_{key}", width="stretch",
                                disabled=not bool(str(_imp_txt or "").strip()))
            if _imp_go:
                _imp_res = table_import.parse_rows(_imp_txt, key, _cols,
                                                   cfg=(_cfg_res if _imp_use_ai else None), use_ai=bool(_imp_use_ai))
                if _imp_res.get("error"):
                    st.error(_imp_res["error"])
                else:
                    _merged, _added, _dups = table_import.merge_rows(_edited_rows, _imp_res["rows"], key, _cols)
                    if _added:
                        _ct2 = dict(project.get("custom_tables") or {})
                        _ct2[key] = {"columns": _cols, "rows": _merged}
                        project["custom_tables"] = _ct2
                        try:
                            storage.save_tables(STORE_PID, _ct2)
                        except Exception:
                            pass
                        _dup_txt = ("；已过滤重复 %d 行：%s" % (len(_dups), "、".join(d["name"] for d in _dups[:8]))) if _dups else ""
                        st.session_state[f"res_imp_msg_{pid_key}_{key}"] = (
                            f"✅ 已通过{_imp_res['source']}加入 {len(_added)} 行{_dup_txt}")
                        st.session_state.pop(f"res_editor_{pid_key}_{key}", None)
                        st.rerun()
                    elif _dups:
                        st.warning("没有新增行：识别到的 %d 行全部与表中已有内容重复，已自动过滤：%s"
                                   % (len(_dups), "、".join(d["name"] for d in _dups[:12])))
                    else:
                        st.warning("没有解析出有效数据行，请检查粘贴文字格式，或勾选“用 AI 整理复杂格式”再试。")
        if (project.get("custom_tables") or {}).get(key) is not None and st.button(
                "↺ 恢复本表默认内容", key=f"res_reset_{pid_key}_{key}"):
            _ct = dict(project.get("custom_tables") or {})
            _ct.pop(key, None)
            project["custom_tables"] = _ct
            try:
                storage.save_tables(STORE_PID, _ct)
            except Exception:
                pass
            st.session_state.pop(f"res_editor_{pid_key}_{key}", None)
            st.rerun()
        return _spec, _edited_rows

    st.markdown("##### 2. 拟投入本工程的主要施工设备表（可直接增删改行）")
    st.caption("双击单元格修改；表格底部空行可直接新增设备，选中行可按 Delete 删除。修改自动保存，导出 Word 时使用此版本。")
    _spec_mech, _ = _render_resource_editor("mech", "mech", tables.mech_table, height=330)

    st.markdown("##### 3. 拟配备本工程的试验和检测仪器设备表（可直接增删改行）")
    st.caption("试验检测仪器应覆盖测量、材料试验、结构检测、电气检测等；可按项目实际删减或增加。")
    _spec_inst, _ = _render_resource_editor("instruments", "instruments", tables.instrument_table, height=310)

    st.markdown("##### 4. 拟投入本工程的劳动力计划表（可直接增删改行）")
    st.caption("按施工阶段填列各工种人数；新增工种请在表尾空行填写工种名称和各阶段人数。")
    _spec_lab, _ = _render_resource_editor("labor", "labor", tables.labor_table, height=400)

    st.markdown("##### 5. 施工进度计划横道图")
    st.caption(f"总工期 {project.get('duration_days', '—')} 日历天；横轴为累计天数刻度（黑色实心条为工作时段）。")
    try:
        st.html(tables.gantt_html(project))
    except Exception:
        st.markdown(tables.gantt_html(project), unsafe_allow_html=True)

    st.markdown("##### 6. 项目目标分解及考核表（可直接编辑）")
    _spec_tg, _ = _render_resource_editor("targets", "targets", tables.target_table, height=260)

    # ============ 7. 危大工程清单 + AI 小 Agent 复核 ============
    st.markdown("##### 7. 本工程危大工程与超危大工程清单及管控措施表")
    st.caption("平台已内置住建部令第37号、建办质〔2018〕31号、2024版重大事故隐患判定标准、建办质〔2024〕63号严重缺陷清单等规则；"
               "规则初筛对参数不明的房建常见危大项会列出“预控项”并给出待核实问题。点击 AI 小 Agent 复核可进一步查漏补缺，结果保存并用于正文与导出。")
    _haz_saved = project.get("hazards_ai") or {}
    _hc1, _hc2 = st.columns([1.3, 1])
    if _hc1.button("🤖 危大识别小Agent复核（结合37号令/31号文/2024隐患标准/63号缺陷清单）",
                   key=f"haz_ai_{pid_key}", width="stretch", disabled=not _res_llm_on):
        with st.spinner("危大识别小 Agent 正在结合项目规模、图纸、清单与法规规则库复核…"):
            try:
                _haz_res = hazard_agent.run_ai_agent(project, project.get("boq"), _cfg_res)
                project["hazards_ai"] = _haz_res
                try:
                    storage.save_hazards_ai(STORE_PID, _haz_res)
                except Exception:
                    pass
                st.success(f"危大识别小 Agent 复核完成：共识别 {len(_haz_res.get('hazards', []))} 项（AI补充 {_haz_res.get('ai_item_count', 0)} 条），已保存并应用。")
                st.rerun()
            except Exception as _e:  # noqa
                st.error(f"危大识别小 Agent 执行失败：{str(_e)[:260]}")
    if _hc2.button("↺ 仅使用规则版（清除AI复核结果）", key=f"haz_ai_clear_{pid_key}", width="stretch",
                   disabled=not bool(_haz_saved)):
        project["hazards_ai"] = None
        try:
            storage.clear_hazards_ai(STORE_PID)
        except Exception:
            pass
        st.rerun()
    if _haz_saved:
        st.success(f"当前采用 AI 小 Agent 复核结果（模型：{_haz_saved.get('model', '—')}，共 {len(_haz_saved.get('hazards', []))} 项）。")
        if _haz_saved.get("notes"):
            st.caption("AI 识别说明：" + str(_haz_saved.get("notes"))[:600])
        if _haz_saved.get("major_hazards"):
            with st.expander("🔎 2024版重大事故隐患重点排查项（AI 结合本工程生成）", expanded=False):
                st.dataframe(pd.DataFrame(_haz_saved.get("major_hazards") or []), hide_index=True, width="stretch")
    if not _res_llm_on:
        st.caption("未配置大模型接口：当前显示规则识别（含预控项）；配置接口后可点 AI 小 Agent 复核。")
    _hz = tables.hazard_table(project)
    st.dataframe(pd.DataFrame(_hz["rows"], columns=_hz["columns"]), hide_index=True, width="stretch")
    if _hz.get("rows"):
        with st.expander("🔧 规则/复核依据与待确认参数清单", expanded=False):
            for _h in hazard_agent.effective_hazards(project):
                _qs = _h.get("questions") or []
                st.markdown(f"- **{_h.get('level','')}｜{_h.get('name','')}**（{_h.get('confidence','规则识别')}）" +
                            (f"｜待核实：{'；'.join(_qs[:3])}" if _qs else ""))
                if _h.get("evidence"):
                    st.caption("依据：" + str(_h.get("evidence"))[:260])
    # 兼容：把当前资源表规格暴露给后续（如有需要）
    _ = (_spec_mech, _spec_inst, _spec_lab, _spec_tg)

# --------------------------------------------------------------------------- #
# ⑦ 暗标体检与导出
# --------------------------------------------------------------------------- #
with t_check:
    if DARK:
        st.markdown("#### 一、导出暗标合规 Word（生成后自动审标并修正）")
        export_tip = ("导出格式严格按暗标要求：A4、上2.5cm其余2cm、宋体四号、固定行距30磅、左对齐、"
                      "首行缩进2字符、段前段后0、无页眉页脚页码、无目录；全文无空格、全部中文标点、"
                      "关闭孤行控制、允许西文在单词中间换行；表格按招标文件附表格式排版且行不跨页断开。"
                      "生成 Word 后自动按暗标规则审标，发现版式、标点、空格、身份信息等问题自动修正并复检。")
        btn_label = "📄 生成暗标合规 Word"
        dl_label = "⬇️ 下载 技术标（暗标）Word"
        dl_name = f"{project['short']}_技术标_暗标_审标修正.docx"
        check_title = "##### 导出文件暗标自检结果"
        part2_title = "#### 二、上传已有技术标审标并自动修正（.docx）"
        submit_label = "🔍 上传审标并自动修正"
        note = ("说明：审标依据招标文件暗标编制要求实现，覆盖版式、字体、行距、缩进、页眉页脚、目录、全文无空格、"
                "中文标点、孤行控制、西文换行、身份信息和页数估算；不同招标文件的要求可能存在细微差异，请以具体招标文件为准。")
    else:
        st.markdown("#### 一、导出明标规范 Word（生成后自动审标并修正）")
        export_tip = ("导出格式按平台明标模板：A4、上2.54/下2.54/左3.0/右2.5cm、一级标题黑体三号、二级标题黑体四号、"
                      "正文宋体小四、1.5倍行距、首行缩进2字符；含封面、目录域、页眉及“第X页 共Y页”页码；"
                      "自动插入施工设备、检测仪器、劳动力、进度横道图、危大工程等表格。生成 Word 后自动按明标规则审标并修正。")
        btn_label = "📄 生成明标规范 Word"
        dl_label = "⬇️ 下载 技术标（明标）Word"
        dl_name = f"{project['short']}_技术标_明标_审标修正.docx"
        check_title = "##### 导出文件格式自检结果"
        part2_title = "#### 二、上传已有技术标审标并自动修正（.docx）"
        submit_label = "🔍 上传审标并自动修正"
        note = ("说明：明标审标核对平台通用技术标模板（页面、黑体标题、宋体小四正文、1.5倍行距、缩进、目录、"
                "页眉页码、封面），不检查暗标禁用词；页数为估算值，请以 Word 实际页码为准。")

    filled = sum(1 for ch in plan["chapters"] for u in ch["units"] if (sections.get(u["id"]) or {}).get("text"))
    total_u = sum(len(ch["units"]) for ch in plan["chapters"])
    st.caption(f"当前已生成 {filled}/{total_u} 小节；导出前会自动检查完整性：缺节时阻止导出并自动补全缺失小节，"
               "补齐并生成完整 Word 后才清理缓存。" + export_tip)

    _outline_dirty_check = outline_is_dirty(STORE_PID)
    if _outline_dirty_check:
        st.error("⚠️ 目录有未提交修改：为避免按旧目录导出缺章/错章 Word，导出功能暂时锁定。请先到「④ 目录与页数」点击「✅ 完成修改」（或点「放弃未保存修改」取消草稿）。")

    # ===== v1.16 法律法规与标准规范编号核验（工标网目录） =====
    with st.expander("🧭 法律法规与标准规范自动核验（写完自动查、自动改，避免编号/中文名称写错）", expanded=False):
        _std_dir_now = str(project.get("industry_direction") or "").strip()
        _std_cat_now = standards.load_catalog().get("standards", [])
        _std_laws_now = standards.load_catalog().get("laws", [])
        st.caption(f"平台已内置 {len(_std_cat_now)} 条工程标准规范与 {len(_std_laws_now)} 部常用法律法规，"
                   "按行业方向自动筛选并对照工标网 f.csres.com 核验。每写完一个小节会自动核验并修正编号与中文名称；"
                   "下方也可对全部已生成正文一键复核。结果分为“通过 / 需修正 / 待补充编号 / 未收录（待人工核验）”。")
        if _std_dir_now:
            _std_inds_now = standards.detect_industries(_std_dir_now, project.get("project_type") or "")
            st.info(f"🎯 当前行业方向：{_std_dir_now}（匹配行业：{'、'.join(_std_inds_now)}）；编制依据类小节已按该方向注入对应行业法规与标准规范。")
        _std_flash = st.session_state.pop(f"std_fix_flash_{pid_key}", None)
        if _std_flash:
            if _std_flash.startswith("❌"):
                st.error(_std_flash)
            else:
                st.success(_std_flash)
        _sfc1, _sfc2 = st.columns([1.5, 1])
        _std_auto_click = _sfc1.button("🤖 自动核验并修正全部正文中的法律/标准规范", key=f"std_auto_fix_{pid_key}",
                                       width="stretch", disabled=not any((v or {}).get("text") for v in sections.values()))
        _sfc2.caption("自动修正有依据的编号/名称；拿不准的保留原文并标为“待人工”，不会乱改。")
        if _std_auto_click:
            _cfg_std = get_api_cfg()
            _std_ai_on = bool(_cfg_std.get("api_key") and _cfg_std.get("base_url") and _cfg_std.get("model"))
            with st.spinner("正在逐节核验并修正正文中的法律、法规、标准规范引用（必要时查询工标网/AI复核）…"):
                try:
                    _rep = standards.auto_correct_sections(
                        sections, direction=_std_dir_now, cfg=_cfg_std if _std_ai_on else None,
                        online=True, use_ai=_std_ai_on, compact=bool(project.get("is_dark", True)))
                    _by_uid_fix = {}
                    _by_uid_pend = {}
                    for _f in _rep.get("fixed", []):
                        _by_uid_fix[_f.get("小节")] = _by_uid_fix.get(_f.get("小节"), 0) + 1
                    for _p in _rep.get("pending", []):
                        _by_uid_pend[_p.get("小节")] = _by_uid_pend.get(_p.get("小节"), 0) + 1
                    for _uid, _ntext in (_rep.get("texts") or {}).items():
                        _old_item = dict(sections.get(_uid) or {})
                        _old_item["text"] = _ntext
                        _old_item["source"] = _old_item.get("source") or "manual"
                        _old_item["std_audit"] = {"fixed": _by_uid_fix.get(_uid, 0), "pending": _by_uid_pend.get(_uid, 0),
                                                  "details": [x for x in _rep.get("fixed", []) if x.get("小节") == _uid][:12],
                                                  "updated": int(time.time())}
                        sections[_uid] = _old_item
                        try:
                            storage.save_section(STORE_PID, _uid, _ntext, _old_item["source"], meta=_old_item)
                        except Exception:
                            pass
                    _snap_std = section_snapshot(sections)
                    if _snap_std:
                        st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(_snap_std)
                        st.session_state[f"export_sections_{pid_key}"] = copy.deepcopy(_snap_std)
                        try:
                            storage.save_final_sections(STORE_PID, sections)
                        except Exception:
                            pass
                    _nf, _np = len(_rep.get("fixed", [])), len(_rep.get("pending", []))
                    st.session_state[f"std_fix_flash_{pid_key}"] = (
                        f"✅ 规范自动核验完成：自动修正 {_nf} 处；仍有 {_np} 处存疑待人工核对（已保留下方核验明细与工标网链接）。"
                        if _nf or _np else "✅ 规范自动核验完成：全部引用均通过，无需修改。")
                    st.rerun()
                except Exception as _e:  # noqa
                    st.session_state[f"std_fix_flash_{pid_key}"] = f"❌ 自动核验失败：{str(_e)[:260]}"
                    st.rerun()
        _std_rows, _std_sum = standards.verify_sections(sections)
        _sm1, _sm2, _sm3, _sm4 = st.columns(4)
        _sm1.metric("核验通过", int(_std_sum.get("通过", 0)))
        _sm2.metric("需修正", int(_std_sum.get("需修正", 0)))
        _sm3.metric("待补充编号", int(_std_sum.get("待补充编号", 0)))
        _sm4.metric("未收录待人工", int(_std_sum.get("未收录（待人工核验）", 0)))
        if _std_rows:
            _uname = {u["id"]: f"{u['num']}{u['title']}" for ch in plan["chapters"] for u in ch["units"]}
            _std_df = pd.DataFrame([{
                "小节": _uname.get(str(r.get("小节", "")), str(r.get("小节", ""))),
                "核验结果": r.get("核验结果", ""),
                "原文写法": r.get("原文", ""),
                "建议写法": r.get("建议写法", ""),
                "原文名称": r.get("原文名称", ""),
                "目录名称": r.get("目录名称", ""),
                "说明": r.get("说明", ""),
                "工标网核验": r.get("工标网链接", ""),
            } for r in _std_rows])
            st.dataframe(_std_df, hide_index=True, width="stretch",
                         column_config={"工标网核验": st.column_config.LinkColumn("工标网核验", display_text="打开查询")})
            _bad_std = _std_df[_std_df["核验结果"].astype(str) != "通过"]
            if not _bad_std.empty:
                st.warning(f"发现 {len(_bad_std)} 处规范引用需要关注；优先修改“需修正”和“待补充编号”，"
                           "“未收录待人工”为平台目录未覆盖，请点击工标网核验确认现行有效性。")
        else:
            st.caption("当前已生成正文中暂未检测到带编号的标准规范引用（生成或粘贴正文后会自动扫描）。")
        _lc1, _lc2 = st.columns([1.4, 1])
        _lk_q = _lc1.text_input("输入标准编号或中文名称到工标网在线查询", value="", placeholder="例如：GB 50242-2002 或 给水排水管道工程施工及验收规范",
                                key=f"csres_q_{pid_key}")
        _lk_click = _lc2.button("🌐 到工标网在线查询", key=f"csres_btn_{pid_key}", width="stretch", disabled=not _lk_q.strip())
        if _lk_q.strip():
            import urllib.parse as _up
            _lk_direct = "http://f.csres.com/s.jsp?keyword=" + _up.quote(standards.norm_code(_lk_q.strip()))
            st.markdown(f"[🔗 在工标网直接打开「{_lk_q.strip()}」查询结果]({_lk_direct})")
        if _lk_click and _lk_q.strip():
            with st.spinner("正在连接工标网查询…"):
                try:
                    _lk_rows = standards.lookup_csres(_lk_q.strip())
                    st.session_state[f"csres_res_{pid_key}"] = {"q": _lk_q.strip(), "rows": _lk_rows, "err": ""}
                except Exception as _e:  # noqa
                    st.session_state[f"csres_res_{pid_key}"] = {"q": _lk_q.strip(), "rows": [], "err": str(_e)[:260]}
        _lk_saved = st.session_state.get(f"csres_res_{pid_key}")
        if isinstance(_lk_saved, dict):
            if _lk_saved.get("err"):
                st.warning("在线查询未成功：" + str(_lk_saved.get("err")) + "。可点击上方工标网链接手动查询核对。")
            elif _lk_saved.get("rows"):
                st.dataframe(pd.DataFrame(_lk_saved["rows"]), hide_index=True, width="stretch")
            else:
                st.info("工标网未返回匹配标准（可能编号写法不同或页面结构变化），请点击上方工标网链接手动核对。")
        st.caption("说明：工标网在线查询依赖运行环境外网连接；若云端无法访问，平台仍按内置已核验目录校验，并给出工标网人工核验链接。")

    export_pending_note_key = f"export_pending_note_{pid_key}"
    _ex_note = str(st.session_state.get(export_pending_note_key) or "")
    if _ex_note:
        if _ex_note.startswith("❌"):
            st.error(_ex_note)
        elif _ex_note.startswith("✅"):
            st.success(_ex_note)
        else:
            st.warning(_ex_note)
    if st.session_state.get(f"export_clean_note_{pid_key}"):
        st.info(st.session_state[f"export_clean_note_{pid_key}"])
    clean_after_export = st.checkbox(
        "完整导出成功且复检通过后自动清理分节断点（本地 + 云端；缺节、失败或复检不通过时保留缓存不删除）",
        value=True, key=f"clean_after_export_{pid_key}")

    snap_key = f"export_sections_{pid_key}"
    audit_key = f"audit_{pid_key}"

    def _count_filled(sec_dict: dict) -> int:
        return sum(1 for ch in plan["chapters"] for u in ch["units"]
                   if isinstance(sec_dict.get(u["id"]), dict) and (sec_dict.get(u["id"]) or {}).get("text"))

    def _missing_units(sec_dict: dict) -> list:
        """返回仍缺失正文的 [(chapter, unit)]：空正文视为缺失。"""
        out = []
        for _ch in plan["chapters"]:
            for _u in _ch["units"]:
                _item = sec_dict.get(_u["id"]) or {}
                _txt = _item.get("text", "") if isinstance(_item, dict) else str(_item)
                if not str(_txt).strip():
                    out.append((_ch, _u))
        return out

    def _merge_all_sources() -> tuple:
        """导出前把全部备份层合并进会话，返回 (各来源诊断, 非空正文节数)。"""
        _diag = {}
        try:
            _d = storage.load_sections(STORE_PID).get("sections", {})
            _diag["磁盘断点"] = _count_filled(_d)
            storage.merge_sections(sections, _d)
        except Exception:
            _diag["磁盘断点"] = 0
        try:
            _f = storage.load_final_sections(STORE_PID).get("sections", {})
            _diag["本地成品快照"] = _count_filled(_f)
            storage.merge_sections(sections, _f)
        except Exception:
            _diag["本地成品快照"] = 0
        try:
            _dr = st.session_state.get(f"draft_sections_{pid_key}")
            _diag["会话草稿快照"] = _count_filled(_dr) if isinstance(_dr, dict) else 0
            if isinstance(_dr, dict):
                storage.merge_sections(sections, _dr)
        except Exception:
            _diag["会话草稿快照"] = 0
        try:
            _sn = st.session_state.get(snap_key)
            _diag["上次导出快照"] = _count_filled(_sn) if isinstance(_sn, dict) else 0
            if isinstance(_sn, dict):
                storage.merge_sections(sections, _sn)
        except Exception:
            _diag["上次导出快照"] = 0
        _filled = _count_filled(sections)
        if _filled < total_u and gh_enabled:
            try:
                _rem_exp, _rem_sha, _ = gh_backup.fetch_sections_meta(gh_cfg, _gh_path)
                st.session_state[_gh_sha_state_key(_gh_path)] = _rem_sha
                _diag["云端断点"] = _count_filled(_rem_exp) if isinstance(_rem_exp, dict) else 0
                if _rem_exp:
                    storage.merge_sections(sections, _rem_exp)
                    _filled = _count_filled(sections)
            except Exception:
                _diag["云端断点"] = 0
        if _filled > 0:
            st.session_state["sections"][pid_key] = sections
            _snap_now = section_snapshot(sections)
            st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(_snap_now)
            try:
                storage.save_final_sections(STORE_PID, sections)
            except Exception:
                pass
        return _diag, _filled

    def _queue_missing_for_export(missing: list):
        """把缺失小节自动排入生成队列；补齐后由导出区自动继续生成完整 Word。"""
        missing_ids = [u["id"] for _, u in missing]
        st.session_state[queue_key] = list(missing_ids)
        st.session_state[target_key] = list(missing_ids)
        st.session_state[err_key] = []
        st.session_state[err_map_key] = {}
        st.session_state[retry_key] = []
        st.session_state[retry_done_key] = False
        st.session_state.pop(retry_note_key, None)
        st.session_state.pop(summary_key, None)
        st.session_state.pop(f"export_clean_note_{pid_key}", None)
        st.session_state[export_pending_key] = True
        _names = [f"{u.get('num', '')}{u.get('title', '')}" for _, u in missing[:8]]
        _more = f" 等共 {len(missing)} 节" if len(missing) > 8 else ""
        st.session_state[export_pending_note_key] = (
            f"⚠️ 检测到 {len(missing)} 节正文缺失，已阻止导出不完整 Word，并自动排入补全队列（不删除任何缓存）；"
            f"补齐后会自动生成完整 Word、自动审标修正，复检通过后才清理断点缓存。缺失小节示例："
            + "、".join(_names) + _more)
        st.rerun()

    def _run_export():
        """完整性预检 → 自动补缺 → 生成 Word → 审标 → 转 PDF 核对页数（最多3轮压缩重转）→ 通过才清理缓存。"""
        st.session_state.pop(export_pending_note_key, None)
        if outline_is_dirty(STORE_PID):
            st.session_state[export_pending_key] = False
            st.session_state[export_pending_note_key] = (
                "❌ 目录有未提交修改，已阻止导出。请先到「④ 目录与页数」点击「✅ 完成修改」（或放弃未保存修改）后再导出。")
            st.rerun()
            return
        try:
            _diag, filled_now = _merge_all_sources()
            missing = _missing_units(sections)
            if missing:
                _diag["当前会话"] = filled_now
                _diag_txt = "、".join(f"{k} {v} 节" for k, v in _diag.items()) or "均无"
                if llm_on:
                    _queue_missing_for_export(missing)
                    return
                st.session_state[export_pending_key] = False
                st.session_state[export_pending_note_key] = (
                    f"❌ 当前会话还有 {len(missing)} 节正文缺失（已取消生成 Word，避免导出只有“本节内容待补充”的残缺标书）。"
                    f"各来源诊断：{_diag_txt}。未配置大模型接口，无法自动补全；所有正文缓存与本地成品快照均已保留，未删除。"
                    "请先在左侧配置大模型接口后重试（会自动补全缺失小节），或在「⑤ 已保存正文管理」上传包含正文的 JSON 备份恢复。")
                st.rerun()
                return
            with st.status("正在生成 Word、自动审标，并转 PDF 核对页数（最多 3 次，超限自动压缩重转）…", expanded=True) as _pc_status:
                def _pc_cb(msg):
                    try:
                        _pc_status.write(msg)
                    except Exception:
                        pass
                _pc_res = pdf_check.export_with_page_check(
                    project, plan, sections, cfg,
                    docx_export.build_docx, reviewer.audit_and_fix,
                    max_attempts=3, progress_cb=_pc_cb)
                _pc_status.update(label=_pc_res.get("message") or "导出流程完成",
                                  state="complete" if _pc_res.get("ok") else "error")
            fixed_data = _pc_res.get("docx") or b""
            if not fixed_data:
                raise RuntimeError("生成的 Word 文件为空")
            pdf_bytes = _pc_res.get("pdf")
            audit_report = _pc_res.get("report") or None
            _pc_info = {"message": _pc_res.get("message", ""), "attempts": _pc_res.get("attempts", []),
                        "ok": bool(_pc_res.get("ok")), "manual": bool(_pc_res.get("manual")),
                        "pages": _pc_res.get("pages"), "page_limit": _pc_res.get("page_limit")}
            st.session_state[f"page_check_{pid_key}"] = _pc_info
            if pdf_bytes:
                st.session_state[f"pdf_{pid_key}"] = pdf_bytes
            else:
                st.session_state.pop(f"pdf_{pid_key}", None)
            after_results = (audit_report["after"] if audit_report
                             else checker.check_docx(fixed_data, page_limit=plan["page_limit"], is_dark=DARK))
            after_sum = checker.summarize(after_results)
            # 若审计复检仍有不通过项，再做一轮自动修正（尽量不改页数）
            if int(after_sum.get("fail", 0) or 0) > 0:
                try:
                    fixed2, report2 = reviewer.audit_and_fix(
                        fixed_data, project, is_dark=DARK, page_limit=plan["page_limit"])
                    sum2 = checker.summarize(report2["after"])
                    if int(sum2.get("fail", 0) or 0) < int(after_sum.get("fail", 0) or 0):
                        fixed_data, audit_report = fixed2, report2
                        after_results = report2["after"]
                        after_sum = sum2
                        _pc_info["post_audit_refixed"] = True
                except Exception:
                    pass
            # 页面校验未通过 / 无法转 PDF：保留 Word 与全部缓存，交人工
            if not _pc_res.get("ok"):
                st.session_state[f"docx_{pid_key}"] = fixed_data
                st.session_state[f"docx_check_{pid_key}"] = after_results
                if audit_report:
                    st.session_state[audit_key] = audit_report
                else:
                    st.session_state.pop(audit_key, None)
                st.session_state[export_pending_key] = False
                st.session_state[export_pending_note_key] = (
                    "⚠️ " + str(_pc_res.get("message") or "页数校验未通过，已交人工处理")
                    + " 已保留全部正文缓存与本地成品快照，未删除；可下载当前 Word/PDF 人工检查。")
                st.rerun()
                return
            _fail_n = int(after_sum.get("fail", 0) or 0)
            _content_bad = any(r.get("item") == "内容完整性" and r.get("status") != "pass"
                               for r in after_results)
            if _fail_n > 0 or _content_bad:
                st.session_state[f"docx_{pid_key}"] = fixed_data
                st.session_state[f"docx_check_{pid_key}"] = after_results
                if audit_report:
                    st.session_state[audit_key] = audit_report
                st.session_state[export_pending_key] = False
                st.session_state[export_pending_note_key] = (
                    f"❌ Word 复检未通过（不通过 {_fail_n} 项"
                    + ("、内容完整性仍有待补充占位" if _content_bad else "")
                    + "）。为避免重新生成耗时耗钱，本次未删除任何本地/云端断点缓存与本地成品快照；"
                    "请查看下方审标问题明细，补充或调整后直接再次点击生成 Word 即可（无需重跑已生成正文）。")
                st.rerun()
                return
            st.session_state[f"docx_{pid_key}"] = fixed_data
            st.session_state[f"docx_check_{pid_key}"] = after_results
            if audit_report:
                st.session_state[audit_key] = audit_report
            else:
                st.session_state.pop(audit_key, None)
            _snap_export = section_snapshot(sections)
            st.session_state[snap_key] = copy.deepcopy(_snap_export)
            st.session_state[f"draft_sections_{pid_key}"] = copy.deepcopy(_snap_export)
            st.session_state["sections"][pid_key] = sections
            try:
                storage.save_final_sections(STORE_PID, sections)
            except Exception:
                pass
            st.session_state[export_pending_key] = False
            st.session_state.pop(export_pending_note_key, None)
            _fixed_n = audit_report["fixed_count"] if audit_report else 0
            _page_note = ("；" + _pc_res.get("message", "")) if _pc_res.get("message") else ""
            if clean_after_export:
                _clean_res = cleanup_project_cache(pid_key, gh_cfg if gh_enabled else None,
                                                   drop_session=False, workspace_id=WORKSPACE_ID)
                st.session_state[queue_key] = []
                st.session_state[target_key] = []
                _note = f"✅ 已生成完整技术标 Word（全部 {total_u} 节齐全），自动审标修正 {_fixed_n} 项{_page_note}；已清理本地 {filled_now} 个分节断点缓存"
                if gh_enabled:
                    _note += ("、已删除云端断点文件" if not _clean_res.get("note") else
                              "、云端断点清理未完成（" + str(_clean_res.get("note"))[:120] + "）")
                _note += "。当前会话与本地成品快照已保留完整正文，可重复生成 Word，刷新页面也会自动恢复；云备份不再长期占用仓库。"
                st.session_state[f"export_clean_note_{pid_key}"] = _note
            else:
                st.session_state[f"export_clean_note_{pid_key}"] = (
                    f"✅ 已生成完整技术标 Word（全部 {total_u} 节齐全）并完成审标自动修正 {_fixed_n} 项{_page_note}；本次未清理分节缓存。")
            st.rerun()
        except BaseException as e:
            # 让 Streamlit 的 rerun/stop 控制流继续向上传递，仅捕获真正的业务/程序错误
            if e.__class__.__name__ in ("RerunException", "StopException"):
                raise
            st.session_state[export_pending_key] = False
            st.session_state[export_pending_note_key] = (
                f"❌ 生成 Word 失败：{e}。已保留全部正文缓存与本地成品快照（未删除），"
                "排查或修复后可直接再次点击生成，无需重新生成正文。")
            st.rerun()

    c_ex1, c_ex2 = st.columns([1, 1.2])
    _btn_clicked = c_ex1.button(btn_label, type="primary", width="stretch", disabled=(running or _outline_dirty_check))
    if _outline_dirty_check:
        c_ex1.caption("⚠️ 目录有未提交修改，已锁定导出；请先到④目录与页数点击「完成修改」。")
    elif running:
        c_ex1.caption("⏳ 正文仍在生成或自动补全中，完成后才可导出，避免导出缺节标书。")
    if _btn_clicked:
        _run_export()
    elif st.session_state.get(export_pending_key) and not running:
        # 自动补全队列已跑完：成功则自动生成完整 Word；仍有失败则停止并保留缓存
        _missing_auto = _missing_units(sections)
        if not _missing_auto:
            _run_export()
        else:
            _names = [f"{u.get('num', '')}{u.get('title', '')}" for _, u in _missing_auto[:8]]
            st.session_state[export_pending_key] = False
            st.session_state[export_pending_note_key] = (
                f"❌ 自动补全后仍缺少 {len(_missing_auto)} 节正文（{'、'.join(_names)}"
                + (" 等" if len(_missing_auto) > 8 else "") +
                "），已停止自动导出并保留全部缓存与本地成品快照，未删除。"
                "请到「⑥ 正文生成」查看失败原因（如接口限流、余额、超时），修复后点「继续生成剩余」补齐，再生成 Word。")
            st.rerun()

    docx_bytes = st.session_state.get(f"docx_{pid_key}")
    pdf_bytes = st.session_state.get(f"pdf_{pid_key}")
    if docx_bytes:
        c_ex2.download_button(dl_label, docx_bytes, file_name=dl_name,
                              mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                              width="stretch")
    if pdf_bytes:
        _pdf_name = re.sub(r"\.docx$", "", dl_name, flags=re.I) + ".pdf"
        _pc_pages = (st.session_state.get(f"page_check_{pid_key}") or {}).get("pages") or "—"
        c_ex2.download_button(f"⬇️ 下载页数校验 PDF（{_pc_pages}页）",
                              pdf_bytes, file_name=_pdf_name, mime="application/pdf", width="stretch")
    if st.session_state.get(f"page_check_{pid_key}"):
        _pci = st.session_state[f"page_check_{pid_key}"]
        with st.expander("📄 PDF 页数校验记录（最多自动压缩重转 3 次）", expanded=not _pci.get("ok", True)):
            st.caption(str(_pci.get("message") or ""))
            if _pci.get("attempts"):
                st.dataframe(pd.DataFrame([{"轮次": a.get("attempt"), "实际页数": a.get("pages") or "—",
                                            "页数上限": a.get("limit") or "—", "正文字数": a.get("chars"),
                                            "结果": a.get("status"), "说明": a.get("error", "")}
                                           for a in _pci["attempts"]]), hide_index=True, width="stretch")
            st.caption("说明：Word 转 PDF 结果受字体、分页与表格影响，最终页数以实际打开 PDF 为准；若转换组件不可用或 3 次压缩后仍超页，系统会保留缓存并交人工处理，不删除已生成正文。")

    if docx_bytes and st.session_state.get(audit_key):
        render_audit_report(st.session_state[audit_key], "导出 Word 审标与自动修正结果")
    elif docx_bytes and st.session_state.get(f"docx_check_{pid_key}"):
        st.markdown(check_title)
        render_check_results(st.session_state[f"docx_check_{pid_key}"])

    st.divider()
    st.markdown(part2_title)
    st.caption("上传已有 .docx 后，先按当前标的类型规则体检，再自动修正版式、字体字号、行距、缩进、对齐、段距、"
               "孤行控制、西文换行、空格、中文标点、页眉页脚、目录与暗标身份信息，并给出修正后复检结果。"
               "“本节内容待补充”和页数超限需人工补充或重新生成正文。")
    with st.form("ext_check_form"):
        up_doc = st.file_uploader("上传已有技术标 Word（.docx，支持审标并自动修正）", type=["docx"], key="ext_doc")
        if DARK:
            c1, c2, c3 = st.columns([1.3, 1, 1])
            comp = c1.text_input("投标人名称（可选，用于排查并脱敏身份信息）", key="ext_comp")
            person = c2.text_input("人员姓名（逗号分隔，可选）", key="ext_person")
            plim = c3.number_input("页数上限", min_value=20, max_value=500, value=int(project["page_limit"]), step=5, key="ext_lim")
        else:
            c1, c2 = st.columns([1.3, 1])
            comp = c1.text_input("投标人名称（可选，用于核对）", key="ext_comp")
            person = c2.text_input("人员姓名（逗号分隔，可选）", key="ext_person")
            plim = int(project["page_limit"])
        submitted = st.form_submit_button(submit_label)

    ext_audit_key = f"ext_audit_{pid_key}"
    ext_fixed_key = f"ext_fixed_{pid_key}"
    ext_name_key = f"ext_fixed_name_{pid_key}"
    if submitted:
        if up_doc is None:
            st.warning("请先上传 .docx 文件。")
        else:
            try:
                fixed_bytes, audit_report = reviewer.audit_and_fix(
                    up_doc.getvalue(), project, is_dark=DARK,
                    company_names=[comp] if comp.strip() else [],
                    person_names=[p.strip() for p in re.split(r"[,，、;；]", person) if p.strip()],
                    page_limit=plim)
                st.session_state[ext_audit_key] = audit_report
                st.session_state[ext_fixed_key] = fixed_bytes
                st.session_state[ext_name_key] = up_doc.name
            except Exception as e:  # noqa
                st.error(f"审标失败：{e}")

    if st.session_state.get(ext_audit_key):
        render_audit_report(st.session_state[ext_audit_key], "上传标书审标与自动修正结果")
        _fixed_bytes = st.session_state.get(ext_fixed_key) or b""
        if _fixed_bytes:
            _orig_name = str(st.session_state.get(ext_name_key) or "技术标.docx")
            _out_name = re.sub(r"\.docx$", "", _orig_name, flags=re.I) + "_审标修正.docx"
            st.download_button("⬇️ 下载自动修正后的技术标 Word", _fixed_bytes, file_name=_out_name,
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               width="stretch")
        st.caption(note)

# --------------------------------------------------------------------------- #
# ⑧ 案例知识库（SQLite + GitHub 同步 + AI 消化）
# --------------------------------------------------------------------------- #
with t_case:
    st.markdown("#### 📚 案例知识库（AI 自动消化 · 越用越懂）")
    st.caption("把其他招标文件、中标技术标、评分办法、专项方案投进来，AI 自动提炼：招标硬性要求、评分办法、目录结构、高分写法、可复用写作要点、危大/特殊工艺与平台优化建议。"
               "入库后，后续生成同类型标书正文或 AI 章节方向时，会自动按章节关键词调用案例要点，实现持续优化。")

    _case_cfg = get_api_cfg()
    _case_llm_on = bool(_case_cfg["api_key"] and _case_cfg["base_url"] and _case_cfg["model"])
    _case_sync_key = f"case_synced_{gh_cfg.get('repo')}_{gh_cfg.get('branch')}_{gh_enabled}"
    if gh_enabled and not st.session_state.get(_case_sync_key):
        try:
            _cs = case_db.sync_cloud(gh_cfg)
            st.session_state["case_sync_note"] = _cs.get("note", "")
        except Exception as _e:  # noqa
            st.session_state["case_sync_note"] = "案例库云端同步失败：" + str(_e)[:220]
        st.session_state[_case_sync_key] = True

    if gh_enabled:
        st.success("☁️ 案例库云端同步已启用：与左侧云备份使用同一私有仓库，保存到 cases/case_library.json，应用重启、重新部署、换设备或多人使用都可共享。"
                   + ((" " + str(st.session_state.get("case_sync_note"))) if st.session_state.get("case_sync_note") else ""))
        _sync_c1, _sync_c2 = st.columns([0.3, 0.7])
        if _sync_c1.button("🔄 立即同步云端案例库", key="case_sync_btn"):
            try:
                _cs2 = case_db.sync_cloud(gh_cfg)
                st.success(_cs2.get("note") or "案例库已同步。")
                st.rerun()
            except Exception as _e:  # noqa
                st.error("案例库云端同步失败：" + str(_e)[:260])
        _sync_c2.caption("采用条目级时间戳合并 + 云端文件 SHA 校验，避免多人同时投入案例时互相覆盖。")
    else:
        st.warning("当前未启用 GitHub 云备份：案例保存在本机容器 SQLite 数据库（userdata/case_library.db），在本会话/容器存活期间有效；"
                   "应用重启或重新部署后可能被清空。在左侧「☁️ 断点云备份」填写访问令牌并启用后，案例库会自动同步到私有仓库，实现长期保存和多人共享。")

    if st.session_state.get("case_flash"):
        st.success(st.session_state.pop("case_flash"))

    _cases_now = case_db.list_cases()
    _pt_total = sum(len((c.get("digest") or {}).get("reusable_points") or []) for c in _cases_now)
    _pt_cover = len({c.get("project_type") for c in _cases_now if c.get("project_type")})
    _m1, _m2, _m3 = st.columns(3)
    _m1.metric("已入库有效案例", len(_cases_now))
    _m2.metric("已沉淀可复用写作要点", _pt_total)
    _m3.metric("覆盖项目类型", _pt_cover)

    with st.container(border=True):
        st.markdown("##### ➕ 投入新案例（AI 自动消化并入库）")
        _up_files = st.file_uploader(
            "上传案例资料（可多选：招标文件 / 中标技术标 / 评分办法 / 专项方案；支持 PDF、DOCX、TXT、MD）",
            type=["pdf", "docx", "txt", "md"], accept_multiple_files=True, key="case_files")
        _cc1, _cc2, _cc3 = st.columns([1.7, 1, 1])
        _c_title = _cc1.text_input("案例名称（便于以后识别）", key="case_title",
                                   placeholder="例如：河北金融二标段中标技术标")
        _c_type = _cc2.selectbox("资料类型", case_db.CASE_TYPES, key="case_type_sel")
        _pt_labels = ["自动识别"] + list(case_db.PROJECT_TYPES.values())
        _c_pt_label = _cc3.selectbox("项目类型", _pt_labels, key="case_ptype_sel")
        _c_tags = st.text_input("标签（可选，用逗号分隔）", key="case_tags",
                                placeholder="例如：宿舍、暗标、150页、装配式")
        _btn_case = st.button("🧠 AI 自动消化并写入案例库", type="primary", key="case_digest_btn",
                              disabled=not _case_llm_on)
        if not _case_llm_on:
            st.caption("未配置大模型接口：请先在左侧「⚙️ 大模型接口设置」填写接口地址、模型名称和接口密钥；配置后才能自动消化案例。")
        elif not _up_files:
            st.caption("上传文件后点击按钮；建议同时上传招标文件和中标技术标，AI 可以把“评分要求”和“高分写法”对应起来。")
        if _btn_case:
            if not (_c_title or "").strip():
                st.error("请填写案例名称。")
            elif not _up_files:
                st.error("请至少上传一个案例文件。")
            else:
                _files_data = [(f.name, f.getvalue()) for f in _up_files]
                _rev_pt = {v: k for k, v in case_db.PROJECT_TYPES.items()}
                _sel_pt = "" if _c_pt_label == "自动识别" else _rev_pt.get(_c_pt_label, "")
                with st.status("正在读取案例文件并调用大模型消化…", expanded=True) as _case_st:
                    try:
                        _case_st.write("① 提取文件文字并节选重点内容…")
                        _res = case_db.digest_case(_c_title.strip(), _c_type, _files_data, _case_cfg, _sel_pt)
                        _dg = _res["digest"]
                        _case_st.write(f"② AI 消化完成：原文约 {_res['raw_chars']:,} 字，提炼可复用要点 {len(_dg.get('reusable_points') or [])} 条。")
                        _new_case = case_db.add_case(
                            _c_title.strip(), _c_type, _dg.get("project_type") or "other", _dg,
                            source_files=_res["source_files"], raw_text=_res["raw_text"],
                            tags=_c_tags, workspace_id=WORKSPACE_ID)
                        st.session_state["case_show_id"] = _new_case["id"]
                        st.session_state["case_focus_once"] = _new_case["id"]
                        _msg = f"案例《{_new_case['title']}》已写入案例库，后续同类章节会自动参考。"
                        if gh_enabled:
                            try:
                                case_db.sync_cloud(gh_cfg)
                                _msg += " 已同步到云端私有仓库。"
                            except Exception as _ce:  # noqa
                                _msg += " 本地已保存，但云端同步失败：" + str(_ce)[:140]
                        st.session_state["case_flash"] = _msg
                        _case_st.update(label="AI 消化并写入完成", state="complete")
                        st.rerun()
                    except Exception as _e:  # noqa
                        _case_st.update(label="AI 消化失败", state="error")
                        st.error("AI 消化失败：" + str(_e)[:300])

    st.markdown("##### 📖 已入库案例")
    if not _cases_now:
        st.info("案例库还是空的。上传第一份招标文件或中标技术标，AI 消化后会沉淀为可复用的写作知识；之后每个新案例都会让同类标书写得更准。")
    else:
        _fc1, _fc2 = st.columns([1, 1])
        _pt_filter_label = _fc1.selectbox("按项目类型筛选", ["全部"] + list(case_db.PROJECT_TYPES.values()),
                                          key="case_filter_pt")
        _kw_filter = _fc2.text_input("搜索案例名称 / 标签 / 摘要", key="case_filter_kw")
        _rev_pt2 = {v: k for k, v in case_db.PROJECT_TYPES.items()}
        _filtered = list(_cases_now)
        if _pt_filter_label != "全部":
            _ftype = _rev_pt2.get(_pt_filter_label, "")
            _filtered = [c for c in _filtered if c.get("project_type") == _ftype]
        if (_kw_filter or "").strip():
            _kw = _kw_filter.strip().lower()
            _filtered = [c for c in _filtered
                         if _kw in (c.get("title") or "").lower() or _kw in (c.get("tags") or "").lower()
                         or _kw in (c.get("summary") or "").lower()]
        if not _filtered:
            st.caption("当前筛选条件下没有案例。")
        else:
            _rows = []
            for _c in _filtered:
                _dg0 = _c.get("digest") or {}
                _rows.append({
                    "案例名称": _c.get("title", ""),
                    "资料类型": _c.get("case_type", ""),
                    "项目类型": case_db.PROJECT_TYPES.get(_c.get("project_type"), "其他/通用"),
                    "标签": _c.get("tags", ""),
                    "原文约字数": int(_c.get("raw_chars") or 0),
                    "可复用要点": len(_dg0.get("reusable_points") or []),
                    "更新时间": time.strftime("%m-%d %H:%M", time.localtime(int(_c.get("updated_at") or 0))),
                })
            st.dataframe(pd.DataFrame(_rows), hide_index=True, width="stretch")
            _ids = [_c["id"] for _c in _filtered]
            _label_map = {}
            for _c in _filtered:
                _dg0 = _c.get("digest") or {}
                _label_map[_c["id"]] = (f"{_c.get('title', '')}（{case_db.PROJECT_TYPES.get(_c.get('project_type'), '其他')} · "
                                        f"可复用要点 {len(_dg0.get('reusable_points') or [])} 条）")
            if st.session_state.get("case_focus_once") in _ids:
                st.session_state["case_show_sel"] = st.session_state.pop("case_focus_once")
            elif st.session_state.get("case_show_sel") not in _ids:
                st.session_state.pop("case_show_sel", None)
            _sel_cid = st.selectbox("选择要查看的案例", _ids, format_func=lambda x: _label_map.get(x, x),
                                    key="case_show_sel")
            _sel_case = next((c for c in _filtered if c["id"] == _sel_cid), _filtered[0])
            with st.container(border=True):
                render_case_digest(_sel_case)
            _dc1, _dc2 = st.columns([0.35, 0.65])
            _del_ok = _dc1.checkbox("确认删除该案例", key=f"case_del_chk_{_sel_cid}")
            if _dc2.button("🗑️ 从案例库删除此案例（不删除云端备份文件，仅标记删除）", key=f"case_del_btn_{_sel_cid}",
                           disabled=not _del_ok):
                case_db.soft_delete_case(_sel_cid)
                _dmsg = "已从案例库删除该案例。"
                if gh_enabled:
                    try:
                        case_db.sync_cloud(gh_cfg)
                        _dmsg += " 已同步到云端。"
                    except Exception as _de:  # noqa
                        _dmsg += " 云端同步失败：" + str(_de)[:140]
                st.session_state["case_flash"] = _dmsg
                st.session_state.pop("case_show_sel", None)
                st.rerun()

    with st.expander("💾 案例库备份、迁移与批量导入"):
        _payload_exp = case_db.export_payload()
        st.download_button("⬇️ 下载案例库 JSON 备份（含全部有效/已删除案例，可迁移）",
                           json.dumps(_payload_exp, ensure_ascii=False, indent=1).encode("utf-8"),
                           file_name="techbid_案例库_备份.json", mime="application/json", key="case_backup_dl")
        _imp_case_file = st.file_uploader("上传案例库 JSON 备份（与本地合并，较新版本覆盖旧版本）",
                                          type=["json"], key="case_import_file")
        if st.button("⬆️ 导入并合并到案例库", key="case_import_btn", disabled=_imp_case_file is None):
            try:
                _imp_obj = json.loads(_imp_case_file.getvalue().decode("utf-8"))
                _imp_res = case_db.import_payload(_imp_obj)
                _imsg = f"已导入合并 {_imp_res['imported']} 条，当前共 {_imp_res['total']} 个有效案例。"
                if gh_enabled:
                    try:
                        case_db.sync_cloud(gh_cfg)
                        _imsg += " 已同步到云端。"
                    except Exception as _ie:  # noqa
                        _imsg += " 云端同步失败：" + str(_ie)[:140]
                st.session_state["case_flash"] = _imsg
                st.rerun()
            except Exception as _e:  # noqa
                st.error("导入失败：" + str(_e)[:240])

# --------------------------------------------------------------------------- #
# ⑨ 平台说明
# --------------------------------------------------------------------------- #
with t_about:
    st.markdown("#### 平台定位与工作流（v1.17）")
    st.markdown("""
本平台把《AI 应用成果征集表——技术标编制及施工方案审核应用》中的 7 步人工编制流程拆成可执行模块，并把三套真实招标文件的评分办法、编制要求、工程量清单与样本目录内置为“知识底座”。
v1.17 重点升级：左侧功能栏换新并新增“技术标行业方向”输入；正文写完后自动核验并修正法律/法规/标准规范编号与中文名称（必要时查工标网 + 轻量 AI 复核）；行业方向联动切换规范目录与写作口径；资源表支持上传表格截图 OCR 识别或粘贴文字批量加行，自动过滤重复项并提示。
""")
    flow = pd.DataFrame([
        ("1. 导入招标文件、工程量清单、施工图，输出编制标准/工程概况", "① 招标解析 / ② 工程量清单 / ③ 图纸分析：识别页数限制、暗标/明标规则、评分项、清单项（按 GB50300 归入单位工程→分部工程，景观/外网并入室外工程）；图纸分析给出“图纸总概况”、六段 AI 提炼、主要参数、危大/超危大与特殊工艺"),
        ("2. 依据评审项生成目录，按分值分配页数，按经验安排节数", "④ 目录与页数：按分值自动配页折算字数；章和小节可直接增删改，小节可手填页数/本节方向；点击“完成修改”后定稿，未提交时正文生成与导出锁定；写作方向工作台支持手填或 AI 生成"),
        ("3. 上传施工平面布置图并编写资源与进度计划", "⑤ 资源与进度：上传 PDF/DWG/DXF/CAD 文字包并让 AI 识别施工总平面布置；AI 主动提问关键现场条件，回答后重新解读；设备/仪器/劳动力/目标表可直接增删改行并自动保存；横道图；危大清单支持 AI 小 Agent 复核（37号令、31号文、2024重大隐患标准、63号缺陷清单）"),
        ("4. 按目录分块生成标书正文，人工审核微调", "⑥ 正文生成：必须配置大模型接口；逐小节生成并注入行业方向、图纸要点、平面图解读、危大清单、资源表摘要、章节写作方向、案例知识库要点与对应行业核验规范库；每节写完自动核验并修正法律/标准规范编号与中文名称；支持主/轻量双层模型、智能分批、并发、失败补跑与逐节落盘续跑"),
        ("5. 大篇幅标书扩展三、四级目录分块生成", "⑥ 正文生成：按“一级章节 → 二级小节”分块生成，小节内使用（1）（2）编号扩展；固定小节 id 保证改动目录不丢已写正文"),
        ("6. 暗标/明标格式、内容与规范引号质检", "⑦ 审标与导出：暗标/明标规则体检并自动修正；法律法规与标准规范核验覆盖 65 条行业标准 + 23 部法规，支持一键自动核验修正全部正文与中文名称在线查询（工标网）；导出前检查缺节并自动补全，失败保留缓存不删除"),
        ("7. 导出合规技术标并沉淀经验", "⑦ 审标与导出：暗标/明标规范 Word，自动审标修正并转 PDF 核对页数（最多3轮）；⑧ 案例知识库：上传案例 AI 消化入库并与私有仓库同步，写作时按章节自动引用；⑨ 平台说明；⑩ 资料助手：规范查询、资料查阅、润色、格式校对、杂项咨询"),
    ], columns=["原成果流程", "平台对应模块"])
    st.dataframe(flow, hide_index=True, width="stretch")

    st.markdown("#### v1.17 本次升级重点")
    st.markdown("""
- **左侧功能栏焕新 + 技术标行业方向**：左侧新增品牌头部与“技术标行业方向”输入框（如水利工程、房屋建筑、市政给排水、高标准农田、电力工程、环境修复、园林绿化）；方向按“工作区+项目”独立保存，调用大模型写作、章节方向生成、图纸/清单分析与标准规范库全部跟随。
- **行业法规与标准规范自动切换**：核验目录扩充为 65 条标准规范 + 23 部法律法规，按 8 大行业标注；填写行业方向后，编制依据类章节只注入该行业对应规范；支持直接输入中文标准名称到工标网查询核验，自动判断中文名称和编号是否匹配。
- **正文写完自动核验并修正**：每生成完一个小节，自动扫描正文中的法律/法规/标准规范引用，本地目录能确定的直接修正编号/年份/中文名称和缺失编号；未收录的自动查工标网；仍存疑的再交给轻量 AI 复核（只采纳能核验的修改，拿不准保留原文并标“待人工”）。
- **资源表批量加行**：设备表、仪器表、劳动力表、目标表新增「批量加行」：可上传 PNG/JPG 表格截图 OCR 识别文字，也可直接粘贴 Excel/Word/网页表格文字，一键解析加入表格；同名同型号设备/仪器、同工种、同目标自动过滤并提示，不覆盖已有行。
- **保留 v1.16 全部能力**：可编辑目录与“完成修改”锁定、资源与进度前移、施工平面图上传与 AI 问答、图纸总概况、危大识别小 Agent、室外工程归类、案例知识库、资料助手。
""")
    with st.expander("v1.16 升级内容（历史版本）"):
        st.markdown("""
- **章节目录完全可编辑**：可直接改章名/分值、增删章；按章编辑小节标题/页数/本节方向、增删小节；改完必须点「✅ 完成修改」，未完成修改时正文生成和 Word 导出会暂时锁定，防止旧目录返工。
- **资源与进度前移**：标签顺序调整为⑤资源与进度 → ⑥正文生成；资源表可增删改行并自动保存，房建/环境类模板大幅扩充，环境类模板大幅扩充。
- **施工平面图 AI 解读**：支持上传 PDF/DWG/DXF/CAD文字包 ZIP/TXT；AI 给出图纸总概况与总平面布置说明，并主动提出待确认问题（场地出入口、道路、临设、塔吊、临水临电等），回答后可重新解读，结果自动注入施工部署、平面布置等章节正文。
- **图纸总概况**：③图纸分析在图纸解析摘要与 AI 提炼处均展示总概况（文件/图纸/专业/主要参数/关键词）。
- **危大工程识别小 Agent**：规则初筛加入房建常见危大“预控项”和待核实参数；AI 小 Agent 结合 37号令、建办质〔2018〕31号、2024版重大事故隐患判定标准、63号严重缺陷清单复核；另有 2024 版重大隐患重点排查项。
- **法律法规与标准规范核验**：内置核验目录，覆盖 13 部常用法规与 33 条工程标准；⑦审标与导出自动扫描正文并给修正建议与工标网核验链接，可在线查询；正文“编制依据”优先引用核验库。
- **室外工程归类修正**：景观/室外设施、景观/室外环境、外网工程/室外设施等统一归入“室外工程”单位工程，不再作为独立单位工程。
- **资料查阅与杂项助手**：新增⑩资料助手，支持规范标准查询、资料查阅、文本润色、格式校对、杂项咨询，并给出新手使用建议。
- **案例知识库继续增强**：上传案例 AI 消化入库，写作时按项目类型与章节关键词自动召回“可复用要点/高分写法”；案例库与私有仓库同步长期保存。
- **保留全部既有能力**：暗标严格格式、GB50300 清单层级、多单体分列、PDF 页数三轮校验、断点云端/本地备份与失败保缓存、多人工作区隔离与 SHA 乐观锁。
""")

    with st.container(border=True):
        st.markdown("##### 💡 给新手的使用建议（平台内置经验）")
        for _ti, _tip in enumerate(helper_agent.PLATFORM_TIPS):
            st.markdown(f"**{_ti + 1}. {_tip['title']}**　{_tip['detail']}")
            st.caption("为什么：" + _tip["why"])

    st.markdown("#### 内置知识与数据")
    col1, col2 = st.columns(2)
    with col1:
        st.markdown(f"""
- **预置标的 1**：河北金融学院学生宿舍建设项目工程施工一标段（施工总承包，暗标 80 分，页数 ≤150 页，含 1546 条工程量清单项）
- **预置标的 2**：河北交通职业技术学院栾城校区 5#学生宿舍、1#食堂建设项目工程总承包（二标段）（工程总承包，暗标 100 分，页数 ≤100 页）
- **预置标的 3**：广元市启明星危险废物渣场地下水污染综合防治工程（第二次）施工标段（明标，施工组织设计 24 分 / 9 项评分因素，工期 240 日历天，79 条清单项，环境修复类人材机模板）
- **知识库**：{len(kb.KNOWLEDGE.get('entries', []))} 类章节写作要点 + 三套样本标书的二级目录结构
- **案例知识库**：SQLite 本地数据库 + GitHub 私有仓库 `cases/case_library.json` 同步；AI 自动消化并注入同类章节
- **规范核验库**：{len(standards.load_catalog().get('laws', []))} 部法律法规 + {len(standards.load_catalog().get('standards', []))} 条工程标准规范
- **危大规则库**：{len(hazard_agent.load_rules().get('hazards', []))} 类危大/超危大规则 + {len(hazard_agent.load_rules().get('major_hazards_2024', []))} 类 2024 重大隐患 + 63 号严重缺陷清单
""")
    with col2:
        st.markdown("""
- **技术架构**：Streamlit + Python；`pymupdf` 解析 PDF、`python-docx` 读写 Word、`ezdxf` 解析 DXF；DWG 走“云端纯 Python 解析（2004/2007 格式）+ 本地 CAD 小助手 `tools/cad_text_agent`”；大模型走 OpenAI 兼容接口（兼容 OpenAI 接口，支持火山方舟 / DeepSeek / 通义千问 / 智谱等）
- **隐私**：接口密钥只保存在当前浏览器会话；本地小助手只在本机运行，不上传、不修改原图纸
- **部署**：代码在 GitHub，Streamlit Community Cloud 一键部署（主分支 / `app.py`）
- **局限**：生成内容需由技术人员审核后方可用于投标；页数为估算值，请以 Word 实际排版为准；明标导出模板可按招标文件“投标文件格式”自行调整；AutoCAD 2010 及以上格式 DWG 请用本地小助手提取文字包（或另存为 DXF / 2004 格式 DWG）；AI 平面图解读依赖上传文件可提取的文字与你补充的现场信息；工标网在线查询依赖运行环境外网连接
""")

    with st.expander("大模型接口配置示例（火山方舟 / DeepSeek）"):
        st.code("""# 火山方舟（豆包）
接口地址: https://ark.cn-beijing.volces.com/api/v3
主模型名称: doubao-seed-2-1-lite-260915（或控制台创建的推理接入点编号）
轻量模型名称: doubao-seed-2-0-mini-260428（与主模型共用同一接口地址和密钥；未开通则自动降级主模型）
接口密钥: 在火山方舟控制台获取

# DeepSeek
接口地址: https://api.deepseek.com/v1
模型名称: deepseek-chat
接口密钥: 在 DeepSeek 开放平台获取

# 通义千问（DashScope 兼容模式）
接口地址: https://dashscope.aliyuncs.com/compatible-mode/v1
模型名称: qwen-plus""", language="text")

    st.caption("平台版本 v1.17 · 左侧功能栏焕新 + 技术标行业方向 + 行业标准规范自动切换 + 正文写完自动核验修正法律/标准规范 + 资源表图片识别/粘贴批量加行与重复过滤；完整保留 v1.16 可编辑目录、资源与进度前移、施工平面图 AI 问答、危大识别小 Agent、室外工程归类、资料助手及 v1.15 案例知识库 · 仅用于内部技术标编制辅助")

# --------------------------------------------------------------------------- #
# ⑩ 资料助手（规范查询 / 资料查阅 / 杂项处理）
# --------------------------------------------------------------------------- #
with t_helper:
    st.markdown("#### 🧩 资料查阅与杂项助手")
    st.caption("可以问规范编号、查法规危大要求、润色正文、做格式校对或处理杂项文字。"
               "「规范标准查询」优先查平台已核验规范目录，无需大模型接口；其他模式需先在左侧配置大模型接口。")
    _hcfg = get_api_cfg()
    _hllm_on = bool(_hcfg["api_key"] and _hcfg["base_url"] and _hcfg["model"])
    _helper_modes = ["规范标准查询", "资料查阅", "文本润色", "格式校对", "杂项咨询"]
    with st.container(border=True):
        _hc1, _hc2 = st.columns([1, 2.4])
        _hmode = _hc1.selectbox("任务类型", _helper_modes, key="helper_mode_sel")
        _hq = _hc2.text_area("输入问题或需要处理的文字", height=110, key="helper_query",
                             placeholder="例如：SL/T 631.1-2025 的全称是什么？ / 帮我核对下面这段编制依据的规范编号…… / 把这段施工部署改得更简洁专业……")
        _hb1, _hb2 = st.columns([1.2, 1.8])
        _hgo = _hb1.button("🔎 查询 / 处理", type="primary", key="helper_go", width="stretch",
                           disabled=not _hq.strip() or (not _hllm_on and _hmode != "规范标准查询"))
        if not _hllm_on and _hmode != "规范标准查询":
            _hb2.caption("该模式需要大模型接口；可先切到「规范标准查询」（无需接口）。")
        elif not _hllm_on:
            _hb2.caption("规范标准查询可离线使用平台核验目录；目录未收录的标准会提示工标网人工核验。")
        else:
            _hb2.caption(f"当前模型：{_hcfg.get('model', '—')}；通用问题调用所选模型，规范问题优先返回核验目录。")
        if _hgo and _hq.strip():
            with st.spinner("资料助手正在查询/处理…"):
                try:
                    _hres = helper_agent.run_helper(_hq.strip(), _hcfg, _hmode)
                    st.session_state["helper_result"] = {"mode": _hmode, "q": _hq.strip(), "res": _hres,
                                                         "time": time.strftime("%m-%d %H:%M")}
                    st.session_state.pop("helper_err", None)
                except Exception as _he:  # noqa
                    st.session_state["helper_err"] = str(_he)[:400]
        if st.session_state.get("helper_err"):
            st.error("处理失败：" + str(st.session_state["helper_err"]))
        _hl = st.session_state.get("helper_result") or {}
        if _hl:
            st.markdown(f"##### 📌 处理结果（{_hl.get('mode', '')} · {_hl.get('time', '')}）")
            st.caption("我的问题：" + str(_hl.get("q", ""))[:300])
            st.text_area("结果（可直接复制）", value=str(_hl.get("res", "")), height=280, key="helper_result_show")
            if _hl.get("mode") == "文本润色" and str(_hl.get("res", "")).strip():
                st.download_button("⬇️ 下载润色结果 TXT", str(_hl.get("res", "")).encode("utf-8"),
                                   file_name=f"润色结果_{time.strftime('%Y%m%d_%H%M')}.txt", mime="text/plain",
                                   key="helper_res_dl")
    with st.container(border=True):
        st.markdown("##### 📖 常见任务怎么用")
        st.markdown("""
- **规范标准查询**：输入规范名称、编号或关键词（如“给水排水管道工程施工及验收规范”“GB 50242”），先查平台核验目录；目录未收录会给工标网查询链接或在线查询。
- **资料查阅**：问法律法规、危大工程管理、施工常识、评分办法理解等；助手优先给结论再给要点，并尽量用通俗语言解释专业术语。
- **文本润色**：粘贴一段正文，可要求“更简洁/更正式/更有条理/不少于X字”等；结果只作为参考，正式写入请在⑥正文生成中编辑后保存。
- **格式校对**：粘贴编制依据、目录、表格文字等，快速检查错别字、编号格式、标点与层级；涉及规范编号仍建议到⑦审标与导出做一次批量核验。
- **杂项咨询**：平台怎么用、流程怎么排、某个页面按钮什么意思等都可以问。
""")
    with st.container(border=True):
        st.markdown("##### 💡 平台给你的新手建议")
        for _ti, _tip in enumerate(helper_agent.PLATFORM_TIPS):
            st.markdown(f"- **{_tip['title']}**：{_tip['detail']}")
