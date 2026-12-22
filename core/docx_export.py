# -*- coding: utf-8 -*-
"""技术标 Word 导出。

- 暗标模式：严格按暗标要求生成（A4、上 2.5cm 其余 2cm、宋体四号常规、固定行距 30 磅、
  左对齐、首行缩进 2 字符、无目录、无页眉页脚页码、无封面）。
- 明标模式：生成通用技术标格式（封面 + 目录域 + 黑体标题 + 宋体小四正文 + 1.5 倍行距 +
  页眉页脚页码），允许出现投标人信息，由 kb.is_dark(project) 自动分派。
"""
import io
import re

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import core.tables as tables

FONT = "宋体"
BODY_PT = 14       # 四号
TABLE_PT = 9.5     # 小五（表格内字体字号不作要求，取 9.5 磅更紧凑，整表可同页）
LINE_PT = 30       # 固定行距 30 磅

OPEN_FONT = "宋体"
OPEN_HEAD_FONT = "黑体"
OPEN_BODY_PT = 12   # 小四
OPEN_H1_PT = 16     # 三号
OPEN_H2_PT = 14     # 四号

# 招标文件“投标文件格式”附表名称（河北金融学院等暗标要求附表一至附表四）
APPENDIX_CAPTIONS = {
    "mech": "附表一：拟投入本工程的主要施工设备表",
    "instruments": "附表二：拟配备本工程的试验和检测仪器设备表",
    "labor": "附表三：劳动力计划表",
    "schedule": "附表四：计划开、竣工日期和施工进度网络图",
}

# OOXML 段落属性子元素顺序（插入 widowControl / wordWrap / pBdr 时保持 schema 顺序）
_PPR_ORDER = [
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl",
    "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens",
    "kinsoku", "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE",
    "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind",
    "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc", "textDirection",
    "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
    "sectPr", "pPrChange",
]


def _ppr_insert(pPr, el):
    """按 schema 顺序把 el 插入 pPr。"""
    local = el.tag.split("}")[-1]
    idx = _PPR_ORDER.index(local) if local in _PPR_ORDER else len(_PPR_ORDER)
    for child in list(pPr):
        ctag = child.tag.split("}")[-1]
        cidx = _PPR_ORDER.index(ctag) if ctag in _PPR_ORDER else len(_PPR_ORDER)
        if cidx > idx:
            child.addprevious(el)
            return
    pPr.append(el)


def _set_ppr_toggle(pPr, tag: str, on: bool):
    """显式写入开关属性（w:widowControl / w:wordWrap），保证 Word 中状态可核验。"""
    el = pPr.find(qn(tag))
    if el is None:
        el = OxmlElement(tag)
        _ppr_insert(pPr, el)
    el.set(qn("w:val"), "1" if on else "0")


def _dark_text(text) -> str:
    """暗标输出清洗：不得有空格；标点全部中文全角；仅保留数字小数点与技术符号。"""
    s = str(text or "")
    s = re.sub(r"[\s\u3000\u00a0]+", "", s)
    s = s.translate(str.maketrans({
        ",": "，", ";": "；", ":": "：", "!": "！", "?": "？",
        "(": "（", ")": "）", "[": "【", "]": "】", "{": "｛", "}": "｝",
    }))
    s = s.replace("...", "……")

    def _pair(t, ch, left, right):
        out, opening = [], True
        for c in t:
            if c == ch:
                out.append(left if opening else right)
                opening = not opening
            else:
                out.append(c)
        return "".join(out)

    s = _pair(s, '"', "“", "”")
    s = _pair(s, "'", "‘", "’")
    s = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", s)

    def _dot(m):
        l = s[m.start() - 1] if m.start() > 0 else ""
        r = s[m.end()] if m.end() < len(s) else ""
        return "." if (l.isdigit() and r.isdigit()) else "。"

    s = re.sub(r"\.", _dot, s)
    s = re.sub(r"。{2,}", "。", s)
    return s


# --------------------------------------------------------------------------- #
# 基础格式
# --------------------------------------------------------------------------- #
def _force_font(run_or_style_element, rpr, size=None):
    """给 rPr 设置宋体（含 eastAsia）。"""
    rFonts = rpr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rpr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rFonts.set(qn(attr), FONT)


