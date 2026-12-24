# -*- coding: utf-8 -*-
"""v1.17 法律/标准规范引用核验、行业方向目录与自动修正。

能力：
- 本地核验目录：data/standards_catalog.json（按行业方向标注：水利/房建/市政/给排水/农田/电力/环境/园林/通用）；
- 在线查询：工标网 f.csres.com（可查编号，也可直接输入中文标准名称）；
- 生成正文时按“技术标行业方向”注入对应行业法规/规范目录；
- 正文写完自动核验并修正编号/名称：本地目录 → 未收录时在线查工标网 → 仍有疑问再由 AI 小模型复核（只采纳能核验的修正，避免乱改）；
- UI 可一键对已生成全部正文自动核验修正，并展示核验明细。
"""
import difflib
import html
import json
import os
import re
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG_PATH = os.path.join(BASE_DIR, "data", "standards_catalog.json")
CSRES_SEARCH = "http://f.csres.com/s.jsp?keyword="

# 行业方向关键词（按出现顺序匹配；可同时命中多个方向）
INDUSTRY_PRESETS = {
    "水利": ["水利", "水库", "水闸", "泵站", "堤防", "河道", "灌区", "引水", "调水", "水电站", "水工", "防洪", "农田水利"],
    "房建": ["房建", "房屋建筑", "住宅", "宿舍", "办公楼", "学校", "医院", "厂房", "公建", "钢结构", "混凝土结构", "装饰", "建筑工程"],
    "市政": ["市政", "城市道路", "道路工程", "桥梁", "隧道", "管网", "污水厂", "市政公用", "广场"],
    "给排水": ["给排水", "给水", "排水", "供水", "污水", "雨水", "泵房", "水厂", "管道工程"],
    "农田": ["高标准农田", "农田", "土地整治", "土地整理", "节水灌溉", "机井", "田间道路"],
    "电力": ["电力", "变电", "变电站", "输电", "配电", "架空线路", "电缆", "光伏", "风电", "电网"],
    "环境": ["环境修复", "环境治理", "修复工程", "危废", "危险废物", "渣场", "土壤", "地下水", "填埋", "污染"],
    "园林": ["园林", "绿化", "景观", "公园"],
}
PROJECT_TYPE_INDUSTRY = {"building": "房建", "epc": "房建", "municipal": "市政",
                         "farmland": "农田", "power": "电力", "environmental": "环境"}

LAW_INDUSTRIES = {
    "中华人民共和国水法": {"水利", "农田"},
    "中华人民共和国防洪法": {"水利", "农田", "市政"},
    "中华人民共和国水污染防治法": {"水利", "给排水", "环境", "市政"},
    "中华人民共和国土壤污染防治法": {"环境", "农田"},
    "中华人民共和国固体废物污染环境防治法": {"环境"},
    "中华人民共和国电力法": {"电力"},
    "中华人民共和国节约能源法": {"房建", "电力", "市政"},
    "中华人民共和国消防法": {"房建", "市政", "电力"},
}

# 标准编号前缀（含 /T、/Z 等推荐性/指导性标准）
_PREFIX = r"(?:GB|JGJ|CJJ|SL|JTG|HJ|DL|NY|JT)(?:/T|/Z)?"
_CODE = _PREFIX + r"\s*[A-Za-z]?\d[\d.]{0,12}\s*[-—–]\s*\d{4}"
_TITLE_CODE_RE = re.compile(r"《([^》]{2,90})》\s*(" + _CODE + r")", re.I)
_STANDALONE_RE = re.compile(r"(?<![A-Za-z0-9/])(" + _CODE + r")", re.I)
_TITLE_RE = re.compile(r"《([^》]{2,90})》")
_CODE_STRICT_RE = re.compile(r"^" + _CODE + r"$", re.I)
# 本次运行中工标网在线核验通过的条目（避免同一正文反复在线查询；不落盘）
_ONLINE_CACHE = {}


def load_catalog() -> dict:
    try:
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"laws": [], "standards": []}


def _key(code: str) -> str:
    return re.sub(r"\s+", "", str(code or "").upper())


def _norm_title(t: str) -> str:
    s = str(t or "")
    s = re.sub(r"[《》\s　]", "", s)
    s = s.replace("（", "(").replace("）", ")")
    return s


