# -*- coding: utf-8 -*-
"""知识库加载、评分项与目录映射、页数分配。"""
import json
import math
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

# 暗标 A4、宋体四号、固定行距30磅条件下，每页正文约可容纳 780 字
CHARS_PER_PAGE = 780

_CN_NUM = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
           "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十"]


def cn_num(n: int) -> str:
    if 0 <= n < len(_CN_NUM):
        return _CN_NUM[n]
    return str(n)


def _load(name: str):
    with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8") as f:
        return json.load(f)


def _load_optional(name: str):
    """读取增量数据文件（不存在时返回 None）。

    同时支持压缩存储（减小仓库体积）：

        1. ``<name>`` 明文 JSON（本地开发优先）；
        2. ``<name>.gz.b64`` gzip + base64 压缩文件；
        3. ``packed/<name>.gz.b64.001`` 等分片（按文件名排序拼接后解压）。
    """
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path):
        return _load(name)
    packed = path + ".gz.b64"
    raw = None
    if os.path.exists(packed):
        with open(packed, "rb") as f:
            raw = f.read()
    else:
        frag_dir = os.path.join(DATA_DIR, "packed")
        prefix = name + ".gz.b64."
        if os.path.isdir(frag_dir):
            frags = sorted(f for f in os.listdir(frag_dir) if f.startswith(prefix))
            if frags:
                buf = []
                for fn in frags:
                    with open(os.path.join(frag_dir, fn), "rb") as f:
                        buf.append(f.read())
                raw = b"".join(buf)
    if raw:
        import base64
        import gzip
        raw = b"".join(raw.split())
        return json.loads(gzip.decompress(base64.b64decode(raw)).decode("utf-8"))
    return None


def _merge_projects(base: list, extra) -> list:
    if not extra:
        return base
    items = extra if isinstance(extra, list) else [extra]
    ids = {p.get("id") for p in base}
    return base + [p for p in items if p.get("id") not in ids]


def _merge_knowledge(base: dict, extra) -> dict:
    if not extra:
        return base
    out = dict(base)
    entries = list(base.get("entries", []))
    seen = {tuple(e.get("keys", [])) for e in entries}
    for e in extra.get("entries", []):
        key = tuple(e.get("keys", []))
        if key not in seen:
            seen.add(key)
            entries.append(e)
    out["entries"] = entries
    return out


def _merge_templates(base: dict, extra) -> dict:
    if not extra:
        return base
    out = dict(base)
    for k, v in extra.items():
        out.setdefault(k, v)
    return out


PROJECTS = _merge_projects(_load("projects.json")["projects"], _load_optional("projects_qmx.json"))
KNOWLEDGE = _merge_knowledge(_load("knowledge.json"), _load_optional("knowledge_environmental.json"))
TEMPLATES = _merge_templates(_load("resource_templates.json"), _load_optional("resource_templates_environmental.json"))
OUTLINE_HINTS = dict(_load("outline_hints.json"))
_qmx_hints = _load_optional("outline_hints_qmx.json")
if _qmx_hints:
    for _k, _v in _qmx_hints.items():
        OUTLINE_HINTS.setdefault(_k, _v)


def get_project(pid: str):
    for p in PROJECTS:
        if p["id"] == pid:
            out = dict(p)
            preset = _load_optional(f"drawings_{pid}.json")
            if preset is not None:
                out["drawings"] = preset
            return out
    return None


def is_dark(project: dict) -> bool:
    """是否技术暗标项目（缺省按暗标处理，兼容旧数据）。"""
    return bool(project.get("is_dark", True))


def is_page_limited(project: dict) -> bool:
    """招标文件是否规定技术标页数上限（明标项目一般不限页数）。"""
    return bool(project.get("page_limited", True))


def list_projects():
    return [{"id": p["id"], "short": p["short"], "name": p["name"], "category": p["category"],
             "page_limit": p["page_limit"]} for p in PROJECTS]


def _alloc(total: float, weights, precision: float = 0.5):
    """按权重分配 total，返回列表，和严格等于 total。"""
    if not weights:
        return []
    s = sum(weights) or 1
    raw = [total * w / s for w in weights]
    out = [round(x / precision) * precision for x in raw]
    diff = total - sum(out)
    # 把误差补到权重最大的项上
    idx = max(range(len(weights)), key=lambda i: weights[i])
    out[idx] = round((out[idx] + diff) / precision) * precision
    return [round(x, 2) for x in out]


