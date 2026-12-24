# -*- coding: utf-8 -*-
"""施工图分析：从施工图 PDF / DWG 文件清单中提取图纸目录、专业构成、设计参数与说明要点。

- PDF：按页提取文字，识别图签中的“图号 / 图名 / 专业”，抽取设计说明页面并提取关键参数；
- DWG / DXF：仅按文件名整理图纸清单（专业、图名），如需提取说明文字请先转为 PDF；
- 可选：调用大模型对设计说明做结构化提炼（ai_summary），用于写作提示词。
"""
import io
import os
import re
import zipfile
from collections import Counter

# 专业识别规则（按顺序匹配）
DISCIPLINE_RULES = [
    ("结构", ["结构", "配筋", "池体结构", "墙柱", "梁板", "基础图", "基础平面", "楼梯详图", "钢结构", "桩基", "抗浮", "留洞"]),
    ("给排水", ["给排水", "给水", "排水", "消防水", "喷淋", "消火栓", "水施", "渗滤液", "抽水井", "抽排井", "污水", "水处理", "管综", "雨水", "集水池"]),
    ("工艺", ["工艺", "流程", "高程", "设备表", "配药", "加药", "污泥", "压滤", "沉淀"]),
    ("电气", ["电气", "强电", "弱电", "照明", "防雷", "配电", "火灾自动报警", "消防电", "智能化", "光伏", "电施", "外线电", "电缆"]),
    ("暖通", ["暖通", "通风", "空调", "防排烟", "采暖", "抗震支吊架", "支吊架"]),
    ("景观", ["景观", "绿化", "种植", "园林", "铺装", "竖向", "放线"]),
    ("总图", ["总图", "总平面", "室外", "外线", "管网", "道路", "定位", "总说明"]),
    ("装饰", ["装饰", "装修", "材料表", "立面", "节点"]),
    ("建筑", ["建筑", "平面图", "大样图", "门窗", "剖面", "设计总说明", "说明"]),
]

PARAM_PATTERNS = [
    ("建筑面积/面积", r"((?:总建筑面积|建筑面积|总用地面积|用地面积|占地面积|处理面积|堆场面积|临时堆场面积|场地面积|绿化面积|基底面积)[^\d\n]{0,6}[\d,，\.]+(?:万?m2|万?m²|万平方米|平方米|平方|公顷|亩))"),
    ("体积/方量", r"((?:渗滤液积存|积存渗滤液|危废渣|废渣|污染土壤|污染地下水|抽出处理量|清运量|开挖量|库容|容积)[^\n]{0,10}[\d,，\.]+\s*(?:万?m3|万?m³|万?立方米|立方米|m3|万?t|吨))"),
    ("层数", r"(地下\s*\d+\s*层|地上\s*\d+\s*层|层数[:：]?\s*\d+\s*层)"),
    ("建筑高度", r"((?:建筑高度|结构高度|檐高|总高度)[^\d\n]{0,6}[\d\.]+\s*(?:m|米))"),
    ("结构形式", r"((?:结构形式|结构类型|结构体系)[：:]\s*[^\n；;。，,]{2,30})"),
    ("基础形式", r"((?:基础形式|基础类型|桩基础|筏板基础|独立基础|条形基础|独立柱基|桩筏基础)[^\n。；;]{0,20})"),
    ("抗震设防", r"(抗震设防烈度[^\d\n]{0,8}\d+\s*度)"),
    ("抗震等级", r"((?:框架|剪力墙|框架剪力墙|砌体)?抗震等级[^\n。；;]{0,16})"),
    ("耐火等级", r"(耐火等级[^\n。；;]{0,12})"),
    ("防水等级", r"((?:屋面|地下|池体)?防水等级[^\n。；;]{0,16})"),
    ("设计使用年限", r"(设计使用年限[^\n。；;]{0,14})"),
    ("混凝土强度等级", r"(混凝土强度等级[^\n。；;]{0,40})"),
    ("抗渗等级", r"(抗渗等级[：:]?\s*P?\d{1,2}[^\n。；;]{0,14})"),
    ("钢筋级别", r"(钢筋[^\n。；;]{0,16}(?:HRB\d{3,4}|HPB\d{3})[^\n。；;]{0,8})"),
    ("防水材料", r"((?:防水材料|防水做法|防水层)[^\n。；;]{0,26})"),
    ("管材", r"((?:管材|管道材质|管材选用)[^\n。；;]{0,36})"),
    ("电缆/导线", r"((?:电缆型号|导线型号|电缆敷设)[^\n。；;]{0,30})"),
    ("土方/开挖", r"((?:开挖深度|放坡|坡比|马道)[^\n。；;]{0,26})"),
]

