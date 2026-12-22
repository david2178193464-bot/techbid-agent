# -*- coding: utf-8 -*-
"""技术标审标与自动修正（v1.8）。

按标的类型（暗标 / 明标）调用 core.checker 的规则先体检，再对可自动处理的版式、
标点、空格、孤行控制、西文换行、页眉页脚、目录、身份信息等问题直接修改 Word，
最后再次体检并返回修正前后对照报告。

不能自动生成的内容缺失（“本节内容待补充”）、页数超限等，会保留在“需人工处理”清单中。
"""
import io
import re

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import core.checker as checker
import core.docx_export as dx

_OPEN_HEADINGS = ("Heading 1", "Heading 2", "Heading 3", "Heading 4")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _has_field_xml(p) -> bool:
    xml = p._p.xml
    return "w:fldChar" in xml or "w:instrText" in xml or "w:fldSimple" in xml


def _set_para_text(p, new_text: str) -> bool:
    """替换段落文本（保留首个 run 的格式位，其余 run 移除）；含域的段落不动。"""
    if not new_text or _has_field_xml(p):
        return False
    if p.text == new_text:
        return False
    runs = list(p.runs)
    if not runs:
        p.add_run(new_text)
        return True
    runs[0].text = new_text
    for r in runs[1:]:
        r._r.getparent().remove(r._r)
    return True


def _style_run(run, font: str, size: float, bold: bool = False, color_black: bool = True):
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = False
    run.font.underline = False
    if color_black:
        run.font.color.rgb = RGBColor(0, 0, 0)
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rFonts.set(qn(attr), font)


def _set_indent_chars(p, pt: float):
    pf = p.paragraph_format
    pf.first_line_indent = Pt(pt)
    pPr = p._p.get_or_add_pPr()
    ind = pPr.find(qn("w:ind"))
    if ind is None:
        ind = OxmlElement("w:ind")
        dx._ppr_insert(pPr, ind)
    ind.set(qn("w:firstLineChars"), "200")


def _clear_indent(p):
    pf = p.paragraph_format
    pf.first_line_indent = Pt(0)
    pPr = p._p.get_or_add_pPr()
    ind = pPr.find(qn("w:ind"))
    if ind is not None:
        if ind.get(qn("w:firstLineChars")):
            del ind.attrib[qn("w:firstLineChars")]
        if ind.get(qn("w:firstLine")):
            del ind.attrib[qn("w:firstLine")]


def _clear_para_children(p):
    """清空段落内所有 run / 域 / 表格等，仅保留 pPr。"""
    for child in list(p._p):
        if child.tag != qn("w:pPr"):
            p._p.remove(child)


def _table_paragraphs(doc):
    seen = set()
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                if cell._tc in seen:
                    continue
                seen.add(cell._tc)
                for p in cell.paragraphs:
                    yield p


def _normalize_open_text(text: str) -> str:
    """明标文本规范：中文语境下英文标点转中文全角，保留空格与小数。"""
    s = str(text or "")
    if not s:
        return s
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

    def _dot(m):
        l = s[m.start() - 1] if m.start() > 0 else ""
        r = s[m.end()] if m.end() < len(s) else ""
        return "." if (l.isdigit() and r.isdigit()) else "。"

    s = re.sub(r"\.", _dot, s)
    s = re.sub(r"。{2,}", "。", s)
    return s


