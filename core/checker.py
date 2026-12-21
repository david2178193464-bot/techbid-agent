# -*- coding: utf-8 -*-
"""技术标暗标合规体检：逐项检查版式、字体、行距、敏感信息，并估算页数。"""
import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn

SENSITIVE_PATTERNS = [
    (r"[\u4e00-\u9fa5]{2,10}(?:有限公司|有限责任公司|股份有限公司)", "企业名称"),
    (r"[\u4e00-\u9fa5]{2,10}(?:建设集团|集团公司|建工集团|工程局)", "企业简称"),
    (r"(?:中铁|中建|中冶|中交|中国电建|中国能建)[\u4e00-\u9fa5]{0,8}", "企业简称"),
    (r"我公司|本公司|我单位", "自称性表述"),
    (r"(?:法定代表人|授权代表|项目经理|项目负责人|技术负责人)[：:]\s*[\u4e00-\u9fa5]{2,4}", "人员姓名"),
    (r"（盖章）|投标人名称[：:]?", "投标人标识"),
]

BODY_CHARS_PER_PAGE = 780


# --------------------------------------------------------------------------- #
# 文档访问与属性解析
# --------------------------------------------------------------------------- #
def _load(data):
    if isinstance(data, (bytes, bytearray)):
        return Document(io.BytesIO(data))
    return Document(data)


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


def _style_chain(style):
    while style is not None:
        yield style
        style = style.base_style


def _east_asia(run, para):
    rPr = run._element.rPr
    if rPr is not None:
        rf = rPr.find(qn("w:rFonts"))
        if rf is not None and rf.get(qn("w:eastAsia")):
            return rf.get(qn("w:eastAsia"))
    for st in _style_chain(para.style):
        rPr = st.element.find(qn("w:rPr"))
        if rPr is not None:
            rf = rPr.find(qn("w:rFonts"))
            if rf is not None and rf.get(qn("w:eastAsia")):
                return rf.get(qn("w:eastAsia"))
    return None


def _run_size(run, para):
    if run.font.size is not None:
        return run.font.size.pt
    for st in _style_chain(para.style):
        if st.font.size is not None:
            return st.font.size.pt
    return None


def _run_flag(run, para, attr):
    val = getattr(run.font, attr)
    if val is not None:
        return val
    for st in _style_chain(para.style):
        v = getattr(st.font, attr)
        if v is not None:
            return v
    return None


def _run_color(run, para):
    """返回 (rgb 或 None, theme_color 或 None)，向上追溯样式。"""
    c = run.font.color
    if c is not None and c.type is not None:
        return c.rgb, c.theme_color
    for st in _style_chain(para.style):
        sc = st.font.color
        if sc is not None and sc.type is not None:
            return sc.rgb, sc.theme_color
    return None, None


def _para_attr(para, attr):
    v = getattr(para.paragraph_format, attr)
    if v is not None:
        return v
    for st in _style_chain(para.style):
        v = getattr(st.paragraph_format, attr)
        if v is not None:
            return v
    return None


def _line_spacing(para):
    """返回 (rule, value)。"""
    pf = para.paragraph_format
    rule, val = pf.line_spacing_rule, pf.line_spacing
    if rule is None and val is None:
        for st in _style_chain(para.style):
            rule, val = st.paragraph_format.line_spacing_rule, st.paragraph_format.line_spacing
            if rule is not None or val is not None:
                break
    return rule, val


def _is_black(rgb) -> bool:
    return rgb is None or str(rgb).upper() in ("000000",)