KEYWORDS = [
    "HDPE膜", "土工布", "危废渣", "危险废物", "渗滤液", "污染土壤", "化学氧化", "稳定化", "异位修复",
    "地下水", "抽水井", "抽排井", "集水池", "污水处理", "抗渗混凝土", "水泥基渗透结晶", "防水涂料", "旋挖",
    "基坑", "放坡", "马道", "喷淋", "洗车池", "污泥脱水", "配药池", "加药", "压滤", "混凝沉淀", "潜污泵",
    "计量泵", "一体化设备", "除臭", "通风", "照明", "防雷接地", "消防", "绿化", "道路", "围墙", "挡土墙",
    "钢筋", "混凝土", "砌体", "门窗", "保温", "屋面", "抗震", "桩基", "地下室", "建筑防火", "节能",
]

SHEET_CODE_RE = re.compile(r"^(?:图\s*号\s*[：:]?\s*)?([A-Z]{2,8}[A-Za-z0-9]*[\-—–][A-Za-z0-9\u4e00-\u9fa5\-—–_（）()]+)$")
NAMED_CODE_RE = re.compile(r"图\s*号\s*[：:]?\s*([A-Za-z0-9][A-Za-z0-9\-_（）()]{3,32})")
BAD_TITLE_RE = re.compile(r"(审核|审定|校对|制图|设计|图号|日期|比例|项目名称|工程名称|建设单位|设计单位|图纸目录|图纸张数|设计证|编号|备注|会签|专业)")


def guess_discipline(text: str) -> str:
    t = text or ""
    for name, kws in DISCIPLINE_RULES:
        if any(k in t for k in kws):
            return name
    return "其他"


# --------------------------------------------------------------------------- #
# PDF 解析
# --------------------------------------------------------------------------- #
def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _code_of_page(lines: list):
    """在当前页文字中查找图号（优先“图 号XXX”格式）。"""
    for ln in lines:
        m = NAMED_CODE_RE.search(ln.replace("图 号", "图 号"))
        if m:
            return m.group(1).strip()
    for ln in lines:
        m = SHEET_CODE_RE.match(ln.strip())
        if m:
            code = m.group(1).strip()
            if "目录" not in code:
                return code
    return ""


def _title_of_page(lines: list, code_idx: int) -> str:
    """图签中的图名通常位于“图号 / 审核 / 制图”之后、“说明”之前，取最长的一行有效文字。"""
    start = code_idx if code_idx >= 0 else 0
    cands = []
    for ln in lines[start + 1:start + 16]:
        s = _clean(ln)
        if len(s) < 3 or len(s) > 40:
            continue
        if s.startswith(("说明", "注", "备注", "比例", "图 号", "图号")):
            break
        if BAD_TITLE_RE.search(s):
            continue
        if re.fullmatch(r"[\d\.\-/:：]+", s):
            continue
        cands.append(s)
    if not cands:
        return ""
    # 优先包含“图/平面/剖面/详图/大样/说明”等字样且更长的一行
    cands.sort(key=lambda x: (-(int(any(k in x for k in ("图", "平面", "剖面", "大样", "说明", "布置", "结构", "系统"))) * 10 + len(x)), len(x)))
    return cands[0]


def _extract_params(pages: list):
    params, seen_vals, per_label = [], set(), {}
    for pi, text in enumerate(pages, 1):
        flat = re.sub(r"[ \t\u3000]+", "", text or "")
        for k, pat in PARAM_PATTERNS:
            if per_label.get(k, 0) >= 2:
                continue
            m = re.search(pat, flat)
            if not m:
                continue
            val = re.sub(r"\s+", "", m.group(1) if m.groups() else m.group(0))[:90].strip("，,；;。 ")
            if len(val) < 2 or val in seen_vals:
                continue
            params.append({"k": k, "v": val, "page": pi})
            seen_vals.add(val)
            per_label[k] = per_label.get(k, 0) + 1
    return params


def _aux_stats(full_text: str):
    """补充统计：混凝土强度等级、抗渗等级、管径规格。"""
    extra = []
    cs = Counter(re.findall(r"(?<![A-Za-z0-9])C(?:15|20|25|30|35|40|45|50|55|60|65|70|75|80)(?![0-9])", full_text))
    if cs:
        extra.append({"k": "混凝土等级提及", "v": "、".join(f"{k}×{v}" for k, v in cs.most_common(6)), "page": None})
    ps = Counter(re.findall(r"(?<![A-Za-z0-9])P(?:4|6|8|10|12)(?![0-9])", full_text))
    if ps:
        extra.append({"k": "抗渗等级提及", "v": "、".join(f"{k}×{v}" for k, v in ps.most_common(4)), "page": None})
    ds = Counter(re.findall(r"(?:DN|Ø|Φ|Ф|De|de)\s?\d{2,4}", full_text))
    if ds:
        ds_items = []
        for k, v in ds.most_common(8):
            kk = re.sub(r"\s+", "", k)
            ds_items.append("%s×%d" % (kk, v))
        extra.append({"k": "管径规格", "v": "、".join(ds_items), "page": None})
    return extra