def _mask_dark_text(text: str, company_names=None, person_names=None):
    """暗标身份信息自动脱敏：企业名称、自称、人员姓名等改为中性表述。"""
    s = str(text or "")
    if not s:
        return s, False
    orig = s
    for nm in list(company_names or []) + list(person_names or []):
        nm = (nm or "").strip()
        if nm:
            s = s.replace(nm, "××")
    s = re.sub(r"我公司|本公司|我单位", "本单位", s)
    s = re.sub(r"[\u4e00-\u9fa5]{2,10}(?:有限责任公司|股份有限公司|有限公司)", "施工单位", s)
    s = re.sub(r"[\u4e00-\u9fa5]{2,10}(?:建设集团|建工集团|集团公司|工程局)", "施工单位", s)
    s = re.sub(r"(?:中铁|中建|中冶|中交|中国电建|中国能建)(?:[一二三四五六七八九十0-9]{0,4}(?:局|集团|公司|股份))", "施工单位", s)

    def _role(m):
        role = re.match(r"(法定代表人|授权代表|项目经理|项目负责人|技术负责人)", m.group(0))
        return (role.group(1) if role else "负责人") + "："

    s = re.sub(r"(?:法定代表人|授权代表|项目经理|项目负责人|技术负责人)[：:]\s*[\u4e00-\u9fa5]{2,4}", _role, s)
    s = s.replace("投标人名称", "投标人").replace("（盖章）", "").replace("(盖章)", "")
    s = re.sub(r"(施工单位){2,}", "施工单位", s)
    return s, s != orig


# --------------------------------------------------------------------------- #
# 暗标自动修正
# --------------------------------------------------------------------------- #
def _is_toc_para(p) -> bool:
    style = (p.style.name or "").upper() if p.style is not None else ""
    if style.startswith("TOC") or "TOA" in style:
        return True
    instr = "".join(t.text or "" for t in p._p.iter(qn("w:instrText")))
    if re.search(r"\bTOC\b", instr or ""):
        return True
    for el in p._p.iter(qn("w:fldSimple")):
        if re.search(r"\bTOC\b", el.get(qn("w:instr")) or ""):
            return True
    return False


def _remove_toc(doc):
    body = doc.element.body
    for sdt in list(body.findall(qn("w:sdt"))):
        xml = sdt.xml
        if re.search(r"\bTOC\b", xml) or "Table of Contents" in xml:
            body.remove(sdt)
    for p in list(doc.paragraphs):
        if not _is_toc_para(p):
            continue
        prev = p._p.getprevious()
        if prev is not None and prev.tag == qn("w:p"):
            prev_text = "".join(prev.itertext()).replace(" ", "").replace("\u3000", "")
            if prev_text in ("目录", "目次"):
                prev.getparent().remove(prev)
        p._p.getparent().remove(p._p)
    # 暗标不设目录：连残留的“目录”标题段一并移除
    for p in list(doc.paragraphs):
        if p.text.strip().replace(" ", "").replace("\u3000", "") == "目录":
            p._p.getparent().remove(p._p)


def _clear_hf(container):
    try:
        for p in list(container.paragraphs):
            _clear_para_children(p)
        for t in list(container.tables):
            t._tbl.getparent().remove(t._tbl)
    except Exception:
        pass


def _fix_dark_para(p, text: str, is_table: bool = False):
    if text:
        _set_para_text(p, text)
        if not p.text and text:
            p.add_run(text)
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(12.5 if is_table else 30)
    if is_table:
        _clear_indent(p)
    else:
        _set_indent_chars(p, 28)
    pf.widow_control = False
    pPr = p._p.get_or_add_pPr()
    dx._set_ppr_toggle(pPr, "w:widowControl", False)
    dx._set_ppr_toggle(pPr, "w:wordWrap", True)
    for r in p.runs:
        _style_run(r, "宋体", 9.5 if is_table else 14, bold=False)


