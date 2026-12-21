# -*- coding: utf-8 -*-
"""暗标合规 Word 导出。

严格按招标文件暗标要求生成：
- A4；页边距上 2.5cm、其余 2cm
- 宋体四号（14pt）常规，无加粗/倾斜/下划线/颜色
- 固定行距 30 磅；段前段后 0；左对齐；首行缩进 2 字符
- 无目录、无页眉页脚页码、无封面
"""
import io

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

import core.tables as tables

FONT = "宋体"
BODY_PT = 14       # 四号
TABLE_PT = 10.5    # 五号（表格内字号不作要求，取五号更紧凑）
LINE_PT = 30       # 固定行距 30 磅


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
    return doc


def _apply_para(p, first_line: bool = True, size: float = BODY_PT, line_pt: float = LINE_PT):
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    if line_pt:
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(line_pt)
    if first_line:
        pf.first_line_indent = Pt(size * 2)   # 首行缩进 2 字符
        ind = p._p.pPr.find(qn("w:ind"))
        if ind is not None:
            ind.set(qn("w:firstLineChars"), "200")


def add_para(doc: Document, text: str, first_line: bool = True, size: float = BODY_PT,
             line_pt: float = LINE_PT, p= None):
    text = (text or "").replace("\u3000", " ").replace("\xa0", " ").strip()
    if not text:
        return None
    para = p if p is not None else doc.add_paragraph()
    _apply_para(para, first_line=first_line, size=size, line_pt=line_pt)
    run = para.add_run(text)
    run.font.name = FONT
    run.font.size = Pt(size)
    _force_font(run, run._element.get_or_add_rPr())
    return para


# --------------------------------------------------------------------------- #
# 表格
# --------------------------------------------------------------------------- #
def _shade(cell, color: str = "000000"):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    tcPr.append(shd)


def _cell_text(cell, text: str):
    p = cell.paragraphs[0]
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing = 1.0
    pf.first_line_indent = Pt(0)
    run = p.add_run(str(text))
    run.font.name = FONT
    run.font.size = Pt(TABLE_PT)
    _force_font(run, run._element.get_or_add_rPr())


def add_spec_table(doc: Document, spec: dict, caption: str):
    """插入“表标题 + 表格”。spec 来自 core.tables.get_table()。"""
    add_para(doc, caption)
    cols = spec["columns"]
    rows = spec["rows"]
    t = doc.add_table(rows=1 + len(rows), cols=len(cols))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    t.autofit = False
    tblPr = t._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)

    widths = spec.get("widths")
    for j, c in enumerate(cols):
        _cell_text(t.cell(0, j), c)
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row):
            _cell_text(t.cell(i, j), "" if v is None else v)

    # 横道图黑条
    fills = spec.get("fills") or []
    for i, fill in enumerate(fills, 1):
        for k, f in enumerate(fill):
            if f:
                _shade(t.cell(i, 5 + k), "000000")

    # 表头跨页重复
    trPr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)

    if widths and len(widths) == len(cols):
        for row in t.rows:
            for j, cell in enumerate(row.cells):
                cell.width = Cm(widths[j])
    return t


# --------------------------------------------------------------------------- #
# 组装整份技术标
# --------------------------------------------------------------------------- #
def build_docx(project: dict, plan: dict, sections: dict, include_tables: bool = True) -> bytes:
    """plan 来自 kb.build_plan；sections 为 {unit_id: {"text": str}}。"""
    doc = _setup_document()
    arabic = project.get("num_style") != "cn"

    for ch in plan["chapters"]:
        ch_no = str(ch.get("no", ""))
        ch_title = f"{ch_no}.{ch['title']}" if arabic else f"{ch_no}、{ch['title']}"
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
                    spec = tables.get_table(project, key)
                    add_spec_table(doc, spec, f"表{unit['id'].replace('-', '-')} {spec['title']}")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()