_TITLE_KW = ("图", "说明", "平面", "剖面", "布置", "系统", "详图", "大样", "流程", "结构", "配筋")
_TITLE_BAD = re.compile(r"(审核|审定|校对|制图|图号|日期|比例|项目名称|工程名称|建设单位|设计单位|设计证|编号|备注|会签|专业|公司|研究院|图纸目录|图纸张数|CKJT)")


def _sheet_name_from_blocks(blocks: list, W: float, H: float, project_title: str) -> str:
    """按版面位置从图签/图名区提取图纸名称（优先图签区与页眉图名区）。"""
    out = []
    for b in blocks or []:
        try:
            x0, y0, x1, y1, t = b[0], b[1], b[2], b[3], b[4]
        except Exception:
            continue
        s = re.sub(r"\s+", "", t or "")
        if not (4 <= len(s) <= 42):
            continue
        if not any(k in s for k in _TITLE_KW):
            continue
        if _TITLE_BAD.search(s):
            continue
        if "：" in s or ":" in s or re.match(r"^[\d、\.（(]", s):
            continue
        if project_title and project_title in s:
            s = s.replace(project_title, "").strip("（）()-— ")
            if len(s) < 3:
                continue
        pri = 0
        if y1 < H * 0.2:
            pri += 2
        if x0 > W * 0.5 and y0 > H * 0.72:
            pri += 2
        if y0 < H * 0.12:
            pri += 1
        out.append((pri, len(s), s))
    out.sort(key=lambda x: (-x[0], -x[1]))
    return out[0][2] if out else ""


def analyze_pdf(filename: str, data: bytes, max_pages: int = 300) -> dict:
    import fitz  # pymupdf
    doc = fitz.open(stream=data, filetype="pdf")
    n = min(len(doc), max_pages)
    pages, blocks_by_page, sizes = [], [], []
    for i in range(n):
        pg = doc[i]
        pages.append(pg.get_text() or "")
        blocks_by_page.append(pg.get_text("blocks") or [])
        sizes.append((pg.rect.width, pg.rect.height))
    doc.close()

    title, design_unit = "", ""
    for ln in (pages[0].split("\n") if pages else []):
        s = _clean(ln)
        if not design_unit and re.search(r"(勘察|设计|研究院|设计院|集团|有限公司)", s) and 4 <= len(s) <= 40:
            design_unit = s
        if not title and ("工程" in s and 6 <= len(s) <= 60) and not re.search(r"(公司|设计|证书|编号)", s):
            title = s
    if not title:
        for t in pages[:5]:
            m = re.search(r"([\u4e00-\u9fa5A-Za-z0-9（）()]{6,50}(?:工程|项目))", _clean(t))
            if m:
                title = m.group(1)
                break
    if not design_unit:
        for t in pages[:5]:
            m = re.search(r"([\u4e00-\u9fa5]{2,20}(?:勘察|设计|研究院|设计院|有限公司)[\u4e00-\u9fa5]{0,10})", t)
            if m:
                design_unit = m.group(1)
                break

    sheets, notes_pages = [], []
    for i, text in enumerate(pages, 1):
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        if not lines:
            continue
        head = re.sub(r"\s+", "", text[:200])
        whole_head = re.sub(r"\s+", "", text)[:600]
        if ("图纸目录" in head or "设计目录" in head or "总目录" in head
                or "图纸目录" in whole_head or "设计目录" in whole_head or "总目录" in whole_head):
            continue
        code = ""
        for ln in lines:
            m = NAMED_CODE_RE.search(ln)
            if m:
                code = m.group(1).strip()
                break
        if not code:
            for ln in lines:
                m = SHEET_CODE_RE.match(ln.strip())
                if m and "目录" not in m.group(1):
                    code = m.group(1).strip()
                    break
        # 目录页之外的正文页也可能含图号；只要识别到图号即按图纸登记
        if code:
            _w, _h = sizes[i - 1]
            name = _sheet_name_from_blocks(blocks_by_page[i - 1], _w, _h, title)
            sheets.append({"no": code, "name": name or f"第{i}页", "discipline": guess_discipline(name + " " + code),
                           "page": i, "size": ""})
        if len(text) >= 500:
            notes_pages.append((i, text))

    # 去掉同名重复页（如两张相同图号的 PDF 页面）
    dedup, seen_no = [], set()
    for s in sheets:
        key = (s["no"], s["name"])
        if key not in seen_no:
            seen_no.add(key)
            dedup.append(s)
    sheets = dedup

    # 说明摘录：取文字较多的若干页（优先含“概况 / 设计说明 / 总说明”的页）
    notes_pages.sort(key=lambda x: (-len(x[1]), x[0]))
    picked = sorted(notes_pages[:6], key=lambda x: x[0])
    parts = []
    for p, t in picked:
        _t = re.sub(r"[ \t]+", " ", t).strip()
        parts.append("【第%d页】\n%s" % (p, _t))
    notes_excerpt = "\n\n".join(parts)[:9000]

    full_text = "\n".join(pages)
    params = _extract_params(pages)
    try:
        params += _aux_stats(full_text)
    except Exception:
        pass
    kw_counter = Counter({k: full_text.count(k) for k in KEYWORDS if full_text.count(k) > 0})
    keywords = [k for k, _ in kw_counter.most_common(18)]

    disc_counter = Counter(s["discipline"] for s in sheets)
    summary_parts = [f"共 {n} 页，识别图纸 {len(sheets)} 张"]
    if disc_counter:
        summary_parts.append("专业构成：" + "、".join(f"{k}{v}张" for k, v in disc_counter.most_common()))
    if params:
        summary_parts.append("主要设计参数：" + "；".join(f"{p['k']}：{p['v']}" for p in params[:10]))
    if keywords:
        summary_parts.append("图纸关键词：" + "、".join(keywords[:12]))
    return {
        "source": "pdf", "files": [{"name": filename, "pages": n, "type": "pdf"}],
        "title": title, "design_unit": design_unit, "sheets": sheets,
        "discipline_counts": dict(disc_counter), "params": params, "keywords": keywords,
        "notes_excerpt": notes_excerpt, "ai_summary": "", "summary": "。".join(summary_parts) + "。",
    }