def _fix_dark(doc, company_names=None, person_names=None):
    for sec in doc.sections:
        sec.page_width = Cm(21)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.5)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.0)
        sec.right_margin = Cm(2.0)
        for attr in ("header", "footer", "first_page_header", "first_page_footer",
                     "even_page_header", "even_page_footer"):
            try:
                _clear_hf(getattr(sec, attr))
            except Exception:
                pass

    _remove_toc(doc)

    # 样式兜底
    try:
        st = doc.styles["Normal"]
        st.font.name = "宋体"
        st.font.size = Pt(14)
        st.paragraph_format.widow_control = False
        st.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        st.paragraph_format.line_spacing = Pt(30)
        st.paragraph_format.space_before = Pt(0)
        st.paragraph_format.space_after = Pt(0)
        rPr = st.element.get_or_add_rPr()
        rf = rPr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rPr.insert(0, rf)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            rf.set(qn(attr), "宋体")
    except Exception:
        pass

    for p in doc.paragraphs:
        if not p.text.strip():
            # 空段落不需要文字清洗，但仍确保孤行/换行开关关闭齐备
            pPr = p._p.get_or_add_pPr()
            dx._set_ppr_toggle(pPr, "w:widowControl", False)
            dx._set_ppr_toggle(pPr, "w:wordWrap", True)
            continue
        clean = dx._dark_text(p.text).strip()
        clean, _ = _mask_dark_text(clean, company_names, person_names)
        _fix_dark_para(p, clean, is_table=False)

    for p in _table_paragraphs(doc):
        if not p.text.strip():
            pPr = p._p.get_or_add_pPr()
            dx._set_ppr_toggle(pPr, "w:widowControl", False)
            dx._set_ppr_toggle(pPr, "w:wordWrap", True)
            continue
        clean = dx._dark_text(p.text).strip()
        clean, _ = _mask_dark_text(clean, company_names, person_names)
        _fix_dark_para(p, clean, is_table=True)

    # 表格行不跨页、表头跨页重复
    for t in doc.tables:
        t.alignment = WD_TABLE_ALIGNMENT.LEFT
        for ri, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            if trPr.find(qn("w:cantSplit")) is None:
                trPr.append(OxmlElement("w:cantSplit"))
            if ri == 0 and trPr.find(qn("w:tblHeader")) is None:
                th = OxmlElement("w:tblHeader")
                th.set(qn("w:val"), "true")
                trPr.append(th)


# --------------------------------------------------------------------------- #
# 明标自动修正
# --------------------------------------------------------------------------- #
def _is_heading(p) -> bool:
    return p.style is not None and (p.style.name or "").lower().startswith("heading")


def _toc_present(doc) -> bool:
    xml = doc.element.body.xml
    return bool(re.search(r"instrText[^>]*>[^<]*TOC", xml)) or "TOC \\" in xml


def _has_cover(doc) -> bool:
    paras = list(doc.paragraphs)
    toc_idx = next((i for i, p in enumerate(paras) if p.text.strip().replace(" ", "") == "目录"), -1)
    cover_paras = paras[:toc_idx] if toc_idx >= 0 else paras[:18]
    cover_text = "\n".join(p.text for p in cover_paras).replace(" ", "").replace("\u3000", "")
    return "施工组织设计" in cover_text and "投标人" in cover_text


def _prepend_cover(doc, project: dict):
    paras = doc.paragraphs
    anchor = paras[0] if paras else None
    if anchor is None:
        # 文档为空时直接追加
        p = doc.add_paragraph()
        r = p.add_run(project.get("name", "") or "技术标")
        _style_run(r, "黑体", 22, bold=False)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        anchor = p
        last = p
    else:
        last = None

    def _new_before(text: str = "", font: str = "宋体", size: float = 14, bold: bool = False,
                    align=WD_ALIGN_PARAGRAPH.CENTER):
        nonlocal last
        p = anchor.insert_paragraph_before()
        p.alignment = align
        _clear_indent(p)
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        if text:
            r = p.add_run(text)
            _style_run(r, font, size, bold=bold)
        last = p
        return p

    if anchor is not None and not (anchor.text or "").strip() and last is None:
        pass
    if not doc.paragraphs or doc.paragraphs[0] is not anchor:
        # 极端空文档
        pass
    if not last:
        for _ in range(3):
            _new_before("")
        _new_before(project.get("name", "") or "技术标", "黑体", 22)
        _new_before("施 工 组 织 设 计", "黑体", 36)
        _new_before("")
        _new_before("投标人：________________________（盖单位章）", "宋体", 12)
        _new_before("法定代表人或其委托代理人：__________（签字或盖章）", "宋体", 12)
        _new_before("编制日期：________年______月______日", "宋体", 12)
    # 封面后分页
    br = _new_before("")
    r = br.add_run()
    r.add_break(WD_BREAK.PAGE)