# --------------------------------------------------------------------------- #
# 主检查函数
# --------------------------------------------------------------------------- #
def check_docx(data, company_names=None, person_names=None, page_limit=None) -> list:
    """返回检查结果列表: [{"item","status","detail","samples"}]，status ∈ pass/warn/fail。"""
    doc = _load(data)
    results = []

    def add(item, status, detail, samples=None):
        results.append({"item": item, "status": status, "detail": detail, "samples": samples or []})

    body_paras = [p for p in doc.paragraphs if p.text.strip()]
    table_paras = [p for p in _table_paragraphs(doc) if p.text.strip()]
    all_text = "\n".join(p.text for p in body_paras + table_paras)

    # ---- 1. 页面与页边距 ----
    secs = list(doc.sections)
    size_bad = [s for s in secs if abs(s.page_width.cm - 21) > 0.15 or abs(s.page_height.cm - 29.7) > 0.2]
    margin_bad = [s for s in secs if abs(s.top_margin.cm - 2.5) > 0.06 or abs(s.bottom_margin.cm - 2.0) > 0.06
                  or abs(s.left_margin.cm - 2.0) > 0.06 or abs(s.right_margin.cm - 2.0) > 0.06]
    s0 = secs[0]
    if not size_bad and not margin_bad:
        add("页面与页边距", "pass",
            f"A4（{s0.page_width.cm:.1f}×{s0.page_height.cm:.1f}cm）；页边距 上{s0.top_margin.cm:.2f} / 下{s0.bottom_margin.cm:.2f} / 左{s0.left_margin.cm:.2f} / 右{s0.right_margin.cm:.2f} cm")
    else:
        detail = []
        if size_bad:
            detail.append(f"纸张尺寸不符（{s0.page_width.cm:.1f}×{s0.page_height.cm:.1f}cm，应为21×29.7cm）")
        if margin_bad:
            detail.append(f"页边距不符（上{s0.top_margin.cm:.2f} 其余{s0.bottom_margin.cm:.2f}/{s0.left_margin.cm:.2f}/{s0.right_margin.cm:.2f}，应为2.5/2/2/2cm）")
        add("页面与页边距", "fail", "；".join(detail))

    # ---- 2. 正文字体与字号 ----
    font_bad, font_samples = 0, []
    for p in body_paras:
        for r in p.runs:
            if not r.text.strip():
                continue
            ea = _east_asia(r, p)
            sz = _run_size(r, p)
            if ea not in ("宋体", "SimSun", "NSimSun") or sz is None or abs(sz - 14) > 0.05:
                font_bad += 1
                if len(font_samples) < 5:
                    font_samples.append(f"“{p.text.strip()[:24]}” 字体={ea or '未指定'} 字号={sz or '未指定'}")
    if font_bad == 0:
        add("宋体四号（字体/字号）", "pass", "正文段落均为宋体四号（14pt）")
    else:
        add("宋体四号（字体/字号）", "fail", f"{font_bad} 处段落字体或字号不符合要求", font_samples)

    # ---- 3. 加粗/倾斜/下划线/颜色 ----
    eff_bad, eff_samples = 0, []
    for p in body_paras + table_paras:
        for r in p.runs:
            if not r.text.strip():
                continue
            b = _run_flag(r, p, "bold")
            i = _run_flag(r, p, "italic")
            u = _run_flag(r, p, "underline")
            rgb, theme = _run_color(r, p)
            why = []
            if b:
                why.append("加粗")
            if i:
                why.append("倾斜")
            if u:
                why.append("下划线")
            if theme is not None or not _is_black(rgb):
                why.append(f"颜色={rgb or theme}")
            if why:
                eff_bad += 1
                if len(eff_samples) < 5:
                    eff_samples.append(f"“{p.text.strip()[:24]}” {'/'.join(why)}")
    if eff_bad == 0:
        add("字符效果（加粗/倾斜/下划线/颜色）", "pass", "未发现加粗、倾斜、下划线及非黑色文字")
    else:
        add("字符效果（加粗/倾斜/下划线/颜色）", "fail", f"{eff_bad} 处文字存在加粗/倾斜/下划线/颜色", eff_samples)

    # ---- 4. 行距 ----
    ls_bad, ls_samples = 0, []
    for p in body_paras:
        rule, val = _line_spacing(p)
        ok = (rule == WD_LINE_SPACING.EXACTLY) and hasattr(val, "pt") and abs(val.pt - 30) < 0.2
        if not ok:
            ls_bad += 1
            if len(ls_samples) < 5:
                v = f"{val.pt:.1f}磅" if hasattr(val, "pt") else str(val)
                ls_samples.append(f"“{p.text.strip()[:24]}” 行距={v} 规则={rule}")
    if ls_bad == 0:
        add("固定行距30磅", "pass", "正文段落均为固定值 30 磅")
    else:
        add("固定行距30磅", "fail", f"{ls_bad} 个段落行距不是固定值30磅", ls_samples)

    # ---- 5. 左对齐 ----
    align_bad, align_samples = 0, []
    for p in body_paras:
        a = _para_attr(p, "alignment")
        if a in (WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.RIGHT, WD_ALIGN_PARAGRAPH.JUSTIFY):
            align_bad += 1
            if len(align_samples) < 5:
                align_samples.append(f"“{p.text.strip()[:24]}” 对齐={a}")
    if align_bad == 0:
        add("左对齐", "pass", "正文段落均为左对齐")
    else:
        add("左对齐", "fail", f"{align_bad} 个段落不是左对齐", align_samples)

    # ---- 6. 首行缩进2字符 ----
    ind_bad, ind_samples = 0, []
    for p in body_paras:
        ind_el = p._p.pPr.find(qn("w:ind")) if p._p.pPr is not None else None
        chars = ind_el.get(qn("w:firstLineChars")) if ind_el is not None else None
        fl = _para_attr(p, "first_line_indent")
        ok = (chars == "200") or (hasattr(fl, "pt") and abs(fl.pt - 28) < 1.5)
        if not ok:
            ind_bad += 1
            if len(ind_samples) < 5:
                ind_samples.append(f"“{p.text.strip()[:24]}” 首行缩进={fl.pt if hasattr(fl, 'pt') else fl} chars={chars}")
    if ind_bad == 0:
        add("首行缩进2字符", "pass", "正文段落均首行缩进 2 字符")
    else:
        add("首行缩进2字符", "fail", f"{ind_bad} 个段落未设置首行缩进2字符", ind_samples)

    # ---- 7. 段前段后间距 ----
    sp_bad, sp_samples = 0, []
    for p in body_paras:
        before = _para_attr(p, "space_before")
        after = _para_attr(p, "space_after")
        if (hasattr(before, "pt") and before.pt > 0.5) or (hasattr(after, "pt") and after.pt > 0.5):
            sp_bad += 1
            if len(sp_samples) < 5:
                sp_samples.append(f"“{p.text.strip()[:24]}” 段前={before.pt if hasattr(before, 'pt') else 0} 段后={after.pt if hasattr(after, 'pt') else 0}")
    if sp_bad == 0:
        add("段前段后不设空行", "pass", "段落前、后间距均为 0")
    else:
        add("段前段后不设空行", "fail", f"{sp_bad} 个段落设置了段前/段后间距", sp_samples)

    # ---- 8. 段首空格 ----
    spc = [p.text.strip()[:24] for p in body_paras if p.text[:1] in (" ", "\u3000", "\xa0", "\t")]
    if not spc:
        add("段首不得有空格", "pass", "未发现以空格开头的段落")
    else:
        add("段首不得有空格", "fail", f"{len(spc)} 个段落以空格开头", spc[:5])

    # ---- 9. 页眉页脚和页码 ----
    hf_bad = []
    for i, s in enumerate(secs, 1):
        h_xml, f_xml = s.header._element.xml, s.footer._element.xml
        h_text = "/".join(p.text.strip() for p in s.header.paragraphs if p.text.strip())
        f_text = "/".join(p.text.strip() for p in s.footer.paragraphs if p.text.strip())
        if h_text or f_text or "PAGE" in h_xml or "PAGE" in f_xml or "<w:tbl" in h_xml or "<w:tbl" in f_xml:
            hf_bad.append(f"第{i}节页眉/页脚存在内容")
    if not hf_bad:
        add("无页眉页脚页码", "pass", "各节页眉、页脚为空，不含页码域")
    else:
        add("无页眉页脚页码", "fail", "；".join(hf_bad))

    # ---- 10. 不设目录 ----
    xml = doc.element.body.xml
    toc_field = bool(re.search(r"instrText[^>]*>[^<]*TOC", xml)) or "TOC \\" in xml or "w:sdtPr" in xml and "Table of Contents" in xml
    toc_style = [p.text.strip()[:24] for p in body_paras if (p.style.name or "").upper().startswith("TOC")]
    if toc_field or toc_style:
        add("不得设置目录", "fail", "文档中检测到目录域或目录样式段落", toc_style[:5])
    else:
        add("不得设置目录", "pass", "未检测到目录域或目录样式")

    # ---- 11. 中文标点 ----
    cjk = r"\u4e00-\u9fa5"
    bad_punct = re.findall(rf"(?:[{cjk}][,;:!?]|[,;:!?][{cjk}]|\([^()]*[{cjk}][^()]*\))", all_text)
    if not bad_punct:
        add("中文标点", "pass", "未发现中文语境下的英文标点")
    else:
        uniq = []
        for s in bad_punct:
            if s not in uniq:
                uniq.append(s)
        add("中文标点", "warn", f"发现 {len(bad_punct)} 处疑似英文标点（请人工确认）", uniq[:8])

    # ---- 12. 敏感信息 / 身份信息 ----
    found = []
    for nm in (company_names or []) + (person_names or []):
        nm = (nm or "").strip()
        if nm and nm in all_text:
            found.append(f"指定名称：{nm}")
    for pat, kind in SENSITIVE_PATTERNS:
        for m in re.finditer(pat, all_text):
            s = m.group(0)
            if s not in found:
                found.append(f"{kind}：{s}")
            if len(found) >= 12:
                break
    if not found:
        add("身份信息（暗标禁用词）", "pass", "未发现投标人名称、人员姓名、企业名称等身份信息")
    else:
        add("身份信息（暗标禁用词）", "fail", f"发现 {len(found)} 处可能暴露投标人身份的内容", found[:12])

    # ---- 13. 页数估算 ----
    chars = sum(len(re.sub(r"\s", "", p.text)) for p in body_paras)
    t_rows = sum(len(t.rows) for t in doc.tables)
    est_pages = chars / BODY_CHARS_PER_PAGE + t_rows * 0.05
    msg = f"正文约 {chars} 字、表格 {len(doc.tables)} 张（{t_rows} 行），按每页约780字估算约 {est_pages:.1f} 页"
    if page_limit:
        if est_pages > float(page_limit):
            add("页数估算", "warn", msg + f"；已超过招标限值 {int(page_limit)} 页（估算值，请以Word实际页码为准）")
        else:
            add("页数估算", "pass", msg + f"；未超过招标限值 {int(page_limit)} 页")
    else:
        add("页数估算", "pass", msg)

    # ---- 14. 待补充占位 ----
    ph = [p.text.strip()[:24] for p in body_paras if "待补充" in p.text or "待生成" in p.text]
    if ph:
        add("内容完整性", "warn", f"存在 {len(ph)} 处“待补充/待生成”占位内容", ph[:5])
    else:
        add("内容完整性", "pass", "未发现待补充占位内容")

    return results


def summarize(results: list) -> dict:
    n_fail = sum(1 for r in results if r["status"] == "fail")
    n_warn = sum(1 for r in results if r["status"] == "warn")
    n_pass = sum(1 for r in results if r["status"] == "pass")
    return {"pass": n_pass, "warn": n_warn, "fail": n_fail, "ok": n_fail == 0}