def chapter_number(project, ci: int) -> str:
    """一级章节编号文本，如 1. / 一、"""
    if project.get("num_style") == "cn":
        return f"{cn_num(ci + 1)}、"
    return f"{ci + 1}."


def unit_number(project, ci: int, si: int) -> str:
    """二级章节编号文本，如 1.1 / （一）"""
    if project.get("num_style") == "cn":
        return f"（{cn_num(si + 1)}）"
    return f"{ci + 1}.{si + 1}"


# 章内小节经验权重：核心方案/工程概况/危大工程适当加权，附表与一般管理适当减权
_UNIT_WEIGHT_RULES = [
    ("工程概况", 2.0), ("施工部署", 1.5), ("总体施工", 1.5), ("主要施工方法", 1.8),
    ("施工方案", 1.6), ("施工工艺", 1.5), ("危大工程", 1.5), ("超危大", 1.8),
    ("重点难点", 1.5), ("特殊做法", 1.5), ("非常规", 1.5), ("质量通病", 1.2),
    ("附表", 0.65), ("计划表", 0.75), ("设备表", 0.7), ("仪器设备表", 0.7),
    ("劳动力计划", 0.8), ("现场平面布置", 1.2), ("施工进度", 1.2), ("横道图", 0.8),
    ("编制依据", 0.8), ("管理制度", 0.85), ("岗位职责", 0.85), ("应急", 1.1),
]


def experience_unit_weight(title: str, ptype: str = "") -> float:
    t = str(title or "")
    w = 1.0
    for k, val in _UNIT_WEIGHT_RULES:
        if k in t:
            w = max(w, val)
    if ptype in ("environmental",) and any(k in t for k in ("修复", "清挖", "防渗", "渗滤液")):
        w = max(w, 1.8)
    if ptype in ("municipal",) and any(k in t for k in ("道路", "管网", "管道", "顶管", "沟槽")):
        w = max(w, 1.6)
    if ptype in ("farmland",) and any(k in t for k in ("土地平整", "灌溉", "田间道路")):
        w = max(w, 1.6)
    if ptype in ("power",) and any(k in t for k in ("基础", "组塔", "架线", "跨越")):
        w = max(w, 1.6)
    return w


def recommend_sections(score: float, pages: float) -> int:
    """按经验/常见中标技术标结构，给出本章建议小节数（不以分值机械均分）。"""
    # 常见技术标：每小节约2～3页；高分值方案章可到10～14节，低分值管理章6～9节
    base = max(4, min(16, int(round(float(pages) / 2.4))))
    if float(score) >= 15:
        base = max(base, 8)
    elif float(score) >= 10:
        base = max(base, 6)
    return base


def _alloc_with_fixed(total: float, weights, fixed_pages):
    """按权重分配页数；fixed_pages 中非空项按用户指定页数锁定，其余项分配剩余页数。"""
    fixed = []
    for x in fixed_pages:
        try:
            v = float(x)
            fixed.append(v if v > 0 else None)
        except Exception:
            fixed.append(None)
    fixed_sum = sum(x for x in fixed if x is not None)
    free_idx = [i for i, x in enumerate(fixed) if x is None]
    if not free_idx:
        return [round(x, 2) if x is not None else 0 for x in fixed]
    remain = max(0.0, float(total) - fixed_sum)
    alloc_free = _alloc(remain, [weights[i] for i in free_idx], precision=0.5)
    out = []
    j = 0
    for i in range(len(fixed)):
        if fixed[i] is not None:
            out.append(round(fixed[i], 2))
        else:
            out.append(alloc_free[j])
            j += 1
    return out


def outline_from_plan(plan: dict) -> list:
    """把当前 plan 转为可持久化的自定义目录结构（含稳定 id，供增删改后保持正文不串节）。"""
    out = []
    for ch in (plan or {}).get("chapters", []):
        secs = []
        for u in ch.get("units", []):
            secs.append({
                "id": str(u.get("id") or ""),
                "title": str(u.get("title") or ""),
                "pages": u.get("manual_pages"),
                "weight": float(u.get("weight") or 0) or None,
            })
        out.append({
            "id": str(ch.get("id") or f"ch_{ch.get('ci', len(out) + 1)}"),
            "title": str(ch.get("title") or ""),
            "score": float(ch.get("score") or 0),
            "children": secs,
        })
    return out


