# -*- coding: utf-8 -*-
"""技术标正文生成：调用大模型写作（未配置接口时不允许生成）。"""
import re

from core.llm import chat

SYSTEM_PROMPT = """你是一名具有20年经验的房屋建筑工程技术标（暗标）编制专家，熟悉河北省建设工程施工及工程总承包招标文件的技术标评审规则与暗标格式要求。

写作规范：
1. 只输出正文内容，不输出任何说明、前言、结语或Markdown标记（#、*、-、>`等）；
2. 语言正式、专业、具体，紧扣本工程的规模、单体组成、工期、质量目标和现场条件，措施要可操作、可检查，避免空话套话；
3. 结构层次使用“（1）……”“（2）……”，必要时用“①”“②”细分；每个分条先写观点再写做法；
4. 全部使用中文标点（，。；：、（）），不得出现英文半角标点；正文中不得使用任何空格（包括“①”与文字之间、数字与单位之间均不得加空格）；数字、单位、字母型号与规范编号可用半角；
5. 暗标要求：不得出现投标人名称、人员姓名、企业名称、商标或品牌名称，可用“项目部”“施工单位”“本工程”等表述；
6. 不得输出本节标题，直接从正文第一段开始写；
7. 不得编造具体规范编号；不能确定编号时写规范名称即可。"""

OPEN_PROMPT = """你是一名具有20年经验的工程施工技术标（明标）编制专家，熟悉四川省房屋建筑和市政工程综合评估法评审规则，以及危险废物渣场治理、污染土壤异位修复、地下水抽出处理等环保工程的施工工艺与管理要求。

写作规范：
1. 只输出正文内容，不输出任何说明、前言、结语或Markdown标记（#、*、-、>`等）；
2. 语言正式、专业、具体，紧扣本工程的治理内容、工程量、240日历天工期、质量目标和现场环境条件，措施要可操作、可检查、有量化指标，避免空话套话；
3. 结构层次使用“（1）……”“（2）……”，必要时用“①”“②”细分；每个分条先写观点再写做法；
4. 全部使用中文标点（，。；：、（）），数字、单位、规范编号可用半角；
5. 本项目为明标（不采用暗标评审）：可用“我公司”“项目部”“施工单位”“本工程”等表述，但不得编造具体企业名称、商标、品牌或人员姓名；
6. 不得输出本节标题，直接从正文第一段开始写；
7. 不得编造具体规范编号；不能确定编号时写规范名称即可；
8. 涉及数据时优先采用工程概况和写作要点中给出的工程量，不要自行编造相互矛盾的数值。"""


def system_prompt(project: dict) -> str:
    return SYSTEM_PROMPT if project.get("is_dark", True) else OPEN_PROMPT


def overview_text(project: dict) -> str:
    parts = [
        f"项目名称：{project.get('name', '')}",
        f"建设地点：{project.get('location', '')}",
        f"工程规模：{project.get('scale', '')}",
        f"计划工期：{project.get('duration', '')}",
        f"质量标准：{project.get('quality', '')}",
        f"承包范围：{project.get('scope', '')}",
    ]
    if project.get("page_limit"):
        if project.get("is_dark", True):
            parts.append(f"技术标页数要求：不超过{project['page_limit']}页（暗标，不得出现投标人身份信息）")
        else:
            parts.append(f"技术标页数要求：招标文件未设页数上限（明标），平台建议按约{project['page_limit']}页控制")
    return "\n".join(p for p in parts if p.split("：", 1)[-1])


def _criteria_text(chapter: dict, project: dict) -> str:
    for r in project.get("rubric", []):
        if str(r.get("item", "")).replace(" ", "") in str(chapter.get("title", "")).replace(" ", "") or \
                str(chapter.get("no")) in [str(x) for x in r.get("chapters", [])]:
            return f"评分项：{r.get('item')}（标准分 {r.get('score')} 分）\n评分标准：{r.get('criteria', '')}"
    return f"评分项：{chapter.get('title')}（标准分 {chapter.get('score')} 分）"


