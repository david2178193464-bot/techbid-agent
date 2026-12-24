# -*- coding: utf-8 -*-
"""v1.16 危大工程识别小 Agent。

- 规则库：住建部令第37号、建办质〔2018〕31号附件1/2、2024版重大事故隐患判定标准、建办质〔2024〕63号严重缺陷清单；
- 识别：先由 analysis.detect_hazards 做规则初筛（含预控项），再由本模块的 AI 小 Agent 结合项目/图纸/清单/规则库复核补充；
- 未配置 API 时仍可输出规则库丰富版识别结果，并保留“施工前复核问题”。
"""
import json
import os
import re

from core.llm import chat

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_PATH = os.path.join(BASE_DIR, "data", "hazard_rules.json")


def load_rules() -> dict:
    try:
        with open(RULES_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"meta": {}, "hazards": [], "major_hazards_2024": [], "severe_defect_checklist": {}}


def _norm_level(s: str) -> str:
    s = str(s or "")
    if "超危" in s or "超过一定规模" in s:
        return "超危大工程"
    if "重大" in s:
        return "重大事故隐患"
    if "重点" in s:
        return "重点危险作业"
    return "危大工程"


def _clean_item(x: dict) -> dict:
    name = str(x.get("name") or "").strip()
    if not name:
        return {}
    return {
        "name": name,
        "level": _norm_level(x.get("level")),
        "category": str(x.get("category") or "").strip(),
        "part": str(x.get("part") or "全场/相关单体").strip(),
        "trigger": str(x.get("trigger") or "").strip(),
        "control": str(x.get("control") or "").strip(),
        "basis": str(x.get("basis") or "住建部令第37号、建办质〔2018〕31号").strip(),
        "confidence": str(x.get("confidence") or "AI复核").strip(),
        "evidence": str(x.get("evidence") or "").strip(),
        "questions": [str(q).strip() for q in (x.get("questions") or []) if str(q).strip()],
    }


def _merge(base: list, extra: list) -> list:
    out = [dict(x) for x in base]
    for item in extra:
        it = _clean_item(item)
        if not it:
            continue
        # 同名或高度相似（名称互相包含）则合并，保留更完整的判定/措施，不重复罗列
        merged = False
        for i, old in enumerate(out):
            a = re.sub(r"[（(].*?[）)]", "", old.get("name", ""))
            b = re.sub(r"[（(].*?[）)]", "", it["name"])
            if a == b or (len(a) >= 4 and a in b) or (len(b) >= 4 and b in a):
                for k in ("trigger", "control", "basis", "evidence", "category", "part"):
                    if len(str(it.get(k) or "")) > len(str(old.get(k) or "")):
                        old[k] = it[k]
                if it.get("questions"):
                    qs = list(old.get("questions") or [])
                    for q in it["questions"]:
                        if q not in qs:
                            qs.append(q)
                    old["questions"] = qs
                if it.get("confidence"):
                    old["confidence"] = it["confidence"]
                if "超危" in it["level"]:
                    old["level"] = it["level"]
                merged = True
                break
        if not merged:
            out.append(it)
    return out


def rules_brief() -> str:
    rules = load_rules()
    lines = []
    for h in rules.get("hazards", []):
        lines.append(f"- {h.get('category')}｜危大：{h.get('threshold')}｜超危大：{h.get('super_threshold')}｜控制：{h.get('control')}")
    return "\n".join(lines[:20])


def major_hazards_brief() -> str:
    rules = load_rules()
    lines = []
    for c in rules.get("major_hazards_2024", []):
        lines.append(f"- {c.get('category')}：" + "；".join(c.get("items", [])[:5]))
    return "\n".join(lines)


def _project_corpus(project: dict, boq: dict = None) -> str:
    from core import boq as boq_mod
    p = project or {}
    parts = [
        f"项目名称：{p.get('name', '')}", f"项目类型：{p.get('category', '') or p.get('project_type', '')}",
        f"建设地点：{p.get('location', '')}", f"工程规模：{p.get('scale', '')}",
        f"承包范围：{p.get('scope', '')}", f"工期：{p.get('duration', '')}",
    ]
    try:
        b = boq_mod.normalize_view(boq or p.get("boq") or {}, p)
        units = []
        for u in b.get("units", [])[:12]:
            divs = "、".join(d.get("name", "") for d in u.get("divisions", [])[:12])
            units.append(f"{u.get('name')}（{divs}）")
        if units:
            parts.append("单位/分部工程：" + "；".join(units))
        tops = [f"{x.get('name')}({x.get('qty')}{x.get('unit','')})" for x in b.get("grouped_top_items", [])[:25]]
        if tops:
            parts.append("主要工程量：" + "、".join(tops))
    except Exception:
        pass
    dr = p.get("drawings") or {}
    if dr.get("params"):
        parts.append("图纸参数：" + "；".join(f"{x.get('k')}：{x.get('v')}" for x in dr.get("params", [])[:18]))
    if dr.get("ai_summary"):
        parts.append("图纸AI提炼要点：" + str(dr.get("ai_summary"))[:1800])
    if p.get("plan_drawing"):
        pd = p.get("plan_drawing") or {}
        interp = pd.get("interpretation") or {}
        if isinstance(interp, dict) and interp.get("site_overview"):
            parts.append("施工平面图解读：" + str(interp.get("site_overview"))[:800])
    return "\n".join(x for x in parts if str(x).split("：", 1)[-1].strip())