# --------------------------------------------------------------------------- #
# DWG / DXF 文件清单
# --------------------------------------------------------------------------- #
def _strip_ext(name: str) -> str:
    base = os.path.splitext(os.path.basename(name))[0]
    base = re.sub(r"(_t\d+)+$", "", base)
    return base.strip()


def analyze_dwg_names(files: list) -> dict:
    """files: [{"name": 文件名, "path": 相对路径}]，仅按文件名整理图纸清单。"""
    sheets = []
    for f in files:
        raw = f.get("path") or f.get("name") or ""
        fn = os.path.basename(raw)
        stem = _strip_ext(fn)
        parts = [p for p in re.split(r"[_\-—\s]+", stem) if p]
        no = ""
        if parts and re.match(r"^[A-Za-z]{1,4}\d{0,4}$", parts[0]):
            no = parts[0]
        name = stem
        if parts and parts[0] == no and len(parts) > 1:
            name = "_".join(parts[1:])
        path_disc = ""
        for seg in re.split(r"[/\\]", raw)[:-1]:
            if seg in [d for d, _ in DISCIPLINE_RULES] or seg in ("建筑", "结构", "给排水", "暖通", "电气", "装饰", "景观", "水施", "电施", "绿化", "总图"):
                path_disc = seg
                break
        disc = guess_discipline(path_disc + " " + raw)
        if path_disc in ("建筑", "结构", "给排水", "暖通", "电气", "装饰", "景观"):
            disc = path_disc if path_disc != "水施" else "给排水"
        sheets.append({"no": no, "name": name, "discipline": disc, "page": None, "size": "", "file": raw})
    disc_counter = Counter(s["discipline"] for s in sheets)
    folders = Counter(os.path.dirname(s.get("file", "")) or "根目录" for s in sheets)
    summary = (f"DWG/DXF 图纸文件 {len(files)} 个（未解析图形内容，仅按文件名整理清单）；专业构成："
               + "、".join(f"{k}{v}个" for k, v in disc_counter.most_common())
               + "。如需提取设计说明与参数：2004/2007 格式 DWG 可直接上传由云端解析（或另存为 DXF 上传）；"
                 "AutoCAD 2010 及以上格式请用本地小助手 tools/cad_text_agent 一键提取“图纸文本包.zip”后上传。")
    return {
        "source": "dwg", "files": [{"name": f.get("name"), "pages": None, "type": "dwg"} for f in files],
        "title": "", "design_unit": "", "sheets": sheets, "discipline_counts": dict(disc_counter),
        "params": [], "keywords": [], "notes_excerpt": "", "ai_summary": "", "summary": summary,
    }


