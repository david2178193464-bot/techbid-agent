# -*- coding: utf-8 -*-
"""招标文件、工程量清单解析（PDF / DOCX / TXT）。

只做“通用规则识别”：页数限制、暗标规则、项目基本信息、清单项。
识别不到的字段由用户在界面补充，避免把不确定的结果当成事实。
"""
import io
import re
from collections import Counter, defaultdict

CODE_RE = re.compile(r"^\d{9,12}[A-Z]?\d{0,4}$")
UNITS = {"m2", "m3", "m", "t", "kg", "个", "台", "套", "组", "项", "樘", "块", "根", "米", "座", "处",
         "系统", "端子", "台班", "kw", "kW", "m²", "m³", "千米", "km", "件", "只", "付", "对", "盘", "口",
         "孔", "棵", "株", "延长米", "张", "条", "段", "间"}


# --------------------------------------------------------------------------- #
# 文本提取
# --------------------------------------------------------------------------- #
def extract_pdf_text(data: bytes, max_pages: int = None) -> str:
    import fitz  # pymupdf
    doc = fitz.open(stream=data, filetype="pdf")
    n = len(doc) if max_pages is None else min(len(doc), max_pages)
    return "\n".join(doc[i].get_text() for i in range(n))


def extract_docx_text(data: bytes) -> str:
    from docx import Document
    d = Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs]
    for tb in d.tables:
        for row in tb.rows:
            parts.append("\t".join(c.text for c in row.cells))
    return "\n".join(parts)


def extract_text(filename: str, data: bytes, max_pages: int = None) -> str:
    name = (filename or "").lower()
    if name.endswith(".pdf") or data[:4] == b"%PDF":
        return extract_pdf_text(data, max_pages=max_pages)
    if name.endswith(".docx"):
        return extract_docx_text(data)
    if name.endswith((".txt", ".md")):
        return data.decode("utf-8", errors="ignore")
    raise ValueError("暂不支持该格式，请上传 PDF / DOCX / TXT")


# --------------------------------------------------------------------------- #
# 招标文件关键字段识别
# --------------------------------------------------------------------------- #
def _first(pattern, text, flags=0):
    m = re.search(pattern, text, flags)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def parse_tender(text: str) -> dict:
    """从招标文件全文中尽可能识别关键要求（识别不到的返回空串/None）。"""
    t = re.sub(r"[ \t\u3000]+", " ", text)
    out = {}

    # 技术标页数限制
    page_limit = None
    for pat in [r"技术标页数[^0-9]{0,12}(\d{2,3})\s*页",
                r"技术标[^\n。]{0,24}?不超过\s*(\d{2,3})\s*页",
                r"技术标.{0,12}页数.{0,12}(\d{2,3})\s*页"]:
        m = re.search(pat, t)
        if m:
            page_limit = int(m.group(1))
            break
    out["page_limit"] = page_limit
    # 明标识别：前附表出现“是否采用‘暗标’评审方式 … 不采用”时按明标处理
    compact = re.sub(r"\s+", "", t)
    open_mark = re.search(r"是否采用[“\"']?暗标[”\"']?(?:评审方式)?[（(]?[：:]?(?:☑|■|√|是)?不采用", compact) or \
        re.search(r"暗标[”\"']?评审方式[：:]*[☑■√]?不采用", compact)
    if open_mark:
        out["has_dark"] = False
    else:
        out["has_dark"] = "暗标" in t and not bool(re.search(r"[☑■√]不采用", compact))
    out["is_open"] = not out["has_dark"]

    out["name"] = _first(r"(?:项目名称|工程名称)[：:]\s*([^\n]{4,80})", t)
    out["owner"] = _first(r"招标人[：:]\s*([^\n（(]{2,40})", t)
    out["agency"] = _first(r"招标代理机构[：:]\s*([^\n（(]{2,40})", t)
    out["location"] = _first(r"(?:建设地点|项目位于)[：:]\s*([^\n]{4,80})", t) or \
        _first(r"建设地点[：:]\s*([^\n]{4,80})", t)
    out["duration"] = _first(r"(?:计划工期|总工期)[：:]\s*([^\n。]{4,60})", t)
    out["quality"] = _first(r"质量标准[：:]\s*([^\n。]{2,60})", t)
    out["limit_price"] = _first(r"最高投标限价[^\d]{0,12}([\d,\.]{5,20})", t)
    out["area"] = _first(r"总建筑面积[^\d]{0,8}([\d,\.]+)\s*(?:平方米|㎡|m2)", t)
    out["scope"] = _first(r"招标范围和内容[：:]\s*([^\n]{4,120})", t)

    # 暗标规则原文片段
    i = t.find("技术暗标编制")
    out["dark_snippet"] = t[i:i + 1200] if i >= 0 else ""
    # 页数处罚说明
    out["page_penalty"] = _first(r"(技术标[^\n]{0,20}超过[^\n。]{0,40}?60%[^\n。]*)", t)

    # 评分项识别（启发式：只识别出现过的名称，分值交给界面编辑确认）
    known_items = ["施工部署及现场平面布置", "施工方法及主要技术措施", "工程质量保证措施",
                   "安全生产及文明施工措施", "施工进度计划及保证措施", "主要施工机具", "设计部分",
                   "施工部分", "总体项目管理方案"]
    norm = re.sub(r"\s+", "", t)
    out["rubric_hits"] = [k for k in known_items if k.replace(" ", "") in norm]
    return out