def _setup_document() -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.5)
    sec.bottom_margin = Cm(2)
    sec.left_margin = Cm(2)
    sec.right_margin = Cm(2)
    sec.header_distance = Cm(1.5)
    sec.footer_distance = Cm(1.5)

    st = doc.styles["Normal"]
    st.font.name = FONT
    st.font.size = Pt(BODY_PT)
    rPr = st.element.get_or_add_rPr()
    _force_font(st.element, rPr)
    pf = st.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(LINE_PT)
    pf.widow_control = False
    st_pPr = st.element.get_or_add_pPr()
    _set_ppr_toggle(st_pPr, "w:widowControl", False)
    _set_ppr_toggle(st_pPr, "w:wordWrap", True)   # 允许西文在单词中间换行
    return doc


def _apply_para(p, first_line: bool = True, size: float = BODY_PT, line_pt: float = LINE_PT,
                keep_with_next: bool = False):
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.widow_control = False                     # 关闭孤行控制
    if keep_with_next:
        pf.keep_with_next = True                 # 表题/单位行与后续表格同页
    if line_pt:
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(line_pt)
    if first_line:
        pf.first_line_indent = Pt(size * 2)   # 首行缩进 2 字符
        ind = p._p.pPr.find(qn("w:ind"))
        if ind is not None:
            ind.set(qn("w:firstLineChars"), "200")
    pPr = p._p.get_or_add_pPr()
    _set_ppr_toggle(pPr, "w:widowControl", False)
    _set_ppr_toggle(pPr, "w:wordWrap", True)


def add_para(doc: Document, text: str, first_line: bool = True, size: float = BODY_PT,
             line_pt: float = LINE_PT, p=None, keep_with_next: bool = False):
    text = _dark_text(text).strip()
    if not text:
        return None
    para = p if p is not None else doc.add_paragraph()
    _apply_para(para, first_line=first_line, size=size, line_pt=line_pt,
                keep_with_next=keep_with_next)
    run = para.add_run(text)
    run.font.name = FONT
    run.font.size = Pt(size)
    _force_font(run, run._element.get_or_add_rPr())
    return para


# --------------------------------------------------------------------------- #
# 表格
# --------------------------------------------------------------------------- #
def _cell_text(cell, text, dark: bool = False):
    val = _dark_text(text) if dark else str(text or "")
    p = cell.paragraphs[0]
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(12.5)
    pf.first_line_indent = Pt(0)
    pf.widow_control = False
    pPr = p._p.get_or_add_pPr()
    _set_ppr_toggle(pPr, "w:widowControl", False)
    _set_ppr_toggle(pPr, "w:wordWrap", True)
    if val:
        run = p.add_run(val)
        run.font.name = FONT
        run.font.size = Pt(TABLE_PT)
        _force_font(run, run._element.get_or_add_rPr())
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def _thin_bar(cell):
    """横道图黑条：在单元格垂直居中绘制一条细黑直线（不填充整个单元格）。"""
    p = cell.paragraphs[0]
    for r in list(p.runs):
        r._r.getparent().remove(r._r)
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(1)
    pf.first_line_indent = Pt(0)
    pf.widow_control = False
    pPr = p._p.get_or_add_pPr()
    _set_ppr_toggle(pPr, "w:widowControl", False)
    _set_ppr_toggle(pPr, "w:wordWrap", True)
    pBdr = pPr.find(qn("w:pBdr"))
    if pBdr is None:
        pBdr = OxmlElement("w:pBdr")
        _ppr_insert(pPr, pBdr)
    bottom = pBdr.find(qn("w:bottom"))
    if bottom is None:
        bottom = OxmlElement("w:bottom")
        pBdr.append(bottom)
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "8")       # 1 磅细线
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "000000")
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def _set_table_margins(table, left_cm: float = 0.08, right_cm: float = 0.08):
    tblPr = table._tbl.tblPr
    old = tblPr.find(qn("w:tblCellMar"))
    if old is not None:
        tblPr.remove(old)
    mar = OxmlElement("w:tblCellMar")
    for side, cm in (("top", 0.0), ("left", left_cm), ("bottom", 0.0), ("right", right_cm)):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(max(0, int(round(cm * 567)))))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tblPr.append(mar)