def normalize_outline(outline: list) -> list:
    """规范化目录：补齐 id、去除空章节/空小节标题（保持顺序）。"""
    out = []
    for ci, ch in enumerate(outline or []):
        if not isinstance(ch, dict):
            continue
        title = str(ch.get("title") or "").strip()
        if not title:
            continue
        ch_id = str(ch.get("id") or f"ch_{ci + 1}")
        secs = []
        for si, it in enumerate(ch.get("children") or []):
            if isinstance(it, dict):
                t = str(it.get("title") or "").strip()
                if not t:
                    continue
                uid = str(it.get("id") or f"{ch_id}_u{si + 1}")
                row = {"id": uid, "title": t}
                if it.get("pages") not in (None, ""):
                    try:
                        pg = float(it.get("pages"))
                        if pg > 0:
                            row["pages"] = pg
                    except Exception:
                        pass
                if it.get("weight") not in (None, ""):
                    try:
                        row["weight"] = max(0.1, float(it.get("weight")))
                    except Exception:
                        pass
                secs.append(row)
            else:
                t = str(it or "").strip()
                if t:
                    secs.append({"id": f"{ch_id}_u{si + 1}", "title": t})
        if not secs:
            continue
        out.append({
            "id": ch_id,
            "title": title,
            "score": max(0.0, float(ch.get("score") or 0) or 0.0),
            "children": secs,
        })
    return out


def build_plan(project: dict, page_limit: float = None, outline: list = None):
    """按评分分值权重生成目录与页数分配。

    支持自定义目录（含稳定章节/小节 id）及用户手工指定小节页数。
    返回结构::

        {"chapters": [{"ci", "id", "no", "title", "score", "pages", "chars",
                       "units": [{"id", "num", "title", "pages", "manual_pages", "chars", "points"}]}],
         "total_pages": float, "page_limit": float}
    """
    limit = float(page_limit if page_limit is not None else project.get("page_limit", 100))
    outline = outline if outline is not None else project.get("outline", [])
    scores = [float(c.get("score") or 1) for c in outline]
    ch_pages = _alloc(limit, scores, precision=0.5)
    project_type = project.get("project_type") or ""

    chapters = []
    for ci, ch in enumerate(outline):
        children = ch.get("children") or []
        if not children:
            continue
        c_pages = ch_pages[ci]
        _ptype = project_type
        _weights, _fixed, _titles = [], [], []
        for _it in children:
            if isinstance(_it, dict):
                _t = str(_it.get("title", ""))
                _w = float(_it.get("weight") or experience_unit_weight(_t, _ptype))
                _fixed.append(_it.get("pages"))
            else:
                _t = str(_it)
                _w = experience_unit_weight(_t, _ptype)
                _fixed.append(None)
            _weights.append(max(0.5, _w))
            _titles.append(_t)
        u_pages = _alloc_with_fixed(c_pages, _weights, _fixed)
        units = []
        for si, title in enumerate(children):
            if isinstance(title, dict):
                t = str(title.get("title", ""))
                w = float(title.get("weight") or experience_unit_weight(t, _ptype))
                uid = str(title.get("id") or f"{ci + 1}-{si + 1}")
                manual = title.get("pages")
            else:
                t = str(title)
                w = experience_unit_weight(t, _ptype)
                uid = f"{ci + 1}-{si + 1}"
                manual = None
            pg = u_pages[si]
            units.append({
                "id": uid,
                "num": unit_number(project, ci, si),
                "title": t,
                "pages": pg,
                "manual_pages": (round(float(manual), 2) if manual not in (None, "") else None),
                "chars": int(pg * CHARS_PER_PAGE),
                "weight": round(w, 2),
                "points": points_for(t, chapter_no=str(ci + 1)),
                "hint": OUTLINE_HINTS.get(project.get("id", ""), {}).get(t, []),
            })
        chapters.append({
            "ci": ci + 1,
            "id": str(ch.get("id") or f"ch_{ci + 1}"),
            "no": str(ci + 1),
            "title": str(ch.get("title", "")),
            "score": float(ch.get("score") or 0),
            "pages": c_pages,
            "chars": int(c_pages * CHARS_PER_PAGE),
            "recommended_sections": recommend_sections(float(ch.get("score") or 0), c_pages),
            "units": units,
        })
    return {"chapters": chapters, "total_pages": round(sum(c["pages"] for c in chapters), 2),
            "page_limit": limit}