def norm_code(code: str) -> str:
    """把各种写法规范为统一格式，如 gb/t13663.2-2018 → GB/T 13663.2-2018。"""
    s = str(code or "").strip().upper()
    s = s.replace("—", "-").replace("–", "-").replace("－", "-").replace("_", "-")
    s = re.sub(r"\s+", "", s)
    m = re.match(r"^(GB|JGJ|CJJ|SL|JTG|HJ|DL|NY|JT)(/T|/Z)?([A-Z]?\d+(?:\.\d+)*)-(\d{4})$", s)
    if not m:
        return s
    pre, suf, body, year = m.groups()
    basic = f"{pre}{suf or ''} {body}-{year}"
    try:
        k = _key(basic)
        for row in load_catalog().get("standards", []):
            if _key(row.get("code")) == k:
                return str(row.get("code"))
            if any(_key(a) == k for a in row.get("alias", [])):
                return str(row.get("code"))
    except Exception:
        pass
    return basic


def _build_index(cat: dict):
    idx = {}
    for row in cat.get("standards", []):
        c = row["code"]
        idx[_key(c)] = {"canonical": c, "row": row, "alias_hit": False}
        for a in row.get("alias", []):
            ak = _key(a)
            if ak and ak not in idx:
                idx[ak] = {"canonical": c, "row": row, "alias_hit": True}
    # 工标网在线核验通过但本地目录未收录的条目：本轮后续核验视为通过
    for k, meta in _ONLINE_CACHE.items():
        if k not in idx:
            row = {"code": meta.get("code", ""), "title": meta.get("title", ""), "alias": [],
                   "status": meta.get("status") or "现行", "note": "已通过工标网在线核验"}
            idx[k] = {"canonical": row["code"], "row": row, "alias_hit": False}
    return idx


def detect_industries(direction: str = "", project_type: str = "") -> list:
    """把用户填写的行业方向（自然语言）映射为行业标签列表。"""
    text = str(direction or "").strip()
    hits = []
    for ind, kws in INDUSTRY_PRESETS.items():
        if any(k in text for k in kws):
            hits.append(ind)
    if not hits and project_type:
        pt = PROJECT_TYPE_INDUSTRY.get(str(project_type), "")
        if pt:
            hits.append(pt)
    if not hits:
        hits = ["通用", "房建"]
    return hits


def _standard_matches(row: dict, industries: list) -> bool:
    tags = row.get("industries") or ["通用"]
    if "通用" in tags or not industries:
        return True
    return bool(set(tags) & set(industries))


def laws_for_direction(direction: str = "", project_type: str = "") -> list:
    cat = load_catalog()
    inds = set(detect_industries(direction, project_type))
    out = []
    for name in cat.get("laws", []):
        tags = LAW_INDUSTRIES.get(name)
        if not tags or (tags & inds):
            out.append(name)
    return out


def standards_for_direction(direction: str = "", project_type: str = "") -> list:
    cat = load_catalog()
    inds = detect_industries(direction, project_type)
    rows = [r for r in cat.get("standards", []) if _standard_matches(r, inds)]
    # 与当前方向直接匹配的排前面，通用条目随后
    def _rank(r):
        tags = set(r.get("industries") or [])
        if tags & set(inds) and "通用" not in tags:
            return 0
        return 1
    rows.sort(key=_rank)
    return rows


def catalog_block(limit: int = 60, direction: str = "", project_type: str = "") -> str:
    """供写作提示词使用的标准规范核验库（按行业方向筛选）。"""
    cat = load_catalog()
    inds = detect_industries(direction, project_type)
    display_dir = str(direction or "").strip() or "/".join(inds)
    sts = standards_for_direction(direction, project_type)[:limit]
    lines = []
    for st in sts:
        lines.append(f"- 《{st.get('title', '')}》{st.get('code', '')}（{st.get('status', '现行')}）")
    laws = laws_for_direction(direction, project_type)
    head = f"【已核验法律法规及标准规范库（平台维护，仅可引用下列编号；当前行业方向：{display_dir}）】\n"
    head += "法律法规：" + "".join(f"《{x}》" for x in laws) + "\n标准规范：\n"
    tail = ("\n写作要求：编制依据/规范引用必须使用上述核验库中准确编号与名称，紧扣当前行业方向选用对应行业规范；"
            "不得编造或改写编号；库中未收录的规范只写规范名称，不写编号，或注明“以招标文件及现行有效版本为准”。")
    return head + "\n".join(lines) + tail