# --------------------------------------------------------------------------- #
# 合并 / 大模型提炼
# --------------------------------------------------------------------------- #
def merge_analyses(items: list) -> dict:
    items = [x for x in items if x]
    if not items:
        return {}
    out = {"source": items[0].get("source", "pdf"), "files": [], "sheets": [], "params": [], "keywords": [],
           "notes_excerpt": [], "ai_summary": [], "title": "", "design_unit": "", "discipline_counts": {}}
    for a in items:
        out["files"] += a.get("files", [])
        out["sheets"] += a.get("sheets", [])
        for p in a.get("params", []):
            pk = p.get("k", "")
            if pk.endswith("提及") or pk == "管径规格":
                continue  # 单张统计项噪声大，合并阶段统一重算
            if p["v"] not in [x["v"] for x in out["params"]]:
                out["params"].append(p)
        for k in a.get("keywords", []):
            if k not in out["keywords"]:
                out["keywords"].append(k)
        if a.get("notes_excerpt"):
            out["notes_excerpt"].append(a["notes_excerpt"])
        if a.get("ai_summary"):
            out["ai_summary"].append(a["ai_summary"])
        if not out["title"] and a.get("title"):
            out["title"] = a["title"]
        if not out["design_unit"] and a.get("design_unit"):
            out["design_unit"] = a["design_unit"]
    out["notes_excerpt"] = "\n\n".join(out["notes_excerpt"])[:12000]
    try:
        for p in _aux_stats(out["notes_excerpt"]):
            if p["v"] not in [x["v"] for x in out["params"]]:
                out["params"].append(p)
    except Exception:
        pass
    out["ai_summary"] = "\n\n".join(out["ai_summary"])
    out["sheets"] = out["sheets"][:400]
    dc = Counter(s.get("discipline", "其他") for s in out["sheets"])
    out["discipline_counts"] = dict(dc)
    if len({f.get("type") for f in out["files"]}) > 1:
        out["source"] = "mixed"
    parts = [f"图纸文件 {len(out['files'])} 个、识别图纸 {len(out['sheets'])} 张"]
    if dc:
        parts.append("专业构成：" + "、".join(f"{k}{v}张" for k, v in dc.most_common()))
    if out["params"]:
        sp, sk = [], set()
        for p in out["params"]:
            if p.get("k") in sk:
                continue
            sk.add(p.get("k")); sp.append(p)
            if len(sp) >= 10:
                break
        parts.append("主要设计参数：" + "；".join(f"{p['k']}：{p['v']}" for p in sp))
    if out["keywords"]:
        parts.append("图纸关键词：" + "、".join(out["keywords"][:15]))
    out["summary"] = "。".join(parts) + "。"
    return out


def ai_summarize(analysis: dict, cfg: dict) -> str:
    """调用大模型把图纸说明提炼为四段式要点。"""
    from core.llm import chat
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("请先在左侧填写大模型 API Key / 模型")
    sheets = analysis.get("sheets", [])[:80]
    sh_txt = "\n".join(f"- {s.get('no', '')} {s.get('name', '')}（{s.get('discipline', '')}）" for s in sheets)
    params_txt = "\n".join(f"- {p['k']}：{p['v']}" for p in analysis.get("params", []))
    notes = (analysis.get("notes_excerpt") or "")[:9000]
    prompt = (
        "以下是工程施工图的图纸目录、自动提取的设计参数和设计说明原文。请从技术标编制（施工组织设计）角度精确提炼图纸要点。\n"
        "严格按以下六段输出，使用纯文本，不要使用 Markdown 的 #、* 等符号，每段用“一、”“二、”开头，内容要具体、可直接引用；只提取原文明确出现的信息，不得编造数据，原文没有的写“图纸未明确，需会审确认”：\n"
        "一、总概况（先用150～250字概括：本套图纸包含几个文件/几张图、涵盖哪些专业、项目/单体基本情况、主要结构形式与规模、最值得注意的2～3个设计特点或风险）\n"
        "二、图纸概况与专业构成（项目/单体名称、图纸张数、专业构成、设计单位、设计依据）\n"
        "三、主要设计参数与技术标准（建筑高度/层数/面积、结构形式、抗震设防、混凝土/钢筋等级、基础与桩基、防水等级与做法、保温节能、管材与设备参数等）\n"
        "四、各专业设计要点与特殊工艺（按建筑/结构/给排水/电气/暖通/总图/工艺实际专业分条；专门列出装配式、阻尼器、地暖、太阳能/热泵、抗震支架、人防、海绵城市、幕墙等特殊做法及关键参数）\n"
        "五、危大工程与超危大工程提示（根据图纸中基坑深度、层高/跨度、幕墙高度、起重吊装、脚手架、顶管/暗挖等信息，列出可能的危大/超危大项目及判定依据）\n"
        "六、图纸会审重点与施工组织建议（重点难点、质量控制点、需进一步核实的尺寸/做法）\n\n"
        f"【图纸文件】{'、'.join(str(f.get('name', '')) for f in analysis.get('files', [])[:6])}\n"
        f"【图纸目录】\n{sh_txt}\n\n【自动提取的参数】\n{params_txt or '无'}\n\n【设计说明原文（节选）】\n{notes or '无'}"
    )
    msgs = [{"role": "system", "content": "你是具有20年经验的施工图会审与技术标编制专家，擅长从施工图设计说明中提炼施工组织设计需要引用的参数与工艺要点。"},
            {"role": "user", "content": prompt}]
    text = chat(cfg["base_url"], cfg["api_key"], cfg["model"], msgs,
                temperature=float(cfg.get("temperature", 0.3)), max_tokens=3000, timeout=240)
    text = re.sub(r"[ \t]+\n", "\n", text or "").strip()
    return text