def default_rubric():
    """自定义项目的默认评分项（6 项，可在界面修改）。"""
    return [
        {"no": 1, "item": "施工部署及现场平面布置", "score": 15, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["1"]},
        {"no": 2, "item": "施工方法及主要技术措施", "score": 15, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["2"]},
        {"no": 3, "item": "工程质量保证措施", "score": 15, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["3"]},
        {"no": 4, "item": "安全生产及文明施工措施", "score": 15, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["4"]},
        {"no": 5, "item": "施工进度计划及保证措施", "score": 10, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["5"]},
        {"no": 6, "item": "主要施工机具、劳动力使用计划", "score": 10, "criteria": "科学合理；较科学合理；一般；不合理或缺项", "chapters": ["6"]},
    ]


DEFAULT_DARK = {
    "summary": "技术暗标：不做封面和目录；A4；黑色；宋体四号常规；行距固定值30磅；页边距上2.5cm其余2cm；左对齐、首行缩进2字符；无页眉页脚页码；不得出现可识别投标人身份的信息。",
    "rules": [
        {"k": "封面和目录", "v": "技术标（暗标）部分不做封面和目录，不得设置目录"},
        {"k": "版面", "v": "A4纸张大小"},
        {"k": "颜色", "v": "所有文字、图表均为黑色"},
        {"k": "字体", "v": "标题及正文采用“宋体”四号“常规”字；图、表内字体字号不作要求；全部使用中文标点；不得加粗、加色、倾斜、下划线"},
        {"k": "页边距", "v": "上边距2.5厘米，其余均为2厘米"},
        {"k": "行距", "v": "正文行间距为固定值30磅"},
        {"k": "对齐与缩进", "v": "文字内容统一左对齐；首行缩进2字符，不得有空格"},
        {"k": "段前段后", "v": "段落前后不设置空行"},
        {"k": "页眉页脚", "v": "不得设置页眉、页脚和页码"},
        {"k": "身份信息", "v": "不得出现投标人名称和其他可识别身份的字符、徽标、人员名称等标记"},
    ],
    "penalty": "",
}

DEFAULT_OPEN = {
    "summary": "明标（不采用暗标评审）：技术标允许编制封面、目录、页眉页脚及页码，可出现投标人名称、人员姓名等信息；按通用技术标格式编排，页数按招标文件规定执行（未规定时由平台建议值控制）。",
    "rules": [
        {"k": "评审方式", "v": "不采用“暗标”评审方式（明标）"},
        {"k": "封面与目录", "v": "允许设置封面和目录，建议设置目录便于评委查阅"},
        {"k": "页眉页脚与页码", "v": "允许设置页眉、页脚及页码"},
        {"k": "身份信息", "v": "允许出现投标人名称、人员姓名及业绩等身份信息"},
        {"k": "编制格式", "v": "按招标文件“投标文件格式”编写，如有必要可增加附页及招标文件规定的附表"},
        {"k": "页数要求", "v": "按招标文件规定执行；招标文件未规定时，平台按建议页数规划篇幅"},
    ],
    "penalty": "",
}