def _title_index(cat: dict) -> dict:
    out = {}
    for row in cat.get("standards", []):
        nt = _norm_title(row.get("title", ""))
        if nt:
            out[nt] = row
    return out


def _match_title_row(raw_title: str, cat: dict):
    """按中文名称找目录标准：精确优先，其次高相似度（>=0.92）唯一匹配。"""
    nt = _norm_title(raw_title)
    if not nt:
        return None
    tidx = _title_index(cat)
    if nt in tidx:
        return tidx[nt]
    best = None
    for k, row in tidx.items():
        if nt in k or k in nt:
            r = 0.96
        else:
            r = difflib.SequenceMatcher(None, nt, k).ratio()
        if r >= 0.92 and (best is None or r > best[0]):
            best = (r, row)
    return best[1] if best else None


def _make_row(raw_title: str, raw_code: str, idx: dict, cat: dict = None):
    cat = cat or load_catalog()
    code = norm_code(raw_code)
    k = _key(code)
    hit = idx.get(k)
    title_hit = _match_title_row(raw_title, cat)
    row = {
        "原文": f"《{raw_title}》{raw_code}", "识别编号": code, "原文名称": raw_title,
        "目录名称": "", "建议写法": "", "核验结果": "未收录（待人工核验）",
        "说明": "未在平台核验目录中找到该编号，请点击工标网链接人工复核",
        "工标网链接": CSRES_SEARCH + urllib.parse.quote(code), "类别": "标准规范",
    }
    # 编号查不到但名称能匹配目录：说明编号可能写错/过期
    if not hit and title_hit:
        c = str(title_hit.get("code", ""))
        row["核验结果"] = "需修正"
        row["目录名称"] = title_hit.get("title", "")
        row["建议写法"] = f"《{title_hit.get('title', raw_title)}》{c}"
        row["说明"] = f"编号 {code} 未收录，但名称对应《{title_hit.get('title', '')}》{c}，请核对编号"
        return row
    if not hit:
        return row
    # 编号与名称相互矛盾时，若中文名称明确对应另一部目录标准，以名称对应的标准为准
    if title_hit and _key(title_hit.get("code", "")) != _key(hit["canonical"]):
        hc = str(hit["row"].get("title", ""))
        title_matches_code = _norm_title(raw_title) == _norm_title(hc) or _norm_title(raw_title) in _norm_title(hc) or _norm_title(hc) in _norm_title(raw_title)
        if not title_matches_code:
            alt = title_hit
            c = str(alt.get("code", ""))
            row["核验结果"] = "需修正"
            row["识别编号"] = c
            row["目录名称"] = alt.get("title", "")
            row["建议写法"] = f"《{alt.get('title', raw_title)}》{c}"
            row["说明"] = (f"原标题与编号不对应：编号 {code} 对应《{hc}》，而名称对应《{alt.get('title', '')}》{c}；"
                         "已按标准名称修正编号与名称")
            row["工标网链接"] = CSRES_SEARCH + urllib.parse.quote(c)
            return row
    c = hit["canonical"]
    canon = hit["row"]
    row["目录名称"] = canon.get("title", "")
    title_ok = _norm_title(raw_title) == _norm_title(canon.get("title", ""))
    if not title_ok and canon.get("title", ""):
        rt, ct = _norm_title(raw_title), _norm_title(canon.get("title", ""))
        title_ok = rt in ct or ct in rt
    if c != code or hit["alias_hit"] or not title_ok:
        row["核验结果"] = "需修正"
        reasons = []
        if c != code:
            reasons.append(f"编号应为 {c}")
        if not title_ok:
            reasons.append(f"名称应为《{canon.get('title', '')}》")
        row["说明"] = "；".join(reasons) + ("；" + canon.get("note", "") if canon.get("note") else "")
        row["建议写法"] = f"《{canon.get('title', raw_title)}》{c}"
        if _norm_title(raw_title) == _norm_title(canon.get("title", "")) and c == code:
            row["核验结果"] = "通过"
            row["建议写法"] = row["原文"]
            row["说明"] = ""
    else:
        row["核验结果"] = "通过"
        row["建议写法"] = f"《{canon.get('title', raw_title)}》{c}"
        row["说明"] = canon.get("note", "") or "编号与名称与平台核验目录一致"
    return row