def _add_toc_if_missing(doc, anchor_hint=None):
    if _toc_present(doc):
        return
    paras = doc.paragraphs
    anchor = next((p for p in paras if _is_heading(p)), anchor_hint or (paras[0] if paras else None))
    if anchor is None:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run("目  录")
        _style_run(r, "黑体", 18, bold=False)
        fp = doc.add_paragraph()
        dx._add_field(fp, 'TOC \\o "1-2" \\h \\z \\u', "宋体", 12,
                      placeholder="（目录域：在 Word 中右键此处选择“更新域”即可自动生成目录）")
        return
    tp = anchor.insert_paragraph_before()
    tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _clear_indent(tp)
    r = tp.add_run("目  录")
    _style_run(r, "黑体", 18, bold=False)
    fp = anchor.insert_paragraph_before()
    _clear_indent(fp)
    fp.paragraph_format.line_spacing = 1.5
    dx._add_field(fp, 'TOC \\o "1-2" \\h \\z \\u', "宋体", 12,
                  placeholder="（目录域：在 Word 中右键此处选择“更新域”即可自动生成目录）")
    brp = anchor.insert_paragraph_before()
    _clear_indent(brp)
    br = brp.add_run()
    br.add_break(WD_BREAK.PAGE)


def _ensure_open_header_footer(doc, project: dict):
    for sec in doc.sections:
        sec.different_first_page_header_footer = True
        try:
            has_header = any(p.text.strip() for p in sec.header.paragraphs)
            if not has_header:
                hp = sec.header.paragraphs[0]
                _clear_para_children(hp)
                hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _clear_indent(hp)
                hp.paragraph_format.line_spacing = 1.0
                r = hp.add_run(f"{project.get('short', '')}  施工组织设计")
                _style_run(r, "宋体", 9, bold=False)
        except Exception:
            pass
        try:
            fxml = sec.footer._element.xml
            if "PAGE" not in fxml:
                fp = sec.footer.paragraphs[0]
                _clear_para_children(fp)
                fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _clear_indent(fp)
                fp.paragraph_format.line_spacing = 1.0
                r = fp.add_run("第 ")
                _style_run(r, "宋体", 9, bold=False)
                dx._add_field(fp, "PAGE", "宋体", 9)
                r = fp.add_run(" 页  共 ")
                _style_run(r, "宋体", 9, bold=False)
                dx._add_field(fp, "NUMPAGES", "宋体", 9)
                r = fp.add_run(" 页")
                _style_run(r, "宋体", 9, bold=False)
        except Exception:
            pass