def build_messages(project: dict, chapter: dict, unit: dict, target_chars: int = None) -> list:
    target = int(target_chars or unit.get("chars") or 1500)
    target = max(600, min(target, 4500))
    hint = unit.get("hint") or []
    points = unit.get("points") or []
    user = [f"【工程概况】\n{overview_text(project)}",
            f"【所属章节】{chapter.get('no')}{chapter.get('title')}（本章分配 {chapter.get('pages')} 页）\n{_criteria_text(chapter, project)}",
            f"【本节标题】{unit.get('num')}{unit.get('title')}",
            f"【本节目标篇幅】约 {target} 字（正文不少于 {int(target * 0.75)} 字）"]
    if project.get("drawings"):
        try:
            from core import drawings as _drawings
            dctx = _drawings.drawing_context(project, unit.get("title", ""), chapter.get("title", ""))
            if dctx:
                user.append("【图纸分析要点】（来自施工图解析，请优先引用其中的结构形式、材料等级、尺寸做法等参数，数据不得与图纸矛盾）\n" + dctx)
        except Exception:
            pass
    if hint:
        lines = "\n".join(f"{i + 1}.{h}" for i, h in enumerate(hint))
        user.append(f"【建议子结构】（可结合内容适当增删）\n{lines}")
    if points:
        lines = "\n".join(f"- {p}" for p in points)
        user.append(f"【写作要点】\n{lines}")
    extra = []
    if "表" in str(unit.get("title", "")):
        extra.append("本节如涉及表格，正文只需说明配备原则、数量与管理要求，表格由平台自动插入，不要自行绘制表格。")
    if project.get("is_dark", True):
        tail = "【输出要求】直接输出本节正文，使用“（1）”“（2）”分条，分段空行分隔；不要输出标题；不要使用Markdown；不要出现任何企业名称、品牌或人员姓名。"
    else:
        tail = "【输出要求】直接输出本节正文，使用“（1）”“（2）”分条，分段空行分隔；不要输出标题；不要使用Markdown；本项目为明标，可按通用技术标规范表述（不编造具体企业名称与人员姓名）。"
    user.append(tail + ("" if not extra else "\n" + "\n".join(extra)))
    return [{"role": "system", "content": system_prompt(project)},
            {"role": "user", "content": "\n\n".join(user)}]


def _cn(m):
    return {",": "，", ";": "；", ":": "：", "!": "！", "?": "？"}[m.group(0)]


def to_cn_punct(s: str) -> str:
    """把正文中的英文标点统一转换为中文全角标点（保留数字小数点和常用技术符号）。"""
    if not s:
        return s
    s = s.translate(str.maketrans({
        ",": "，", ";": "；", ":": "：", "!": "！", "?": "？",
        "(": "（", ")": "）", "[": "【", "]": "】",
    }))
    s = s.replace("...", "……")

    def _pair(text, ch, left, right):
        out, opening = [], True
        for c in text:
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


def clean_text(text: str, drop_title: str = "", dark: bool = False) -> str:
    """清洗大模型输出：去 Markdown、统一中文标点、规范分段；暗标同时去除全部空格。"""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    t = t.replace("**", "").replace("__", "")
    lines = []
    for ln in t.split("\n"):
        ln = ln.strip()
        ln = re.sub(r"^[-*•·]\s+", "", ln)
        ln = ln.replace("\u00a0", " ").replace("\u3000", " ")
        if dark:
            ln = re.sub(r"\s+", "", ln)
        else:
            ln = re.sub(r"[ \t]+", " ", ln).strip()
        if drop_title and ln.replace(" ", "") in (drop_title.replace(" ", ""),):
            continue
        lines.append(ln)
    t = "\n".join(lines)
    t = to_cn_punct(t)
    if dark:
        t = re.sub(r"[ \t\u3000\xa0]+", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def offline_text(project: dict, chapter: dict, unit: dict) -> str:
    """不调用大模型时的离线草稿：工程信息 + 写作要点，整理成段落。"""
    title = unit.get("title", "")
    chapter_title = chapter.get("title", "")
    points = unit.get("points") or []
    hint = unit.get("hint") or []
    area = project.get("area_m2")
    lead = f"{title}是{chapter_title}的重要内容。"
    if project.get("tables_profile") == "environmental":
        lead += (f"本工程{project.get('scale', '').split('；')[0]}，"
                 f"计划工期{project.get('duration', '')}，质量目标为{project.get('quality', '')}。")
    elif area:
        lead += (f"本工程{project.get('scale', '').split('；')[0]}，总建筑面积约{area}平方米，"
                 f"计划工期{project.get('duration', '')}，质量目标为{project.get('quality', '')}。")
    else:
        lead += f"本工程{project.get('scale', '').split('；')[0]}，计划工期{project.get('duration', '')}。"
    paras = [lead]
    if hint:
        ps = [f"（{i + 1}）{h}。" for i, h in enumerate(hint[:8])]
        paras.append("围绕本节内容，重点从以下方面展开：" + "".join(ps))
    if points:
        ps = [f"（{i + 1}）{p}。" for i, p in enumerate(points[:8])]
        paras.append("具体工作内容和要求包括：" + "".join(ps))
    paras.append("项目部将明确责任分工，落实过程检查与动态调整，确保本节各项措施落地并满足招标文件及评分标准要求。")
    return "\n".join(paras)


def generate_section(project: dict, chapter: dict, unit: dict, cfg: dict = None) -> tuple:
    """生成单个小节正文。返回 (text, source)，source ∈ {"llm"}。

    未配置接口（接口地址 / 模型名称 / 接口密钥任一缺失）时直接抛出异常，
    不再回退到离线要点草稿。
    """
    cfg = cfg or {}
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("未配置大模型接口（接口地址、模型名称、接口密钥），不能生成小节正文")
    msgs = build_messages(project, chapter, unit)
    text = chat(cfg["base_url"], cfg["api_key"], cfg["model"], msgs,
                temperature=float(cfg.get("temperature", 0.6)),
                max_tokens=int(cfg.get("max_tokens", 8192)))
    return clean_text(text, drop_title=f"{unit.get('num', '')}{unit.get('title', '')}",
                      dark=bool(project.get("is_dark", True))), "llm"


def estimate_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))