def _law_rows(src: str):
    """核验文中《法律法规》名称以及疑似标准名称的中文写法。"""
    cat = load_catalog()
    law_exact = {_norm_title(x): x for x in cat.get("laws", [])}
    std_titles = {_norm_title(s.get("title", "")): s for s in cat.get("standards", [])}
    all_names = list(law_exact.items()) + [(k, v.get("title", "")) for k, v in std_titles.items()]
    out = []
    for m in _TITLE_RE.finditer(src):
        # 跳过紧接标准编号的《》引用（已由标准编号核验处理）
        tail = src[m.end(): m.end() + 40]
        if re.match(r"\s*" + _CODE, tail, re.I):
            continue
        title = m.group(1).strip()
        nt = _norm_title(title)
        if nt in law_exact:
            out.append({"原文": f"《{title}》", "识别编号": "", "原文名称": title, "目录名称": title,
                        "建议写法": f"《{title}》", "核验结果": "通过",
                        "说明": "法规名称与平台法规目录一致", "工标网链接": "", "类别": "法律法规"})
            continue
        if nt in std_titles:
            # 已由“标准名称未跟编号”逻辑处理的条目，不重复加
            continue
        best = None
        if len(nt) >= 4:
            for key, official in all_names:
                r = difflib.SequenceMatcher(None, nt, key).ratio()
                if r >= 0.88 and (best is None or r > best[0]):
                    best = (r, official)
        if best and _norm_title(best[1]) != nt:
            out.append({"原文": f"《{title}》", "识别编号": "", "原文名称": title,
                        "目录名称": best[1], "建议写法": f"《{best[1]}》", "核验结果": "需修正",
                        "说明": f"中文名称与官方名称不一致（相似度 {best[0]:.0%}），请核对是否应为《{best[1]}》",
                        "工标网链接": "", "类别": "名称核验"})
        elif any(k in title for k in ("法", "条例", "规定", "办法", "准则", "规范", "标准", "规程", "导则")):
            out.append({"原文": f"《{title}》", "识别编号": "", "原文名称": title, "目录名称": "",
                        "建议写法": "", "核验结果": "未收录（待人工核验）",
                        "说明": "平台法规/标准目录未收录该中文名称，请人工确认现行有效名称",
                        "工标网链接": CSRES_SEARCH + urllib.parse.quote(title), "类别": "名称核验"})
    return out


def verify_text(text: str) -> list:
    """核验一段文本中的标准规范编号、名称与法规引用，返回逐条结果（字典列表）。"""
    cat = load_catalog()
    idx = _build_index(cat)
    out, seen = [], set()
    src = str(text or "")
    for m in _TITLE_CODE_RE.finditer(src):
        raw_title, raw_code = m.group(1).strip(), m.group(2).strip()
        code = norm_code(raw_code)
        k = _key(code)
        if k in seen:
            continue
        seen.add(k)
        out.append(_make_row(raw_title, raw_code, idx, cat))

    for m in _STANDALONE_RE.finditer(src):
        raw_code = m.group(1).strip()
        code = norm_code(raw_code)
        k = _key(code)
        if k in seen:
            continue
        seen.add(k)
        hit = idx.get(k)
        row = {
            "原文": raw_code, "识别编号": code, "原文名称": "（未写标准名称）", "目录名称": "",
            "建议写法": "", "核验结果": "未收录（待人工核验）",
            "说明": "未写标准名称，且未在目录中找到该编号",
            "工标网链接": CSRES_SEARCH + urllib.parse.quote(code), "类别": "标准规范",
        }
        if hit:
            c, canon = hit["canonical"], hit["row"]
            row["目录名称"] = canon.get("title", "")
            if c != code or hit["alias_hit"]:
                row["核验结果"] = "需修正"
                row["建议写法"] = f"《{canon.get('title', '')}》{c}"
                row["说明"] = f"编号应写作 {c}；建议补充标准名称《{canon.get('title', '')}》"
            else:
                row["核验结果"] = "通过"
                row["建议写法"] = f"《{canon.get('title', '')}》{c}"
                row["说明"] = "编号与平台核验目录一致（建议同时写明标准名称）"
        out.append(row)

    # 目录中的标准名称出现但后面未跟编号 → 提示补充编号
    compact_src = re.sub(r"\s+", "", src)
    for st in cat.get("standards", []):
        title = st.get("title", "")
        base_title = re.sub(r"\s+", "", title)
        if base_title and base_title in compact_src:
            if _key(st["code"]) in seen:
                continue
            if re.search(re.escape(base_title) + r"[》\s]{0,4}" + re.escape(re.sub(r"\s+", "", st["code"])), compact_src):
                continue
            out.append({
                "原文": f"《{title}》（未见编号）", "识别编号": st["code"], "原文名称": title,
                "目录名称": title, "建议写法": f"《{title}》{st['code']}",
                "核验结果": "待补充编号", "说明": "文中提及该标准名称但后面未写编号，建议补充完整编号",
                "工标网链接": CSRES_SEARCH + urllib.parse.quote(st["code"]), "类别": "标准规范",
            })
    out.extend(_law_rows(src))
    return out