def _fix_open(doc, project: dict):
    for sec in doc.sections:
        sec.page_width = Cm(21)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.54)
        sec.bottom_margin = Cm(2.54)
        sec.left_margin = Cm(3.0)
        sec.right_margin = Cm(2.5)

    had_cover = _has_cover(doc)
    first_heading = next((p for p in doc.paragraphs if _is_heading(p)), None)
    anchor_hint = first_heading
    if anchor_hint is None and doc.paragraphs:
        if had_cover:
            paras0 = list(doc.paragraphs)
            last_cover_i = max(
                [i for i, p in enumerate(paras0[:18])
                 if any(k in p.text for k in ("编制日期", "投标人", "盖章", "签字"))] or [0])
            for p in paras0[last_cover_i + 1:]:
                if p.text.strip():
                    anchor_hint = p
                    break
        if anchor_hint is None:
            anchor_hint = doc.paragraphs[0]
    if not had_cover:
        _prepend_cover(doc, project)
    _add_toc_if_missing(doc, anchor_hint=anchor_hint)
    _ensure_open_header_footer(doc, project)

    paras = list(doc.paragraphs)
    toc_idx = next((i for i, p in enumerate(paras)
                    if p.text.strip().replace(" ", "") == "目录"), -1)
    body = paras[toc_idx + 1:] if toc_idx >= 0 else paras

    for p in body:
        if not p.text.strip():
            continue
        if _has_field_xml(p):
            continue
        if _is_heading(p):
            clean = _normalize_open_text(p.text).strip()
            _set_para_text(p, clean)
            hname = (p.style.name or "").lower() if p.style is not None else ""
            hsize = 16 if hname.endswith("1") else 14
            for r in p.runs:
                _style_run(r, "黑体", hsize, bold=False)
            pf = p.paragraph_format
            pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
            pf.line_spacing = 1.5
            _clear_indent(p)
            continue
        clean = _normalize_open_text(p.text)
        _set_para_text(p, clean)
        for r in p.runs:
            _style_run(r, "宋体", 12, bold=False)
        pf = p.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.5
        _set_indent_chars(p, 24)

    # 标题样式统一为黑体（若标题采用 Heading 1/2 样式但 run 未指定字体）
    for name, size in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 14), ("Heading 4", 12)):
        try:
            st = doc.styles[name]
            st.font.name = "黑体"
            st.font.size = Pt(size)
            st.font.bold = False
            st.font.color.rgb = RGBColor(0, 0, 0)
            rPr = st.element.get_or_add_rPr()
            rf = rPr.find(qn("w:rFonts"))
            if rf is None:
                rf = OxmlElement("w:rFonts")
                rPr.insert(0, rf)
            for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                rf.set(qn(attr), "黑体")
            st.paragraph_format.first_line_indent = Pt(0)
        except Exception:
            pass

    for p in _table_paragraphs(doc):
        if not p.text.strip():
            continue
        if _has_field_xml(p):
            continue
        clean = _normalize_open_text(p.text)
        _set_para_text(p, clean)
        for r in p.runs:
            _style_run(r, "宋体", 10.5, bold=False)
        pf = p.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        pf.line_spacing = 1.15
        _clear_indent(p)

    for t in doc.tables:
        for ri, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            if trPr.find(qn("w:cantSplit")) is None:
                trPr.append(OxmlElement("w:cantSplit"))
            if ri == 0 and trPr.find(qn("w:tblHeader")) is None:
                th = OxmlElement("w:tblHeader")
                th.set(qn("w:val"), "true")
                trPr.append(th)


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def audit_and_fix(data: bytes, project: dict, is_dark: bool = None,
                  company_names=None, person_names=None, page_limit=None) -> tuple:
    """审标并按规则自动修正，返回 (修正后的 docx bytes, 审标报告 dict)。

    project: 当前标的的 project 字典（用于明标封面/页眉项目简称）。
    company_names / person_names: 暗标额外核对并脱敏的投标人、人员姓名。
    """
    if is_dark is None:
        is_dark = bool(project.get("is_dark", True))
    before = checker.check_docx(
        data, company_names=company_names, person_names=person_names,
        page_limit=page_limit, is_dark=is_dark,
    )
    doc = Document(io.BytesIO(data))
    if is_dark:
        _fix_dark(doc, company_names=company_names, person_names=person_names)
    else:
        _fix_open(doc, project)
    buf = io.BytesIO()
    doc.save(buf)
    fixed_bytes = buf.getvalue()
    after = checker.check_docx(
        fixed_bytes, company_names=company_names, person_names=person_names,
        page_limit=page_limit, is_dark=is_dark,
    )

    before_map = {r["item"]: r for r in before}
    after_map = {r["item"]: r for r in after}
    fixed = []
    remaining = []
    for item, b in before_map.items():
        a = after_map.get(item) or {}
        if b.get("status") != "pass" and a.get("status") == "pass":
            fixed.append({
                "item": item,
                "before_status": b.get("status"),
                "detail": b.get("detail", ""),
                "after_detail": a.get("detail", ""),
            })
    for r in after:
        if r.get("status") != "pass":
            remaining.append(r)
    report = {
        "is_dark": bool(is_dark),
        "before": before,
        "after": after,
        "before_summary": checker.summarize(before),
        "after_summary": checker.summarize(after),
        "fixed": fixed,
        "fixed_count": len(fixed),
        "remaining": remaining,
    }
    return fixed_bytes, report