DEFAULT_OUTLINE = [
    {"no": "1", "title": "施工部署及现场平面布置", "score": 15, "children": [
        "编制依据", "工程概况", "施工部署", "施工准备", "施工现场平面布置", "施工重点难点分析及应对措施"]},
    {"no": "2", "title": "施工方法及主要技术措施", "score": 15, "children": [
        "总体施工顺序与原则", "施工测量放线技术措施", "主体结构工程施工方案及技术措施", "砌体工程施工方法及技术措施",
        "防水工程施工方法及技术措施", "机电安装工程施工方法及技术措施", "装饰装修工程施工方法及技术措施", "室外配套工程施工方法及技术措施"]},
    {"no": "3", "title": "工程质量保证措施", "score": 15, "children": [
        "质量目标", "质量管理体系及岗位职责", "质量管理制度", "分部分项工程质量保证措施", "冬季和雨季施工质量保证措施", "成品保护和工程保修工作的管理措施和承诺"]},
    {"no": "4", "title": "安全生产及文明施工措施", "score": 15, "children": [
        "安全生产及文明施工管理目标", "安全生产及文明施工管理体系及岗位职责", "安全生产及文明施工管理制度",
        "施工安全技术措施", "危大工程安全管理措施", "施工现场消防措施", "安全应急救援预案", "文明施工保证措施", "扬尘防治措施"]},
    {"no": "5", "title": "施工进度计划及保证措施", "score": 10, "children": [
        "施工进度计划编制原则", "工期分解与计划体系", "工期目标与关键节点说明", "施工总进度计划网络图和进度图", "工期保证措施"]},
    {"no": "6", "title": "主要施工机具、劳动力使用计划", "score": 10, "children": [
        "主要施工机械设备配备原则", "拟投入本工程的主要施工设备表", "主要试验和检测仪器设备配备原则",
        "拟配备本工程的试验和检测仪器设备表", "主要劳动力投入计划", "劳动力投入保证措施"]},
]


# --------------------------------------------------------------------------- #
# 工程量清单解析
# --------------------------------------------------------------------------- #
def _extract_single_projects(pages_lines: list) -> list:
    """从“工程项目清单汇总表/单项工程费汇总表”提取单体顺序和名称。"""
    out = []
    for lines in pages_lines[:60]:
        joined = "\n".join(lines)
        if "工程项目清单汇总表" not in joined and "单项工程费汇总表" not in joined:
            continue
        i = 0
        while i < len(lines):
            ln = lines[i].strip()
            # 形式一：编号、名称、合计分三行
            if re.fullmatch(r"[1-9]\d?", ln) and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                m = re.match(r"^(.+?)\s*合计$", nxt)
                if m and len(m.group(1)) <= 30:
                    nm = m.group(1).strip()
                    if nm and not nm.endswith(("工程费", "设备费")) and (int(ln), nm) not in out:
                        out.append((int(ln), nm))
                    i += 2
                    continue
            # 形式二：1 215#学生宿舍 合计
            m = re.match(r"^\s*([1-9]\d?)\s+(.+?)\s*合计\s*$", ln)
            if m and len(m.group(2)) <= 30 and (int(m.group(1)), m.group(2).strip()) not in out:
                out.append((int(m.group(1)), m.group(2).strip()))
            i += 1
        if out:
            break
    # 过滤掉“工程费/设备费/税金”等子行，保持序号稳定
    cleaned = []
    seen_no = set()
    for no, nm in sorted(out, key=lambda x: x[0]):
        nm = re.sub(r"\s+", "", nm).strip("：:;；，,")
        if not nm or nm.endswith(("工程费", "设备费及其税金", "合计")):
            continue
        if no not in seen_no:
            seen_no.add(no)
            cleaned.append({"no": no, "name": nm})
    return cleaned