def verify_sections(sections: dict) -> tuple:
    """汇总核验多节正文，返回 (rows, summary_dict)。rows 带“小节”。"""
    rows = []
    for uid, item in (sections or {}).items():
        text = item.get("text", "") if isinstance(item, dict) else str(item or "")
        if not text.strip():
            continue
        for r in verify_text(text):
            rr = dict(r)
            rr["小节"] = str(uid)
            rows.append(rr)
    summ = {"通过": 0, "需修正": 0, "未收录（待人工核验）": 0, "待补充编号": 0}
    for r in rows:
        k = r.get("核验结果", "")
        summ[k] = summ.get(k, 0) + 1
    return rows, summ


def _style_suggestion(sug: str, raw: str, compact: bool = False) -> str:
    """保留原文编号的空格风格：原文编号无空格则建议写法也不加空格；暗标 compact 去掉全部空格。"""
    sug = str(sug or "")
    if compact:
        return re.sub(r"\s+", "", sug)
    raw = str(raw or "")
    m = re.search(r"((?:" + _PREFIX + r")[^《》]*-[—–-]\d{4})", raw, re.I)
    if m and " " not in m.group(1).strip():
        # 仅去掉编号部分中的空格，保留标准名称中的空格
        if "》" in sug:
            title_part, code_part = sug.split("》", 1)
            return title_part + "》" + re.sub(r"\s+", "", code_part)
    return sug


def _apply_row_fix(text: str, row: dict, compact: bool = False) -> tuple:
    """把单条核验建议写入正文；返回 (新正文, 是否改动)。"""
    raw = str(row.get("原文") or "")
    sug = _style_suggestion(row.get("建议写法") or "", raw, compact)
    if not sug or raw == sug:
        return text, False
    if row.get("核验结果") == "待补充编号":
        title = str(row.get("原文名称") or "").strip()
        if not title:
            return text, False
        # 找到正文中的《title》且后面没有标准编号，只补一次；容忍标题内空格差异
        t_compact = re.sub(r"\s+", "", title)
        pat = re.compile(r"《" + r"\s*".join(re.escape(ch) for ch in t_compact) + r"》")
        for m in pat.finditer(text):
            tail = text[m.end(): m.end() + 40]
            if re.match(r"\s*" + _CODE, tail, re.I):
                continue
            code = re.sub(r".*》\s*", "", sug).strip()
            if compact:
                code = re.sub(r"\s+", "", code)
                rep = f"《{t_compact}》{code}"
            else:
                rep = f"《{title}》{code}"
            return text[:m.start()] + rep + text[m.end():], True
        return text, False
    if raw and raw in text:
        return text.replace(raw, sug), True
    return text, False