def _apply_table_width(table, widths, total_cm: float):
    """固定表格宽度并铺满版心（暗标版心 17cm：21-2-2；明标 15.5cm），列宽写入 tblGrid。"""
    n_cols = len(table.columns)
    if widths and len(widths) == n_cols:
        scale = total_cm / max(0.01, sum(float(w) for w in widths))
        ws = [float(w) * scale for w in widths]
    else:
        ws = [total_cm / max(1, n_cols)] * n_cols
    tblPr = table._tbl.tblPr
    tblW = tblPr.find(qn("w:tblW"))
    if tblW is None:
        tblW = OxmlElement("w:tblW")
        tblPr.append(tblW)
    tblW.set(qn("w:w"), str(int(round(total_cm * 567))))
    tblW.set(qn("w:type"), "dxa")
    grid = table._tbl.tblGrid
    for j, gc in enumerate(grid.gridCol_lst):
        if j < len(ws):
            gc.set(qn("w:w"), str(int(round(ws[j] * 567))))
    for j, w in enumerate(ws):
        table.columns[j].width = Cm(w)
    for row in table.rows:
        for j, cell in enumerate(row.cells):
            if j < len(ws):
                cell.width = Cm(ws[j])


def add_spec_table(doc: Document, spec: dict, caption: str, open_mode: bool = False):
    """插入“表标题 + 表格”。spec 来自 core.tables.get_table()。"""
    dark = not open_mode
    if open_mode:
        _add_open_caption(doc, caption)
    else:
        add_para(doc, caption, keep_with_next=True)
        if spec.get("key") == "labor":
            add_para(doc, "单位：人", keep_with_next=True)
    cols = spec["columns"]
    rows = spec["rows"]
    is_labor = spec.get("key") == "labor" and len(cols) >= 3
    head_rows = 2 if is_labor else 1
    t = doc.add_table(rows=head_rows + len(rows), cols=len(cols))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    t.autofit = False
    tblPr = t._tbl.tblPr
    layout = tblPr.find(qn("w:tblLayout"))
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        tblPr.append(layout)
    layout.set(qn("w:type"), "fixed")

    widths = spec.get("widths")
    total_cm = 15.5 if open_mode else 17.0
    _apply_table_width(t, widths, total_cm)
    _set_table_margins(t, left_cm=(0.02 if spec.get("key") == "schedule" else 0.08),
                       right_cm=(0.02 if spec.get("key") == "schedule" else 0.08))

    if is_labor:
        _cell_text(t.cell(0, 0), cols[0], dark=dark)
        _cell_text(t.cell(0, 1), "按工程施工阶段投入劳动力情况", dark=dark)
        _cell_text(t.cell(0, len(cols) - 1), cols[-1], dark=dark)
        t.cell(0, 0).merge(t.cell(1, 0))
        t.cell(0, 1).merge(t.cell(0, len(cols) - 2))
        t.cell(0, len(cols) - 1).merge(t.cell(1, len(cols) - 1))
        for j in range(1, len(cols) - 1):
            _cell_text(t.cell(1, j), cols[j], dark=dark)
        data_offset = 2
    else:
        for j, c in enumerate(cols):
            _cell_text(t.cell(0, j), c, dark=dark)
        data_offset = 1

    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            _cell_text(t.cell(data_offset + i, j), "" if v is None else v, dark=dark)

    # 横道图黑条（细直线）
    if spec.get("key") == "schedule":
        fills = spec.get("fills") or []
        for i, fill in enumerate(fills):
            for k, f in enumerate(fill):
                if f:
                    _thin_bar(t.cell(data_offset + i, 5 + k))

    # 表头跨页重复、各行禁止跨页断行；整表尽量保持同页（超长表由 Word 自动分页并重复表头）
    for ri, row in enumerate(t.rows):
        trPr = row._tr.get_or_add_trPr()
        if trPr.find(qn("w:cantSplit")) is None:
            trPr.append(OxmlElement("w:cantSplit"))
        if ri < head_rows and trPr.find(qn("w:tblHeader")) is None:
            th = OxmlElement("w:tblHeader")
            th.set(qn("w:val"), "true")
            trPr.append(th)
        if ri < len(t.rows) - 1:
            for cell in row.cells:
                for p in cell.paragraphs:
                    p.paragraph_format.keep_with_next = True
    return t


# --------------------------------------------------------------------------- #
# 明标（通用技术标）格式：封面 + 目录 + 黑体标题 + 宋体小四正文 + 页眉页脚页码
# --------------------------------------------------------------------------- #
def _rpr_fonts(rPr, font: str):
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rFonts.set(qn(attr), font)