# 从 D:\标\例子 中多套中标技术标整理出的模块化写作深度要求（与知识库要点合并）
_EXAMPLE_POINTS = [
    (("工程概况",), [
        "按“工程基本信息 → 总概况 → 具体工程概况”三层组织：总概况写项目类型、建设规模、单体组成、专业构成、合同范围及界面、建设条件",
        "具体工程概况按单位工程（单体）→分部工程逐项写主要施工内容、清单工程量、设计参数和特殊做法，避免只写空泛描述",
        "图纸、招标文件、工程量清单数据交叉核对，图纸未明确处注明“按设计图纸及会审确认”，不得编造数值",
    ]),
    (("施工部署", "总体施工"), [
        "明确项目管理组织机构、主要岗位职责与分包管理界面，附施工部署原则和总体流程",
        "按单体、楼层、施工段划分流水段，说明各阶段插入条件、工序衔接和垂直运输/平面协调",
        "针对多单体平行施工、工期紧、专业交叉等难点提出资源与组织保障",
    ]),
    (("主要施工方法", "施工方案", "施工工艺", "分项工程"), [
        "每个分项按“施工准备→工艺流程→操作要点→质量控制与验收→安全环保及成品保护”闭环展开",
        "结合本单体清单工程量、设计参数和图纸做法写明材料选型、机具配置、施工顺序和检验标准",
        "对特殊工艺、危大工程和常见质量通病单独展开专项措施，不只列名称",
    ]),
    (("质量保证", "质量控制", "质量通病"), [
        "质量目标分解到单位工程、分部工程和分项工程，明确检验批划分、验收程序与责任人",
        "落实样板引路、三检制、隐蔽验收、材料进场验收、见证取样、质量例会与奖惩制度",
        "按本工程分部工程逐项写质量通病防治（渗漏、裂缝、空鼓、标高偏差等）及成品保护",
    ]),
    (("安全生产", "文明施工", "安全技术", "危大工程", "消防", "应急"), [
        "危大工程与超危大工程分开列明清单、部位、判定条件、专项方案编审及专家论证计划",
        "按施工阶段写安全技术措施，覆盖临边洞口、高处作业、临时用电、机械吊装、消防和有限空间",
        "明确安全交底、旁站、验收、监测预警和应急响应流程；文明施工覆盖扬尘、噪声、污水与固废",
    ]),
    (("施工进度", "工期保证", "进度计划", "关键节点"), [
        "用WBS把总工期分解到单体、分部和关键工序，说明关键线路、里程碑节点及穿插条件",
        "从组织、技术、资源（劳动力/材料/机械）、资金和外部协调五方面提出可检查的保证措施",
        "设置进度动态对比、偏差分析与纠偏机制，考虑雨季、节假日及交叉作业影响",
    ]),
    (("机具", "机械设备", "仪器设备", "劳动力"), [
        "设备选型依据工程规模、工期与施工方法，明确型号、数量、进场时间、维保与备用方案",
        "仪器设备满足测量、试验检测与验收需要，注明检定/校准要求",
        "劳动力按施工阶段峰值配置，说明工种搭配、进退场计划、实名制与技能培训",
    ]),
    (("特殊", "非常规", "专项方案"), [
        "逐项列出本工程识别到的特殊工艺，按“准备→工艺参数→操作要点→质量验收→安全环保”展开",
        "说明首件样板、技术论证/专家论证、过程监测与验收要点",
    ]),
]


def points_for(title: str, chapter_no: str = ""):
    """从要点库匹配写作要点。"""
    pts = []
    hits = 0
    for e in KNOWLEDGE.get("entries", []):
        if any(k in title for k in e.get("keys", [])):
            pts.extend(e.get("points", []))
            hits += 1
            if hits >= 3:
                break
    if not pts:
        pts = list(KNOWLEDGE.get("chapter_hints", {}).get(chapter_no, [])) or \
              list(KNOWLEDGE.get("generic_points", []))
    for _keys, _extra in _EXAMPLE_POINTS:
        if any(k in title for k in _keys) or (chapter_no and chapter_no.isdigit() and False):
            pts.extend(_extra)
    # 去重保序，最多 10 条
    seen, out = set(), []
    for p in pts:
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= 10:
            break
    return out


def rubric_of(project: dict):
    """评分项列表（含对应章节）。"""
    return project.get("rubric", [])


def match_chapter_score(project: dict, chapter_no: str):
    """根据 rubric.chapters 找到一级章节对应分值。"""
    for r in project.get("rubric", []):
        if str(chapter_no) in [str(x) for x in r.get("chapters", [])]:
            return r
    return None


def dark_rules_text(project: dict) -> str:
    """把暗标规则拼成一段文字，用于提示词。"""
    d = project.get("dark", {})
    lines = [f"{r['k']}：{r['v']}" for r in d.get("rules", [])]
    return "\n".join(lines) + ("\n处罚：" + d.get("penalty", "") if d.get("penalty") else "")
