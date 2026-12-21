# -*- coding: utf-8 -*-
"""技术标 Word 导出。

- 暗标模式：严格按暗标要求生成（A4、上 2.5cm 其余 2cm、宋体四号常规、固定行距 30 磅、
  左对齐、首行缩进 2 字符、无目录、无页眉页脚页码、无封面）。
- 明标模式：生成通用技术标格式（封面 + 目录域 + 黑体标题 + 宋体小四正文 + 1.5 倍行距 +
  页眉页脚页码），允许出现投标人信息，由 kb.is_dark(project) 自动分派。
"""
import io

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import core.tables as tables

FONT = "宋体"
BODY_PT = 14       # 四号
TABLE_PT = 10.5    # 五号（表格内字号不作要求，取五号更紧凑）
LINE_PT = 30       # 固定行距 30 磅

OPEN_FONT = "宋体"
OPEN_HEAD_FONT = "黑体"
OPEN_BODY_PT = 12   # 小四
OPEN_H1_PT = 16     # 三号
OPEN_H2_PT = 14     # 四号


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


def add_spec_table(doc: Document, spec: dict, caption: str, open_mode: bool = False):
    """插入“表标题 + 表格”。spec 来自 core.tables.get_table()。"""
    if open_mode:
        _add_open_caption(doc, caption)
    else:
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
                    spec = tables.get_table(project, key)
                    add_spec_table(doc, spec, f"表{unit['id']} {spec['title']}", open_mode=True)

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