# --------------------------------------------------------------------------- #
# 供写作提示词使用
# --------------------------------------------------------------------------- #
_STOP = ("施工", "工程", "措施", "技术", "方法", "方案", "质量", "管理", "保证", "主要", "与", "及", "的", "和", "本", "节")


def _title_tokens(title: str):
    toks = [k for k in KEYWORDS if k in title]
    for seg in re.split(r"[\s、，,（）()与及和/]+", title or ""):
        s = seg.strip()
        for w in ("施工", "工程", "措施", "技术", "方法", "方案", "质量", "管理", "保证", "主要"):
            s = s.replace(w, "")
        if len(s) >= 2 and s not in toks and s not in _STOP:
            toks.append(s)
    return toks


def _relevant_lines(text: str, tokens: list, limit: int = 900) -> str:
    if not text:
        return ""
    if not tokens:
        return text[:limit]
    lines = [l.strip() for l in re.split(r"[\n。；;]", text) if len(l.strip()) >= 8]
    scored = []
    for i, l in enumerate(lines):
        sc = sum(l.count(t) for t in tokens)
        if sc > 0:
            scored.append((sc, i, l))
    if not scored:
        return text[:limit]
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = sorted(scored[:12], key=lambda x: x[1])
    out, total = [], 0
    for _, _, l in picked:
        if total + len(l) > limit:
            break
        out.append(l)
        total += len(l)
    return "。".join(out)


