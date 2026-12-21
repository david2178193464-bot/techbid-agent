# -*- coding: utf-8 -*-
"""技术标智能编制平台（Streamlit）。

功能：招标要求解析 → 工程量清单解析 → 评分权重目录/页数分配 → 正文生成（大模型/离线草稿）
→ 人材机/进度横道图/危大工程表 → 暗标合规 Word 导出 → 暗标体检。
"""
import copy
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import streamlit as st

import core.checker as checker
import core.docx_export as docx_export
import core.kb as kb
import core.llm as llm
import core.parser as parser
import core.tables as tables
import core.writer as writer

st.set_page_config(page_title="技术标智能编制平台", page_icon="📑", layout="wide")

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
STATUS_ICON = {"pass": "✅ 通过", "warn": "⚠️ 警告", "fail": "❌ 不通过"}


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
    outline = copy.deepcopy(parser.DEFAULT_OUTLINE)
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
        "source_note": "自定义项目：招标要求由上传的招标文件自动识别，评分项由用户确认/编辑。",
    }


def get_api_cfg():
    prov = st.session_state.get("prov") or next(iter(llm.PROVIDERS))
    d = llm.PROVIDERS[prov]
    return {
        "provider": prov,
        "base_url": st.session_state.get(f"base_{prov}", d["base_url"]),
        "model": st.session_state.get(f"model_{prov}", d["model"]),
        "api_key": st.session_state.get("api_key", ""),
        "temperature": float(st.session_state.get("temperature", 0.6)),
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


def render_custom_setup():
    """自定义项目：上传招标文件并确认关键信息。"""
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
    st.title("📑 技术标智能编制平台")
    st.caption("招标解析 · 目录配页 · 正文生成 · 暗标合规导出")

    options = {f"{p['short']}｜{p['category']}": p["id"] for p in kb.PROJECTS}
    options["＋ 自定义项目（上传招标文件）"] = "custom"
    sel_label = st.selectbox("① 选择标的 / 项目", list(options.keys()), index=0)
    pid = options[sel_label]

    st.divider()
    with st.expander("⚙️ 大模型 API 设置（可选）", expanded=False):
        prov = st.selectbox("模型服务商", list(llm.PROVIDERS.keys()), key="prov")
        d = llm.PROVIDERS[prov]
        st.text_input("API Base URL", value=d["base_url"], key=f"base_{prov}")
        st.text_input("模型名称 / 接入点 ID", value=d["model"], key=f"model_{prov}")
        st.text_input("API Key", type="password", key="api_key",
                      help="仅保存在当前浏览器会话中，不会写入仓库或服务器。")
        st.slider("温度 temperature", 0.0, 1.0, 0.6, 0.05, key="temperature")
        st.caption("不配置 API Key 时，平台使用内置要点库生成“离线要点草稿”，目录、配页、表格、暗标导出与体检功能不受影响。")
    st.divider()
    st.caption("数据来源：三套真实招标文件——河北金融学院学生宿舍一标段（施工总承包·暗标）、河北交通职业技术学院二标段（EPC·暗标）、广元市启明星危险废物渣场地下水污染综合防治工程（施工总承包·明标）的评分办法、编制要求与工程量清单。")

# --------------------------------------------------------------------------- #
# 读取当前项目
# --------------------------------------------------------------------------- #
custom = st.session_state.get("custom_project")
if pid == "custom" and custom is None:
    render_custom_setup()
    st.stop()
project = custom if pid == "custom" else kb.get_project(pid)

pid_key = project["id"]
if "sections" not in st.session_state:
    st.session_state["sections"] = {}
if pid_key not in st.session_state["sections"]:
    st.session_state["sections"][pid_key] = {}
sections = st.session_state["sections"][pid_key]

# --------------------------------------------------------------------------- #
# 顶部项目头部
# --------------------------------------------------------------------------- #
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

tabs = st.tabs(["① 招标解析", "② 工程量清单", "③ 目录与页数", "④ 正文生成",
                "⑤ 资源与进度", "⑥ " + ("暗标体检与导出" if DARK else "格式体检与导出"), "⑦ 平台说明"])

# --------------------------------------------------------------------------- #
# ① 招标解析
# --------------------------------------------------------------------------- #
with tabs[0]:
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

    st.markdown("##### 技术暗标编制要求（对照检查表）" if DARK else "技术标编制要求（明标对照表）")
    dark_df = pd.DataFrame(project["dark"]["rules"]).rename(columns={"k": "要求项", "v": "具体要求"})
    st.dataframe(dark_df, hide_index=True, width="stretch")
    if project["dark"].get("penalty"):
        st.warning("⚠️ 违规后果：" + project["dark"]["penalty"])

# --------------------------------------------------------------------------- #
# ② 工程量清单
# --------------------------------------------------------------------------- #
with tabs[1]:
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
                    boq = cached_parse_boq(up_boq.getvalue())
                    st.session_state[f"boq_{pid_key}"] = boq
                except Exception as e:  # noqa
                    st.error(f"清单解析失败：{e}")
        elif st.session_state.get(f"boq_{pid_key}"):
            boq = st.session_state[f"boq_{pid_key}"]

    if boq:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("清单项总数", f"{boq['item_count']:,}")
        c2.metric("单位工程数", len(boq["unit_projects"]))
        c3.metric("单类最多项", boq["unit_projects"][0]["name"] if boq["unit_projects"] else "—")
        c4.metric("最多项数", boq["unit_projects"][0]["items"] if boq["unit_projects"] else 0)

        col_a, col_b = st.columns([1, 1.3])
        with col_a:
            st.markdown("##### 各单位工程清单项数")
            dfu = pd.DataFrame(boq["unit_projects"]).rename(columns={"name": "单位工程", "items": "清单项数"})
            st.dataframe(dfu, hide_index=True, width="stretch", height=320)
            st.bar_chart(dfu.set_index("单位工程")["清单项数"].head(12))
        with col_b:
            st.markdown("##### 主要工程量（按数量排序）")
            top = pd.DataFrame(boq["top_items"])[["unit_project", "name", "unit", "qty"]].rename(
                columns={"unit_project": "单位工程", "name": "项目名称", "unit": "单位", "qty": "数量"})
            st.dataframe(top.head(40), hide_index=True, width="stretch", height=360)
            st.download_button("⬇️ 下载主要工程量 CSV", top.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{project['short']}_主要工程量.csv", mime="text/csv")
        if boq.get("key_qty"):
            st.markdown("##### 关键工程量汇总（按关键词粗聚合）")
            st.dataframe(pd.DataFrame(list(boq["key_qty"].items()), columns=["类别", "合计"]), hide_index=True)
        st.caption("说明：清单解析按 12 位项目编码识别清单项，名称/单位/数量为容错提取结果，用于正文写作与资源配置参考，不作为计价依据。")
    else:
        if not project.get("boq") and "工程总承包" not in project.get("category", ""):
            st.caption("上传工程量清单 PDF 后，平台将按项目编码识别清单项、汇总各单位工程及主要工程量。")

# --------------------------------------------------------------------------- #
# ③ 目录与页数
# --------------------------------------------------------------------------- #
with tabs[2]:
    st.markdown("#### 按评分分值权重分配目录与页数")
    c1, c2, c3 = st.columns([1.1, 1, 1.4])
    with c1:
        page_limit = st.number_input("技术标页数上限（页）" if PAGE_LIMITED else "规划页数（明标不限页数，默认建议值）",
                                     min_value=20, max_value=500,
                                     value=int(project["page_limit"]), step=5, key=f"limit_{pid_key}")
    with c2:
        st.metric("分配后总页数", f"{fmt_pages(page_limit)} 页")
    with c3:
        st.caption(("分配口径：一级章节按评分分值占比分配；同一章内各小节平均分配。每页按约 780 字折算"
                    "（宋体四号、固定行距 30 磅、A4 页边距 2.5/2cm 的排版条件）。") if DARK else
                   ("分配口径：一级章节按施工组织设计评分分值占比分配（附表章预留 1 分权重）；同一章内各小节平均分配。"
                    "明标不限页数，此处为规划篇幅，可自行调大调小；每页按约 780 字估算。"))

    plan = kb.build_plan(project, page_limit=page_limit)
    st.session_state[f"plan_{pid_key}"] = plan

    rows = []
    for ch in plan["chapters"]:
        rows.append({"章节": ch["no"], "章节名称": ch["title"], "分值": ch["score"],
                     "分值占比": f"{ch['score'] / max(1, sum(c['score'] for c in plan['chapters'])) * 100:.1f}%",
                     "分配页数": fmt_pages(ch["pages"]), "目标字数": f"{ch['chars']:,}", "小节数": len(ch["units"])})
    dfp = pd.DataFrame(rows)
    st.dataframe(dfp, hide_index=True, width="stretch")

    st.markdown("##### 章节目录与二级小节（含写作要点）")
    for ch in plan["chapters"]:
        with st.expander(f"{ch['no']} {ch['title']} — {ch['score']:g} 分 / {fmt_pages(ch['pages'])} 页 / {ch['chars']:,} 字", expanded=False):
            st.caption("评分标准：" + next((r["criteria"] for r in project.get("rubric", [])
                                         if str(ch["no"]) in [str(x) for x in r.get("chapters", [])]), "—"))
            ur = []
            for u in ch["units"]:
                ur.append({"编号": u["num"], "小节标题": u["title"], "页数": fmt_pages(u["pages"]),
                           "目标字数": f"{u['chars']:,}", "建议子结构": "；".join(u.get("hint", [])[:5]),
                           "写作要点数": len(u["points"])})
            st.dataframe(pd.DataFrame(ur), hide_index=True, width="stretch")

    st.download_button("⬇️ 下载目录与页数分配 CSV",
                       dfp.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{project['short']}_目录与页数分配.csv", mime="text/csv")

# --------------------------------------------------------------------------- #
# ④ 正文生成
# --------------------------------------------------------------------------- #
with tabs[3]:
    st.markdown("#### 正文生成（逐小节生成，可人工编辑）")
    cfg = get_api_cfg()
    llm_on = bool(cfg["api_key"] and cfg["base_url"] and cfg["model"])
    all_units = [(ch, u) for ch in plan["chapters"] for u in ch["units"]]
    total_u = len(all_units)
    done_u = sum(1 for _, u in all_units if (sections.get(u["id"]) or {}).get("text"))
    total_chars = sum(writer.estimate_chars((sections.get(u["id"]) or {}).get("text", "")) for _, u in all_units)
    est_pages = total_chars / kb.CHARS_PER_PAGE

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("已生成小节", f"{done_u} / {total_u}")
    m2.metric("正文字数（估算）", f"{total_chars:,}")
    m3.metric("折合页数（估算）", f"{est_pages:.1f} / {plan['page_limit']:g}")
    m4.metric("生成模式", f"大模型 · {cfg['model']}" if llm_on else "离线要点草稿")

    if not llm_on:
        st.info("未配置大模型 API Key：将使用内置要点库生成“离线要点草稿”（结构完整、要点齐全，文字较简略）。"
                "在左侧「⚙️ 大模型 API 设置」填入 API Key 后，可按招标评分标准生成完整正文。")
    else:
        st.success(f"已配置大模型：{cfg['provider']} / {cfg['model']}（API Key 仅存于当前会话）")

    labels = [f"{u['num']}{u['title']}" for _, u in all_units]
    id_by_label = {lab: u["id"] for lab, (_, u) in zip(labels, all_units)}
    unit_by_id = {u["id"]: (ch, u) for ch, u in all_units}

    pending_labels = [lab for lab, (_, u) in zip(labels, all_units) if not (sections.get(u["id"]) or {}).get("text")]
    c_sel, c_btn = st.columns([2.4, 1])
    with c_sel:
        picked = st.multiselect("选择要生成的小节（可搜索）", options=labels, default=pending_labels[:1],
                                key=f"picked_{pid_key}", placeholder="输入关键词搜索小节，如：质量、进度、防水")
    with c_btn:
        st.write("")
        st.write("")
        go_sel = st.button("🚀 生成所选小节", type="primary", width="stretch")
        go_all = st.button(f"⏭ 生成全部未生成（{len(pending_labels)} 节）", width="stretch", disabled=not pending_labels)

    def run_generation(target_ids):
        todo = [(unit_by_id[i][0], unit_by_id[i][1]) for i in target_ids]
        if not todo:
            return
        progress = st.progress(0.0, text="准备生成…")
        status_box = st.empty()
        errors = []
        done = 0

        def one(ch, u):
            return u["id"], writer.generate_section(project, ch, u, cfg if llm_on else None)

        with ThreadPoolExecutor(max_workers=4 if llm_on else 8) as ex:
            futs = {ex.submit(one, ch, u): u for ch, u in todo}
            for fut in as_completed(futs):
                u = futs[fut]
                try:
                    uid, (text, src) = fut.result()
                    sections[uid] = {"text": text, "source": src}
                except Exception as e:  # noqa
                    errors.append(f"{u['num']}{u['title']}：{e}")
                done += 1
                progress.progress(done / len(todo), text=f"已完成 {done}/{len(todo)} 节")
                status_box.caption(f"正在生成：{u['num']}{u['title']}")
        progress.empty()
        status_box.empty()
        for uid in target_ids:
            st.session_state.pop(f"ta_{pid_key}_{uid}", None)
        if errors:
            st.error("以下小节生成失败（已保留原内容）：\n\n" + "\n".join(f"- {e}" for e in errors[:10]))
        st.rerun()

    if go_sel and picked:
        run_generation([id_by_label[x] for x in picked])
    if go_all and pending_labels:
        run_generation([id_by_label[x] for x in pending_labels])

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
                src_tag = {"llm": "🤖 大模型生成", "offline": "📝 离线要点草稿", "manual": "✍️ 人工编辑"}.get(item.get("source", ""), "⬜ 未生成")
                st.markdown(f"**{u['num']}{u['title']}**  · 目标 {u['chars']:,} 字 / {fmt_pages(u['pages'])} 页 · {src_tag} · 当前 {writer.estimate_chars(text):,} 字")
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
                    sections[u["id"]] = {"text": new_text, "source": "manual" if new_text else item.get("source", "")}

# --------------------------------------------------------------------------- #
# ⑤ 资源与进度
# --------------------------------------------------------------------------- #
with tabs[4]:
    st.markdown("#### 施工资源计划与进度横道图")
    st.caption("以下表格按本工程建筑面积、单体数量自动折算生成，导出 Word 时自动插入对应小节（如“拟投入本工程的主要施工设备表”“主要施工资源配置”“危大工程安全管理措施”等）。")

    st.markdown("##### 1. 拟投入本工程的主要施工设备表")
    mech = tables.mech_table(project)
    df_mech = pd.DataFrame(mech["rows"], columns=mech["columns"])
    st.dataframe(df_mech, hide_index=True, width="stretch", height=300)

    st.markdown("##### 2. 拟配备本工程的试验和检测仪器设备表")
    inst = tables.instrument_table(project)
    df_inst = pd.DataFrame(inst["rows"], columns=inst["columns"])
    st.dataframe(df_inst, hide_index=True, width="stretch", height=300)

    st.markdown("##### 3. 拟投入本工程的劳动力计划表")
    lab = tables.labor_table(project)
    df_lab = pd.DataFrame(lab["rows"], columns=lab["columns"])
    st.dataframe(df_lab, hide_index=True, width="stretch")

    st.markdown("##### 4. 本工程危大工程清单及管控措施表")
    hz = tables.hazard_table(project)
    st.dataframe(pd.DataFrame(hz["rows"], columns=hz["columns"]), hide_index=True, width="stretch")

    st.markdown("##### 5. 施工进度计划横道图")
    st.caption(f"总工期 {project.get('duration_days', '—')} 日历天；横轴为累计天数刻度（黑色实心条为工作时段）。")
    st.html(tables.gantt_html(project)) if hasattr(st, "html") else st.markdown(tables.gantt_html(project), unsafe_allow_html=True)

    st.markdown("##### 6. 项目目标分解及考核表")
    tg = tables.target_table(project)
    st.dataframe(pd.DataFrame(tg["rows"], columns=tg["columns"]), hide_index=True, width="stretch")

# --------------------------------------------------------------------------- #
# ⑥ 暗标体检与导出
# --------------------------------------------------------------------------- #
with tabs[5]:
    if DARK:
        st.markdown("#### 一、导出暗标合规 Word")
        export_tip = ("导出格式严格按暗标要求：A4、上2.5cm其余2cm、宋体四号、固定行距30磅、左对齐、"
                      "首行缩进2字符、段前段后0、无页眉页脚页码、无目录。")
        btn_label = "📄 生成暗标合规 Word"
        dl_label = "⬇️ 下载 技术标（暗标）Word"
        dl_name = f"{project['short']}_技术标_暗标.docx"
        check_title = "##### 导出文件暗标自检结果"
        part2_title = "#### 二、已有技术标暗标体检（上传 .docx）"
        submit_label = "🔍 开始暗标体检"
        note = ("说明：体检依据招标文件暗标编制要求实现，覆盖版式、字体、行距、缩进、页眉页脚、目录、中文标点、"
                "身份信息和页数估算；不同招标文件的要求可能存在细微差异，请以具体招标文件为准。")
    else:
        st.markdown("#### 一、导出明标规范 Word（含封面、目录、页码）")
        export_tip = ("导出格式按平台明标模板：A4、上2.54/下2.54/左3.0/右2.5cm、一级标题黑体三号、二级标题黑体四号、"
                      "正文宋体小四、1.5倍行距、首行缩进2字符；含封面、目录域、页眉及“第X页 共Y页”页码；"
                      "自动插入施工设备、检测仪器、劳动力、进度横道图、危大工程等表格。")
        btn_label = "📄 生成明标规范 Word"
        dl_label = "⬇️ 下载 技术标（明标）Word"
        dl_name = f"{project['short']}_技术标_明标.docx"
        check_title = "##### 导出文件格式自检结果"
        part2_title = "#### 二、已有技术标格式体检（上传 .docx）"
        submit_label = "🔍 开始格式体检"
        note = ("说明：明标体检核对平台通用技术标模板（页面、黑体标题、宋体小四正文、1.5倍行距、缩进、目录、"
                "页眉页码、封面），不检查暗标禁用词；页数为估算值，请以 Word 实际页码为准。")

    filled = sum(1 for ch in plan["chapters"] for u in ch["units"] if (sections.get(u["id"]) or {}).get("text"))
    total_u = sum(len(ch["units"]) for ch in plan["chapters"])
    st.caption(f"当前已生成 {filled}/{total_u} 小节；未生成的小节导出为“本节内容待补充。”。" + export_tip)

    c_ex1, c_ex2 = st.columns([1, 1.2])
    if c_ex1.button(btn_label, type="primary", width="stretch"):
        try:
            data = docx_export.build_docx(project, plan, sections, include_tables=True)
            st.session_state[f"docx_{pid_key}"] = data
            st.session_state[f"docx_check_{pid_key}"] = checker.check_docx(
                data, page_limit=plan["page_limit"], is_dark=DARK)
        except Exception as e:  # noqa
            st.error(f"导出失败：{e}")

    docx_bytes = st.session_state.get(f"docx_{pid_key}")
    if docx_bytes:
        c_ex2.download_button(dl_label, docx_bytes, file_name=dl_name,
                              mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                              width="stretch")

    if docx_bytes and st.session_state.get(f"docx_check_{pid_key}"):
        st.markdown(check_title)
        render_check_results(st.session_state[f"docx_check_{pid_key}"])

    st.divider()
    st.markdown(part2_title)
    with st.form("ext_check_form"):
        up_doc = st.file_uploader("上传已有技术标 Word（.docx）", type=["docx"], key="ext_doc")
        if DARK:
            c1, c2, c3 = st.columns([1.3, 1, 1])
            comp = c1.text_input("投标人名称（可选，用于排查身份信息）", key="ext_comp")
            person = c2.text_input("人员姓名（逗号分隔，可选）", key="ext_person")
            plim = c3.number_input("页数上限", min_value=20, max_value=500, value=int(project["page_limit"]), step=5, key="ext_lim")
        else:
            c1, c2 = st.columns([1.3, 1])
            comp = c1.text_input("投标人名称（可选，用于核对）", key="ext_comp")
            person = c2.text_input("人员姓名（逗号分隔，可选）", key="ext_person")
            plim = int(project["page_limit"])
        submitted = st.form_submit_button(submit_label)
    ext_res_key = f"ext_check_res_{pid_key}"
    if submitted:
        if up_doc is None:
            st.warning("请先上传 .docx 文件。")
        else:
            try:
                res = checker.check_docx(up_doc.getvalue(),
                                         company_names=[comp] if comp.strip() else [],
                                         person_names=[p.strip() for p in re.split(r"[,，、;；]", person) if p.strip()],
                                         page_limit=plim, is_dark=DARK)
                st.session_state[ext_res_key] = res
            except Exception as e:  # noqa
                st.error(f"体检失败：{e}")

    if st.session_state.get(ext_res_key):
        st.markdown("##### 体检结果")
        render_check_results(st.session_state[ext_res_key])
        st.caption(note)

# --------------------------------------------------------------------------- #
# ⑦ 平台说明
# --------------------------------------------------------------------------- #
with tabs[6]:
    st.markdown("#### 平台定位与工作流")
    st.markdown("""
本平台把《AI 应用成果征集表——技术标编制及施工方案审核应用》中的 7 步人工编制流程，拆成可执行的模块，
并把三套真实招标文件（河北金融学院学生宿舍一标段·暗标、河北交通职业技术学院二标段·EPC暗标、广元市启明星危险废物渣场地下水污染综合防治工程·明标）的评分办法、编制要求、工程量清单与样本目录内置为“知识底座”。
""")
    flow = pd.DataFrame([
        ("1. 导入招标文件、工程量清单，输出编制标准/工程概况", "① 招标解析 / ② 工程量清单：自动识别页数限制、暗标/明标规则、评分项、清单项并结构化展示"),
        ("2. 依据评审项生成目录，按分值分配页数", "③ 目录与页数：按评分分值占比自动配页、折算目标字数，逐章展开二级目录"),
        ("3. 自动输出机械、仪器、劳动力表格及进度图", "⑤ 资源与进度：按项目类型（房建/环境修复）折算资源表、危大工程清单、进度横道图、目标分解表"),
        ("4. 按目录分块生成标书正文，人工审核微调", "④ 正文生成：逐小节调用大模型 API 生成，或离线要点草稿；支持在线编辑"),
        ("5. 大篇幅标书扩展三、四级目录分块生成", "④ 正文生成：按“一级章节 → 二级小节”分块生成，小节内使用（1）（2）编号扩展"),
        ("6. 暗标格式与内容一致性质检", "⑥ 体检：暗标 14 项暗标合规检查；明标核对通用模板格式、封面、目录、页眉页码与完整性"),
        ("7. 导出合规技术标", "⑥ 导出：暗标一键生成暗标合规 Word；明标一键生成含封面、目录、页码的规范 Word"),
    ], columns=["原成果流程", "平台对应模块"])
    st.dataframe(flow, hide_index=True, width="stretch")

    st.markdown("#### 内置知识与数据")
    col1, col2 = st.columns(2)
    with col1:
        st.markdown(f"""
- **预置标的 1**：河北金融学院学生宿舍建设项目工程施工一标段（施工总承包，暗标 80 分，页数 ≤150 页，含 1546 条工程量清单项）
- **预置标的 2**：河北交通职业技术学院栾城校区 5#学生宿舍、1#食堂建设项目工程总承包（二标段）（EPC，暗标 100 分，页数 ≤100 页）
- **预置标的 3**：广元市启明星危险废物渣场地下水污染综合防治工程（第二次）施工标段（施工总承包·**明标**，施工组织设计 24 分 / 9 项评分因素，工期 240 日历天，79 条清单项，环境修复类人材机模板）
- **知识库**：{len(kb.KNOWLEDGE.get('entries', []))} 类章节写作要点 + 三套样本标书的二级目录结构
- **资源模板**：房建及环境修复两套（施工机械 {len(kb.TEMPLATES.get('mech', []))}+{len(kb.TEMPLATES.get('env_mech', []))} 项、试验检测仪器 {len(kb.TEMPLATES.get('instruments', []))}+{len(kb.TEMPLATES.get('env_instruments', []))} 项、劳动力工种 {len(kb.TEMPLATES.get('labor', []))}+{len(kb.TEMPLATES.get('env_labor', []))} 个、危大工程 {len(kb.TEMPLATES.get('hazards', []))}+{len(kb.TEMPLATES.get('env_hazards', []))} 项）
""")
    with col2:
        st.markdown("""
- **技术架构**：Streamlit + Python；`pymupdf` 解析 PDF、`python-docx` 读写 Word；大模型走 OpenAI 兼容接口（火山方舟 / DeepSeek / 通义千问 / 智谱等）
- **隐私**：API Key 只保存在当前浏览器会话；不上传、不写日志、不写入仓库
- **部署**：代码在 GitHub，Streamlit Community Cloud 一键部署（main 分支 / `app.py`）
- **局限**：生成内容需由技术人员审核后方可用于投标；页数为估算值，请以 Word 实际排版为准；明标导出模板可按招标文件“投标文件格式”自行调整
""")

    with st.expander("大模型 API 配置示例（火山方舟 / DeepSeek）"):
        st.code("""# 火山方舟（豆包）
Base URL: https://ark.cn-beijing.volces.com/api/v3
模型名称: 控制台创建的推理接入点 ID（如 ep-2025xxxx）或支持的模型名
API Key : 在火山方舟控制台获取

# DeepSeek
Base URL: https://api.deepseek.com/v1
模型名称: deepseek-chat
API Key : 在 DeepSeek 开放平台获取

# 通义千问（DashScope 兼容模式）
Base URL: https://dashscope.aliyuncs.com/compatible-mode/v1
模型名称: qwen-plus""", language="text")

    st.caption("平台版本 v1.1 · 依据三套真实招标文件整理（两套暗标 + 一套明标） · 仅用于内部技术标编制辅助")