def _set_run(run, font: str, size: float, bold: bool = False, color=None):
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = False
    if color is not None:
        run.font.color.rgb = color
    _rpr_fonts(run._element.get_or_add_rPr(), font)


def _style_open(style, font: str, size: float, bold: bool = False, align=WD_ALIGN_PARAGRAPH.LEFT,
                before: float = 0, after: float = 0, line=1.5, first_line_pt: float = 0,
                keep_next: bool = False):
    style.font.name = font
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.italic = False
    style.font.color.rgb = RGBColor(0, 0, 0)
    _rpr_fonts(style.element.get_or_add_rPr(), font)
    pf = style.paragraph_format
    pf.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    pf.first_line_indent = Pt(first_line_pt)
    pf.keep_with_next = keep_next


def _add_field(paragraph, field_code: str, font: str = OPEN_FONT, size: float = 9,
               placeholder: str = "1"):
    """在段落中插入 Word 域（PAGE / NUMPAGES / TOC 等）。"""
    run = paragraph.add_run()
    _set_run(run, font, size)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_code} "
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, sep, text, end):
        run._r.append(el)


def _setup_open_document(project: dict) -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.54)
    sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(3.0)
    sec.right_margin = Cm(2.5)
    sec.header_distance = Cm(1.5)
    sec.footer_distance = Cm(1.5)
    sec.different_first_page_header_footer = True   # 封面不显示页眉页脚

    _style_open(doc.styles["Normal"], OPEN_FONT, OPEN_BODY_PT, line=1.5,
                first_line_pt=OPEN_BODY_PT * 2)
    _style_open(doc.styles["Heading 1"], OPEN_HEAD_FONT, OPEN_H1_PT, before=12, after=6,
                line=1.5, first_line_pt=0, keep_next=True)
    _style_open(doc.styles["Heading 2"], OPEN_HEAD_FONT, OPEN_H2_PT, before=6, after=3,
                line=1.5, first_line_pt=0, keep_next=True)

    # 页眉
    hp = sec.header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    hp.paragraph_format.first_line_indent = Pt(0)
    hp.paragraph_format.line_spacing = 1.0
    hr = hp.add_run(f"{project.get('short', '')}  施工组织设计")
    _set_run(hr, OPEN_FONT, 9)

    # 页脚：第 X 页 共 Y 页
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fp.paragraph_format.first_line_indent = Pt(0)
    fp.paragraph_format.line_spacing = 1.0
    r = fp.add_run("第 ")
    _set_run(r, OPEN_FONT, 9)
    _add_field(fp, "PAGE", OPEN_FONT, 9)
    r = fp.add_run(" 页  共 ")
    _set_run(r, OPEN_FONT, 9)
    _add_field(fp, "NUMPAGES", OPEN_FONT, 9)
    r = fp.add_run(" 页")
    _set_run(r, OPEN_FONT, 9)
    return doc


def _blank_para(doc: Document, n: int = 1, line: float = 1.5):
    for _ in range(n):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.first_line_indent = Pt(0)
        pf.line_spacing = line
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)


def _add_cover(doc: Document, project: dict):
    _blank_para(doc, 4, line=1.5)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_after = Pt(18)
    r = p.add_run(project.get("name", ""))
    _set_run(r, OPEN_HEAD_FONT, 22)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_before = Pt(18)
    p.paragraph_format.space_after = Pt(18)
    r = p.add_run("施 工 组 织 设 计")
    _set_run(r, OPEN_HEAD_FONT, 36)

    _blank_para(doc, 5, line=1.5)
    lines = [
        "投标人：________________________（盖单位章）",
        "法定代表人或其委托代理人：__________（签字或盖章）",
        "编制日期：________年______月______日",
    ]
    for text in lines:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.line_spacing = 2.0
        r = p.add_run(text)
        _set_run(r, OPEN_FONT, OPEN_BODY_PT)
    doc.add_page_break()


def _add_toc(doc: Document):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_after = Pt(12)
    r = p.add_run("目  录")
    _set_run(r, OPEN_HEAD_FONT, 18)

    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing = 1.5
    _add_field(p, 'TOC \\o "1-2" \\h \\z \\u', OPEN_FONT, 12,
               placeholder="（目录域：在 Word 中右键此处选择“更新域”即可自动生成目录）")
    doc.add_page_break()