def _parse_json_obj(text: str) -> dict:
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {}
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, flags=re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else {}
        except Exception:
            pass
    return {}


def run_ai_agent(project: dict, boq: dict = None, cfg: dict = None) -> dict:
    """调用 AI 小 Agent 复核并补充危大/超危大工程清单，返回规范化结果字典。

    未配置 API 时抛出 RuntimeError，由调用方决定降级为规则版结果。
    """
    from core import analysis as _an
    cfg = cfg or {}
    if not cfg.get("base_url") or not cfg.get("api_key") or not cfg.get("model"):
        raise RuntimeError("请先配置大模型接口，AI危大识别小Agent需要调用模型")
    base = _an.detect_hazards(project, boq)
    base_lines = "\n".join(
        f"- {h.get('level')}｜{h.get('name')}｜部位:{h.get('part')}｜判定:{h.get('trigger')}｜措施:{h.get('control')}"
        for h in base) or "（无）"
    sys_prompt = ("你是房屋建筑与市政工程技术标危大工程识别专家，熟悉《危险性较大的分部分项工程安全管理规定》（住建部令第37号）、"
                  "建办质〔2018〕31号附件1/2、2024版重大事故隐患判定标准、建办质〔2024〕63号严重缺陷清单。"
                  "你的任务是结合项目规模、图纸、清单，逐项识别‘危大工程’和‘超过一定规模的危大工程’，并给出2024版重大事故隐患重点排查项。"
                  "要求：①只输出JSON对象，不要Markdown代码块或解释；②不遗漏、不编造，参数不足的明确标注‘预控（施工前复核）’并提出需核实的问题；"
                  "③危大与超危大严格区分，列出判定阈值；④措施具体可检查。")
    user = f"""【项目与图纸/清单资料】
{_project_corpus(project, boq)}

【住建部令37号/建办质31号危大与超危大规则库（摘要）】
{rules_brief()}

【2024版重大事故隐患判定标准（分类摘要）】
{major_hazards_brief()}

【规则初筛结果（可能不完整）】
{base_lines}

请输出如下JSON：
{{
  "hazards": [
    {{"name":"工程名称","level":"危大工程|超危大工程","category":"基坑工程|模板工程及支撑体系|起重吊装及安装拆卸工程|脚手架工程|拆除工程|暗挖工程|其他-…","part":"所在部位/单体","trigger":"判定条件/规模（列出阈值，含是否超危大）","control":"专项方案/论证/监测/验收等管控要点","basis":"依据文号或条款","confidence":"规则+AI复核|预控（施工前复核）","evidence":"项目资料中的依据或待核实参数","questions":["施工前需核实的问题"]}}
  ],
  "major_hazards": [{{"category":"2024版重大隐患类别","risk":"本工程相关风险点","control":"排查管控要点"}}],
  "notes":"识别说明与待核实参数清单"
}}"""
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]
    # 优先使用轻量模型（更快更省），若未配置则用主模型
    model = cfg.get("fast_model") if (cfg.get("tier_enabled") and cfg.get("fast_model")) else cfg.get("model")
    text = chat(cfg["base_url"], cfg["api_key"], model or cfg["model"], msgs,
                temperature=min(0.3, float(cfg.get("temperature", 0.05))), max_tokens=6000, timeout=180)
    obj = _parse_json_obj(text)
    ai_haz = obj.get("hazards") if isinstance(obj.get("hazards"), list) else []
    merged = _merge(base, ai_haz)
    # 若AI未给出/解析失败，保留规则版结果不丢失
    major = []
    for m in (obj.get("major_hazards") or []):
        if isinstance(m, dict) and (m.get("category") or m.get("risk")):
            major.append({"category": str(m.get("category") or ""), "risk": str(m.get("risk") or ""),
                          "control": str(m.get("control") or "")})
        elif isinstance(m, str) and m.strip():
            major.append({"category": "2024版重大事故隐患", "risk": m.strip(), "control": "施工前逐项排查并留存验收记录"})
    return {"hazards": merged, "major_hazards": major, "notes": str(obj.get("notes") or ""),
            "ai_item_count": len(ai_haz), "model": model or cfg.get("model"), "raw_ok": bool(ai_haz)}


def effective_hazards(project: dict, boq: dict = None) -> list:
    """优先返回 AI 小 Agent 复核后的危大清单（若已保存），否则返回规则识别（含预控项）。"""
    p = project or {}
    saved = p.get("hazards_ai") or {}
    if isinstance(saved, dict) and isinstance(saved.get("hazards"), list) and saved["hazards"]:
        return [dict(x) for x in saved["hazards"]]
    from core import analysis as _an
    return _an.detect_hazards(p, boq)