def parse_boq(data: bytes, max_pages: int = None) -> dict:
    """解析工程量清单 PDF，返回清单项与汇总（按项目编码识别，容错式解析）。

    同时识别“工程项目清单汇总表”中的单体顺序，以及 ``1.1[建筑工程]`` 这类
    单位工程专业标记，为后续按 GB50300 区分单位工程（单体）/分部工程提供依据。
    """
    import fitz
    doc = fitz.open(stream=data, filetype="pdf")
    n = len(doc) if max_pages is None else min(len(doc), max_pages)
    pages_lines = []
    for pi in range(n):
        pages_lines.append([l.strip() for l in doc[pi].get_text().split("\n") if l.strip()])
    single_projects = _extract_single_projects(pages_lines)
    single_by_no = {s["no"]: s["name"] for s in single_projects}

    items = []
    cur_specialty = None
    cur_major = None
    for pi in range(n):
        lines = pages_lines[pi]
        # 识别单位工程专业标题，如 “1. 1.1[建筑工程]”“1. 2.1[建筑工程]”
        for l in lines[:8]:
            m = re.match(r"^\d+\.\s*(\d+)\.(\d+)\s*[\[【]([^\]】]{2,30})[\]】]", l)
            if m:
                cur_major = int(m.group(1))
                cur_specialty = m.group(3).strip()
                break
            m2 = re.search(r"(\d+)\.(\d+)\s*[\[【]([^\]】]{2,30})[\]】]", l)
            if m2 and ("工程" in m2.group(3) or "暂列" in m2.group(3)):
                cur_major = int(m2.group(1))
                cur_specialty = m2.group(3).strip()
                break
        for l in lines:
            m = re.search(r"工程名称[:：]\s*(\S+)", l)
            if m:
                val = m.group(1).strip()
                # 汇总页的工程名称是项目名，不覆盖当前专业；专业页才更新
                if val and not any(k in val for k in ("有限公司", "项目", "标段", "工程名称")):
                    cur_specialty = val
        for idx, l in enumerate(lines):
            if not (CODE_RE.match(l) and len(l) >= 10):
                continue
            name = lines[idx + 1] if idx + 1 < len(lines) else ""
            u = q = None
            for j in range(idx + 2, min(idx + 45, len(lines) - 1)):
                if lines[j] in UNITS:
                    u, q = lines[j], lines[j + 1]
                    break
                m = re.match(r"^([\d.]+)\s*(m2|m3|m|t|kg|个|台|套|组|项|樘|块|根|米)$", lines[j])
                if m:
                    u, q = m.group(2), m.group(1)
                    break
            try:
                qv = float(q)
            except Exception:
                qv = None
            single = single_by_no.get(cur_major, "") if cur_major is not None else ""
            items.append({"unit_project": cur_specialty or "未分类",
                          "specialty": cur_specialty or "未分类",
                          "single_project": single,
                          "code": l, "name": name, "unit": u or "", "qty": qv})
    by_unit = Counter(it["unit_project"] for it in items)
    agg = defaultdict(float)
    for it in items:
        if it["qty"] is not None:
            agg[(it["single_project"], it["unit_project"], it["name"], it["unit"])] += it["qty"]
    top = sorted([{"single_project": k[0], "unit_project": k[1], "name": k[2], "unit": k[3], "qty": round(v, 2)}
                  for k, v in agg.items()], key=lambda x: -x["qty"])[:80]
    # 主要材料/工程量关键词汇总
    kw = {"混凝土(m³)": [], "钢筋(t)": [], "模板(m²)": [], "防水(m²)": [], "砌体(m³)": [], "抹灰(m²)": []}
    for it in items:
        nm, u, q = it["name"], it["unit"], it["qty"]
        if q is None:
            continue
        if u == "m3" and ("混凝土" in nm or "垫层" in nm or "基础" in nm or "墙" in nm or "梁" in nm or "板" in nm):
            kw["混凝土(m³)"].append(q)
        if u == "t" and "钢筋" in nm:
            kw["钢筋(t)"].append(q)
        if u == "m2" and "模板" in nm:
            kw["模板(m²)"].append(q)
        if u == "m2" and ("防水" in nm or "涂膜" in nm or "卷材" in nm):
            kw["防水(m²)"].append(q)
        if u == "m3" and ("砌块" in nm or "砌体" in nm or "实心砖" in nm):
            kw["砌体(m³)"].append(q)
        if u == "m2" and ("抹灰" in nm or "涂料" in nm or "油漆" in nm):
            kw["抹灰(m²)"].append(q)
    key_qty = {k: round(sum(v), 1) for k, v in kw.items() if v}
    return {"item_count": len(items), "items": items,
            "single_projects": single_projects,
            "unit_projects": [{"name": k, "items": v} for k, v in by_unit.most_common()],
            "top_items": top, "key_qty": key_qty}