def add_open_para(doc: Document, text: str):
    text = (text or "").replace("\u3000", " ").replace("\xa0", " ").strip()
    if not text:
        return None
    para = doc.add_paragraph()
    pf = para.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing = 1.5
    pf.first_line_indent = Pt(OPEN_BODY_PT * 2)
    ind = para._p.pPr.find(qn("w:ind"))
    if ind is not None:
        ind.set(qn("w:firstLineChars"), "200")
    run = para.add_run(text)
    _set_run(run, OPEN_FONT, OPEN_BODY_PT)
    return para


def _add_open_caption(doc: Document, text: str):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf = p.paragraph_format
    pf.first_line_indent = Pt(0)
    pf.line_spacing = 1.25
    pf.space_before = Pt(6)
    pf.space_after = Pt(3)
    pf.keep_with_next = True
    r = p.add_run(text)
    _set_run(r, OPEN_FONT, TABLE_PT, bold=True)
    return p


def build_open_docx(project: dict, plan: dict, sections: dict, include_tables: bool = True) -> bytes:
    """明标通用格式：封面 + 目录 + 黑体标题 + 宋体小四正文 + 页眉页脚页码 + 表格。"""
    doc = _setup_open_document(project)
    _add_cover(doc, project)
    _add_toc(doc)
    used_tables = set()

    for ch in plan["chapters"]:
        h1 = doc.add_paragraph(style="Heading 1")
        r = h1.add_run(f"{ch.get('no', '')} {ch['title']}")
        _set_run(r, OPEN_HEAD_FONT, OPEN_H1_PT, bold=False, color=RGBColor(0, 0, 0))
        for unit in ch["units"]:
            h2 = doc.add_paragraph(style="Heading 2")
            r = h2.add_run(f"{unit.get('num', '')} {unit['title']}")
            _set_run(r, OPEN_HEAD_FONT, OPEN_H2_PT, bold=False, color=RGBColor(0, 0, 0))
            item = sections.get(unit["id"]) or {}
            text = item.get("text", "") if isinstance(item, dict) else str(item)
            paras = [p.strip() for p in str(text).split("\n") if p.strip()]
            if not paras:
                paras = ["本节内容待补充。"]
            for p in paras:
                add_open_para(doc, p)
            if include_tables:
                for key in tables.tables_for_unit(unit["title"]):
                    if key in used_tables:
                        continue
                    used_tables.add(key)
                    spec = tables.get_table(project, key)
                    cap = APPENDIX_CAPTIONS.get(key, f"表{unit['id']} {spec['title']}")
                    add_spec_table(doc, spec, cap, open_mode=True)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 组装整份技术标
# --------------------------------------------------------------------------- #
def build_docx(project: dict, plan: dict, sections: dict, include_tables: bool = True) -> bytes:
    """plan 来自 kb.build_plan；sections 为 {unit_id: {"text": str}}。自动区分明标/暗标。"""
    if not project.get("is_dark", True):
        return build_open_docx(project, plan, sections, include_tables=include_tables)
    doc = _setup_document()
    arabic = project.get("num_style") != "cn"
    used_tables = set()

    for ch in plan["chapters"]:
        ch_no = str(ch.get("no", ""))
        ch_title = f"{ch_no}、{ch['title']}"   # 标题编号使用中文顿号，避免英文句点
        add_para(doc, ch_title)
        for unit in ch["units"]:
            add_para(doc, f"{unit.get('num', '')}{unit['title']}")
            item = sections.get(unit["id"]) or {}
            text = item.get("text", "") if isinstance(item, dict) else str(item)
            paras = [p.strip() for p in str(text).split("\n") if p.strip()]
            if not paras:
                paras = ["本节内容待补充。"]
            for p in paras:
                add_para(doc, p)
            if include_tables:
                for key in tables.tables_for_unit(unit["title"]):
                    if key in used_tables:
                        continue
                    used_tables.add(key)
                    spec = tables.get_table(project, key)
                    cap = APPENDIX_CAPTIONS.get(key, spec["title"])
                    add_spec_table(doc, spec, cap)
    # 兜底：检查所有正文/表格段落均已关闭孤行控制并启用西文断行
    for p in list(doc.paragraphs) + [pp for tb in doc.tables for row in tb.rows for c in row.cells for pp in c.paragraphs]:
        pPr = p._p.get_or_add_pPr()
        _set_ppr_toggle(pPr, "w:widowControl", False)
        _set_ppr_toggle(pPr, "w:wordWrap", True)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()