def drawing_context(project: dict, unit_title: str = "", chapter_title: str = "", limit: int = 1600) -> str:
    """生成注入写作提示词的“图纸要点”文本。"""
    dr = (project or {}).get("drawings") or {}
    if not dr:
        return ""
    tokens = _title_tokens((chapter_title or "") + " " + (unit_title or ""))
    parts = []
    if dr.get("summary"):
        parts.append("图纸概况：" + dr["summary"])
    params = dr.get("params") or []
    if params:
        # 根据标题关键词筛选相关参数，其余保留前若干个
        rel = [p for p in params if any(t in (p["k"] + p["v"]) for t in tokens)]
        chosen = rel if rel else params[:10]
        parts.append("图纸参数：" + "；".join(f"{p['k']}：{p['v']}" for p in chosen[:12]))
    ai = dr.get("ai_summary") or ""
    if ai:
        ex = _relevant_lines(ai, tokens, limit=min(700, limit // 2))
        if ex:
            parts.append("图纸会审要点：" + ex)
    notes = dr.get("notes_excerpt") or ""
    if notes:
        ex = _relevant_lines(notes, tokens, limit=min(500, limit // 3))
        if ex:
            parts.append("设计说明相关原文：" + ex)
    text = "\n".join(parts).strip()
    return text[:limit]


# --------------------------------------------------------------------------- #
# DWG / DXF / CAD 文字包解析（云端直接解析 DWG、DXF，及本地小助手提取的文字包）
# --------------------------------------------------------------------------- #
_MT_CODE_RE = re.compile(r"\\[ACcFfHhQqTtWwLlOoKkp][^;\\]*;")
_DUMP_TYPES = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF"}
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def clean_mtext(t: str) -> str:
    """清洗 CAD 文字：MTEXT 格式码、特殊符号、控制字符。"""
    s = str(t or "").replace("\x00", "")
    s = s.replace("\\P", "\n").replace("\\p", "\n").replace("\\~", " ").replace("\\X", "\n").replace("\\x", "\n")
    s = _MT_CODE_RE.sub("", s)
    s = s.replace("{", "").replace("}", "")
    s = s.replace("%%d", "°").replace("%%D", "°").replace("%%c", "Φ").replace("%%C", "Φ")
    s = s.replace("%%p", "±").replace("%%P", "±").replace("%%u", "").replace("%%U", "").replace("%%o", "").replace("%%O", "")
    s = s.replace("\\", "")
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def is_text_dump(text: str) -> bool:
    """判断文本是否为 CAD 文字包格式（类型\\t图层\\t文字）。"""
    for ln in (text or "").splitlines()[:60]:
        parts = ln.split("\t")
        if len(parts) >= 2 and parts[0].strip().upper() in _DUMP_TYPES:
            return True
    return False


def _clean_texts_from_lines(lines):
    out = []
    for ln in lines:
        ln = ln.rstrip("\r\n")
        if not ln.strip():
            continue
        parts = ln.split("\t")
        if len(parts) >= 2 and parts[0].strip().upper() in _DUMP_TYPES:
            txt = parts[-1]
        else:
            txt = ln
        for seg in clean_mtext(txt).split("\n"):
            seg = seg.strip()
            if seg:
                out.append(seg)
    return out


_PATH_DISC = {"建筑": "建筑", "结构": "结构", "给排水": "给排水", "水施": "给排水", "暖通": "暖通", "电气": "电气",
              "电施": "电气", "装饰": "装饰", "景观": "景观", "绿化": "景观", "总图": "总图", "工艺": "工艺"}


def _path_discipline(rel_path: str) -> str:
    """相对路径中若含明确专业目录名（如 …/建筑/xxx_t8.dwg），优先采用该专业。"""
    for seg in re.split(r"[/\\]", rel_path or "")[:-1]:
        s = seg.strip()
        if s in _PATH_DISC:
            return _PATH_DISC[s]
    return ""


def stem_sheet_info(rel_path: str, name_hint: str = ""):
    """从文件名/相对路径给出（图号, 图名, 专业）。"""
    raw = rel_path or name_hint
    base = os.path.basename(raw) if raw else (name_hint or "")
    stem = _strip_ext(base) if base else (name_hint or "")
    parts = [p for p in re.split(r"[_\-\s]+", stem) if p]
    no = ""
    if parts and re.match(r"^[A-Za-z]{1,4}\d{0,6}$", parts[0]):
        no = parts[0]
    name = "_".join(parts[1:]) if (no and len(parts) > 1) else stem
    disc = _path_discipline(rel_path) or guess_discipline((rel_path or "") + " " + stem)
    return no, name, disc


_BAD_PARAM_CHARS = "《》〈〉。；;，,"
_BAD_PARAM_WORDS = ("规范", "规程", "图集", "详见", "参见", "应", "要求", "主体结构", "规定", "标准",
                    "有关", "作为", "新型", "连通", "%%", "或")


def _param_ok(k: str, v: str) -> bool:
    """过滤 CAD 说明文字里抓出来的噪声参数（长句碎片、规范条文、同义反复）。"""
    v = (v or "").strip().lstrip("：:")
    if len(v) < 2 or len(v) > 28:
        return False
    if v.endswith("的"):
        return False
    if v.startswith(k) and len(v) <= len(k) + 2:
        return False
    if any(c in v for c in _BAD_PARAM_CHARS):
        return False
    if any(w in v for w in _BAD_PARAM_WORDS):
        return False
    return True


def analyze_text_dump(filename: str, text: str, rel_path: str = "") -> dict:
    """分析一张图纸的文字提取结果（CAD 文字包 / 云端 DWG 提取 / DXF 提取共用）。"""
    lines = (text or "").splitlines()
    texts = _clean_texts_from_lines(lines)
    seen, uniq = set(), []
    for t in texts:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    joined = "\n".join(uniq)
    flat = re.sub(r"\s+", "", joined)
    params = _extract_params([flat])
    try:
        params += _aux_stats(joined)
    except Exception:
        pass
    params = [p for p in params if _param_ok(p.get("k", ""), p.get("v", ""))]
    kw = Counter({k: joined.count(k) for k in KEYWORDS if joined.count(k) > 0})
    keywords = [k for k, _ in kw.most_common(18)]
    # 设计说明摘录：优先长句、含中文的说明性文字，并保持原顺序
    cand = [(len(t), i, t) for i, t in enumerate(uniq) if len(t) >= 8 and _CJK_RE.search(t)]
    cand.sort(key=lambda x: (-x[0], x[1]))
    notes, total = [], 0
    for _, _, t in sorted(cand[:160], key=lambda x: x[1]):
        if total + len(t) > 8000:
            break
        notes.append(t)
        total += len(t)
    notes_excerpt = "\n".join(notes)
    no, name, disc = stem_sheet_info(rel_path or filename, filename)
    sheet = {"no": no, "name": name or filename, "discipline": disc, "page": None, "size": "", "file": (rel_path or filename)}
    parts = [f"解析 {os.path.basename(filename)} 文字 {len(uniq)} 条"]
    if params:
        parts.append("主要设计参数：" + "；".join(f"{p['k']}：{p['v']}" for p in params[:8]))
    if keywords:
        parts.append("图纸关键词：" + "、".join(keywords[:10]))
    return {
        "source": "dwg", "files": [{"name": filename, "pages": None, "type": "dwg"}],
        "title": "", "design_unit": "", "sheets": [sheet],
        "discipline_counts": {disc: 1}, "params": params, "keywords": keywords,
        "notes_excerpt": notes_excerpt, "ai_summary": "",
        "summary": "。".join(parts) + "。", "text_count": len(uniq),
    }


def analyze_dwg_bytes(filename: str, data: bytes, rel_path: str = "") -> dict:
    """云端直接解析 DWG 二进制（R18=2004/2005/2006，R21=2007），返回单张图纸分析。"""
    from core import dwg_reader
    res = dwg_reader.extract_dwg_texts(filename, data)
    txt = "\n".join("TEXT\t\t" + t for t in res.get("texts", []))
    an = analyze_text_dump(filename, txt, rel_path or filename)
    an["summary"] = f"DWG 版本 {res.get('version', '')}；" + an["summary"]
    return an


def _write_tmp_file(suffix: str, data: bytes) -> str:
    import tempfile
    fd, p = tempfile.mkstemp(suffix=suffix, prefix="tb_dwg_")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return p


def analyze_dxf(filename: str, data: bytes, rel_path: str = "") -> dict:
    """用 ezdxf 解析 DXF（ASCII/Binary）中的 TEXT / MTEXT / ATTRIB 文字。"""
    import ezdxf

    tmp = _write_tmp_file(".dxf", data)
    texts = []
    try:
        doc = ezdxf.readfile(tmp)

        def _collect(layout):
            for e in layout.query("TEXT MTEXT"):
                try:
                    t = e.dxf.text if e.dxftype() == "TEXT" else e.text
                    if t:
                        texts.append(str(t))
                except Exception:
                    pass
            for ins in layout.query("INSERT"):
                try:
                    for a in ins.attribs:
                        if a.dxf.text:
                            texts.append(str(a.dxf.text))
                except Exception:
                    pass

        _collect(doc.modelspace())
        for lay in doc.layouts:
            if lay.name != "Model":
                try:
                    _collect(lay)
                except Exception:
                    pass
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    txt = "\n".join("TEXT\t\t" + t for t in texts)
    an = analyze_text_dump(filename, txt, rel_path or filename)
    an["summary"] = "DXF 图纸；" + an["summary"]
    return an


# --------------------------------------------------------------------------- #
# v1.16 图纸总概况（确定性生成，供页面/AI提炼前后展示）
# --------------------------------------------------------------------------- #
def build_overview(analysis: dict) -> str:
    """根据图纸文件、图签、参数与AI摘要，生成面向技术标编写的“总概况”。"""
    an = analysis or {}
    files = an.get("files") or []
    sheets = an.get("sheets") or []
    fcount = len(files)
    scount = len(sheets)
    if not fcount and not scount and not an.get("params") and not an.get("ai_summary"):
        return ""
    discs = []
    for s in sheets:
        d = str(s.get("discipline") or "").strip()
        if d and d != "其他" and d not in discs:
            discs.append(d)
    if not discs:
        for f in files:
            d = str(f.get("discipline") or "").strip()
            if d and d not in discs:
                discs.append(d)
    parts = []
    head = f"本套图纸共解析 {max(fcount, 0)} 个文件、{max(scount, 0)} 张图纸"
    if discs:
        head += "，涵盖" + "、".join(discs[:8]) + "等专业"
    parts.append(head + "。")
    params = an.get("params") or []
    pick_keys = ("结构体系", "结构形式", "建筑高度", "层数", "建筑面积", "建筑面积", "抗震设防",
                 "基础", "桩基", "混凝土强度", "钢筋级别", "防水等级", "防水做法", "保温", "节能", "装配式", "管材")
    picked, seen = [], set()
    for p in params:
        k = str(p.get("k") or "")
        v = str(p.get("v") or "")
        if not k or not v or k in seen:
            continue
        if any(x in k + v for x in pick_keys) or len(picked) < 3:
            picked.append(f"{k}：{v}")
            seen.add(k)
        if len(picked) >= 7:
            break
    if picked:
        parts.append("主要设计参数为：" + "；".join(picked) + "。")
    ai = str(an.get("ai_summary") or "").strip()
    if ai:
        # 摘取 AI 摘要里“总概况”段（若无可取第一段前160字）
        m = re.search(r"(?:一、|1[.、])\s*总概况[：:]?\s*(.{20,260}?)(?:\n\s*(?:二、|2[.、])|$)", ai, flags=re.S)
        if m:
            parts.append("AI提炼总概况：" + re.sub(r"\s+", "", m.group(1))[:220] + "。")
        else:
            first = re.split(r"\n+", ai)[0].strip()
            if first and len(first) > 12:
                parts.append("AI提炼要点：" + first[:180] + "。")
    elif an.get("keywords"):
        parts.append("图纸文字中反复出现的关键词包括：" + "、".join(an.get("keywords")[:10]) + "，可作为施工方案与材料选型的重点。")
    parts.append("施工组织设计应以以上参数为准，图纸未明确的尺寸、标高及节点做法在图纸会审中核实确认。")
    return "".join(parts)