def _online_fix_row(row: dict) -> tuple:
    """对未收录条目到工标网按编号核验；返回 (更新后的行, 是否在线查到现行标准)。"""
    code = str(row.get("识别编号") or "").strip()
    if not code:
        return row, False
    try:
        res = lookup_csres(code, timeout=6)
    except Exception as e:
        row = dict(row)
        row["说明"] = str(row.get("说明", "")) + f"；在线查询不可用：{str(e)[:80]}"
        return row, False
    exact = None
    for r in res or []:
        rc = str(r.get("编号") or "")
        if _key(norm_code(rc)) == _key(code):
            exact = r
            break
    if not exact:
        return row, False
    status = str(exact.get("状态") or "")
    if any(x in status for x in ("作废", "废止", "被代替")):
        row = dict(row)
        row["核验结果"] = "需修正"
        row["说明"] = f"工标网显示该标准状态为“{status}”，请改用现行有效版本"
        return row, False
    c = norm_code(str(exact.get("编号") or code))
    title = str(exact.get("名称") or "").replace("(附条文说明)", "").strip()
    _ONLINE_CACHE[_key(c)] = {"code": c, "title": title, "status": status or "现行"}
    row = dict(row)
    row["目录名称"] = title
    row["建议写法"] = f"《{title}》{c}"
    row["核验结果"] = "需修正" if (row.get("原文名称") != title or row.get("识别编号") != c) else "通过"
    row["说明"] = f"已通过工标网在线核验（{status or '状态未知'}）"
    row["在线核验"] = True
    if row["建议写法"] == row.get("原文"):
        row["核验结果"] = "通过"
    return row, True


