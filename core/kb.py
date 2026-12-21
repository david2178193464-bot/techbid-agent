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


PROJECTS = _load("projects.json")["projects"]
KNOWLEDGE = _load("knowledge.json")
TEMPLATES = _load("resource_templates.json")
OUTLINE_HINTS = _load("outline_hints.json")


def get_project(pid: str):
    for p in PROJECTS:
        if p["id"] == pid:
            return p
    return None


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


def build_plan(project: dict, page_limit: float = None, outline: list = None):
    """按评分分值权重生成目录与页数分配。

    返回结构::

        {"chapters": [{"ci", "no", "title", "score", "pages", "chars",
                       "units": [{"id", "num", "title", "pages", "chars", "points"}]}],
         "total_pages": float, "page_limit": float}
    """
    limit = float(page_limit if page_limit is not None else project.get("page_limit", 100))
    outline = outline if outline is not None else project.get("outline", [])
    scores = [float(c.get("score") or 1) for c in outline]
    ch_pages = _alloc(limit, scores, precision=0.5)

    chapters = []
    for ci, ch in enumerate(outline):
        children = ch.get("children") or []
        if not children:
            continue
        c_pages = ch_pages[ci]
        u_pages = _alloc(c_pages, [1] * len(children), precision=0.5)
        units = []
        for si, title in enumerate(children):
            if isinstance(title, dict):
                t = title.get("title", "")
                w = float(title.get("weight") or 1)
            else:
                t, w = str(title), 1.0
            pg = u_pages[si]
            units.append({
                "id": f"{ci + 1}-{si + 1}",
                "num": unit_number(project, ci, si),
                "title": t,
                "pages": pg,
                "chars": int(pg * CHARS_PER_PAGE),
                "points": points_for(t, chapter_no=str(ch.get("no", ""))),
                "hint": OUTLINE_HINTS.get(project.get("id", ""), {}).get(t, []),
            })
        chapters.append({
            "ci": ci + 1,
            "no": ch.get("no", str(ci + 1)),
            "title": ch.get("title", ""),
            "score": float(ch.get("score") or 0),
            "pages": c_pages,
            "chars": int(c_pages * CHARS_PER_PAGE),
            "units": units,
        })
    return {"chapters": chapters, "total_pages": round(sum(c["pages"] for c in chapters), 2),
            "page_limit": limit}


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
    # 去重保序，最多 8 条
    seen, out = set(), []
    for p in pts:
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= 8:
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