def _ai_review(text: str, rows: list, direction: str, cfg: dict) -> list:
    """让轻量模型只复核仍存疑的引用，返回可安全应用的修正列表。"""
    if not (cfg and cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        return []
    bad = [r for r in rows if r.get("核验结果") != "通过"]
    if not bad:
        return []
    try:
        from core import llm
    except Exception:
        return []
    items = "\n".join(f"- {r.get('原文')}（当前判断：{r.get('核验结果')}；{r.get('说明','')}）" for r in bad[:12])
    prompt = ("请复核下面技术标正文中仍存疑的法律法规/标准规范引用。只能依据【已核验标准规范库】或你确定无疑的现行官方标准，"
              "修正编号写法错误、年份错误或中文名称错误。不确定的不要改。只输出严格 JSON，不要 Markdown：\n"
              '{"corrections":[{"original":"正文中的原始片段（必须逐字存在）","correct":"修正后的完整写法","reason":"原因"}]}\n'
              "没有确定修正时输出 {\"corrections\":[]}。\n\n"
              f"【待复核引用】\n{items}\n\n【已核验标准规范库】\n{catalog_block(direction=direction)}\n")
    try:
        model = cfg.get("fast_model") if (cfg.get("tier_enabled") and cfg.get("fast_model")) else cfg.get("model")
        raw = llm.chat(cfg["base_url"], cfg["api_key"], model, [
            {"role": "system", "content": "你是严谨的工程建设标准规范编辑，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ], temperature=0.0, max_tokens=1200, timeout=60)
    except Exception:
        return []
    m = re.search(r"\{.*\}", raw or "", flags=re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:
        return []
    out = []
    cat = load_catalog()
    valid_codes = {_key(s["code"]) for s in cat.get("standards", [])} | set(_ONLINE_CACHE.keys())
    valid_laws = {_norm_title(x) for x in cat.get("laws", [])}
    valid_titles = {_norm_title(s.get("title", "")) for s in cat.get("standards", [])}
    for c in data.get("corrections") or []:
        if not isinstance(c, dict):
            continue
        orig = str(c.get("original") or "").strip()
        corr = str(c.get("correct") or "").strip()
        if not orig or not corr or orig == corr or orig not in text:
            continue
        # 安全闸门：修正后的编号必须在平台目录中，或只是目录内法规/标准名称的写法修正
        cm = re.search(_CODE, corr, re.I)
        safe = False
        if cm:
            safe = _key(norm_code(cm.group(0))) in valid_codes
        if not safe:
            tm = re.search(r"《([^》]{2,90})》", corr)
            if tm:
                nt = _norm_title(tm.group(1))
                safe = nt in valid_laws or nt in valid_titles
        if safe:
            out.append({"原文": orig, "改为": corr, "原因": str(c.get("reason") or "AI复核")})
    return out


def auto_correct_text(text: str, direction: str = "", cfg: dict = None, online: bool = True,
                      use_ai: bool = True, compact: bool = False) -> dict:
    """自动核验并修正一段正文中的法律/标准规范引用。

    返回 {"text": 修正后的正文, "fixed": [...], "pending": [...], "checked": n, "rows": 最终核验行}
    """
    src = str(text or "")
    if not src.strip():
        return {"text": src, "fixed": [], "pending": [], "checked": 0, "rows": []}
    rows = verify_text(src)
    fixed = []
    # 1) 本地目录可确定的修正/补充编号
    for row in rows:
        if row.get("核验结果") in ("需修正", "待补充编号"):
            src, changed = _apply_row_fix(src, row, compact)
            if changed:
                fixed.append({"原文": row.get("原文"), "改为": _style_suggestion(row.get("建议写法"), row.get("原文"), compact),
                              "结果": row.get("核验结果"), "说明": row.get("说明", "")})
    # 2) 本地未收录：在线工标网核验
    if online:
        unresolved = [r for r in verify_text(src) if r.get("核验结果") == "未收录（待人工核验）" and r.get("识别编号")]
        for row in unresolved[:6]:
            new_row, ok = _online_fix_row(row)
            if ok and new_row.get("建议写法") and new_row.get("核验结果") in ("需修正", "通过"):
                src2, changed = _apply_row_fix(src, new_row, compact)
                if changed:
                    src = src2
                    fixed.append({"原文": new_row.get("原文"), "改为": _style_suggestion(new_row.get("建议写法"), new_row.get("原文"), compact),
                                  "结果": "在线核验修正", "说明": new_row.get("说明", "")})
                elif new_row.get("核验结果") == "通过":
                    fixed.append({"原文": new_row.get("原文"), "改为": new_row.get("原文"),
                                  "结果": "在线核验通过", "说明": new_row.get("说明", "")})
    # 3) 仍有存疑的，调用 AI 小模型复核（仅采纳能核验的修正）
    if use_ai and cfg:
        rows_now = verify_text(src)
        ai_fixes = _ai_review(src, rows_now, direction, cfg)
        for fx in ai_fixes:
            orig, corr = fx["原文"], fx["改为"]
            if orig in src and len(corr) < 200:
                src = src.replace(orig, corr)
                fixed.append({"原文": orig, "改为": corr, "结果": "AI复核", "说明": fx.get("原因", "")})
    final_rows = verify_text(src)
    pending = [{"原文": r.get("原文"), "核验结果": r.get("核验结果"), "说明": r.get("说明", ""),
                "建议写法": r.get("建议写法", ""), "工标网链接": r.get("工标网链接", "")}
               for r in final_rows if r.get("核验结果") != "通过"]
    return {"text": src, "fixed": fixed, "pending": pending, "checked": len(final_rows), "rows": final_rows}


def auto_correct_sections(sections: dict, direction: str = "", cfg: dict = None, online: bool = True,
                          use_ai: bool = True, compact: bool = False) -> dict:
    """对全部已生成小节执行自动核验修正，返回汇总报告（不直接改 sections，由调用方写回）。"""
    report = {"fixed": [], "pending": [], "checked": 0, "texts": {}}
    for uid, item in (sections or {}).items():
        text = item.get("text", "") if isinstance(item, dict) else str(item or "")
        if not str(text).strip():
            continue
        res = auto_correct_text(text, direction=direction, cfg=cfg, online=online, use_ai=use_ai, compact=compact)
        report["checked"] += res["checked"]
        for f in res["fixed"]:
            report["fixed"].append({"小节": str(uid), **f})
        for p in res["pending"]:
            report["pending"].append({"小节": str(uid), **p})
        if res["text"] != text:
            report["texts"][uid] = res["text"]
    return report


def lookup_csres(code: str, timeout: int = 8) -> list:
    """到工标网查询标准（可输编号，也可直接输入中文标准名称；不可用时抛 RuntimeError）。"""
    code = norm_code(code)
    url = CSRES_SEARCH + urllib.parse.quote(code)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Accept-Language": "zh-CN,zh;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(200000)
    except Exception as e:
        raise RuntimeError(f"无法连接工标网：{e}")
    text = raw.decode("gb18030", errors="replace")
    if "超出我们允许的范围" in text or "注册我们的会员" in text:
        raise RuntimeError("工标网今日免费查询次数已达上限，请稍后重试或打开页面上的工标网链接人工核验")
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.S | re.I):
        tds = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
               for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        if len(tds) >= 4:
            code_cell = tds[0]
            if re.search(r"(GB|JGJ|CJJ|SL|JTG|HJ|DL|NY|JT)", code_cell, re.I) and re.search(r"\d{4}", code_cell):
                rows.append({"编号": code_cell, "名称": tds[1],
                             "发布部门": tds[2] if len(tds) > 2 else "",
                             "实施日期": tds[3] if len(tds) > 3 else "",
                             "状态": tds[4] if len(tds) > 4 else ""})
    return rows
