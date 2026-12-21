# -*- coding: utf-8 -*-
"""技术标正文生成：大模型写作 / 离线要点草稿。"""
import re

from core.llm import chat

SYSTEM_PROMPT = """你是一名具有20年经验的房屋建筑工程技术标（暗标）编制专家，熟悉河北省建设工程施工及工程总承包招标文件的技术标评审规则与暗标格式要求。

写作规范：
1. 只输出正文内容，不输出任何说明、前言、结语或Markdown标记（#、*、-、>`等）；
2. 语言正式、专业、具体，紧扣本工程的规模、单体组成、工期、质量目标和现场条件，措施要可操作、可检查，避免空话套话；
3. 结构层次使用“（1）……”“（2）……”，必要时用“①”“②”细分；每个分条先写观点再写做法；
4. 全部使用中文标点（，。；：、（）），数字、单位、规范编号可用半角；
5. 暗标要求：不得出现投标人名称、人员姓名、企业名称、商标或品牌名称，可用“项目部”“施工单位”“本工程”等表述；
6. 不得输出本节标题，直接从正文第一段开始写；
7. 不得编造具体规范编号；不能确定编号时写规范名称即可。"""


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
        parts.append(f"技术标页数要求：不超过{project['page_limit']}页（暗标，不得出现投标人身份信息）")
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
    if hint:
        lines = "\n".join(f"{i + 1}.{h}" for i, h in enumerate(hint))
        user.append(f"【建议子结构】（可结合内容适当增删）\n{lines}")
    if points:
        lines = "\n".join(f"- {p}" for p in points)
        user.append(f"【写作要点】\n{lines}")
    extra = []
    if "表" in str(unit.get("title", "")):
        extra.append("本节如涉及表格，正文只需说明配备原则、数量与管理要求，表格由平台自动插入，不要自行绘制表格。")
    user.append("【输出要求】直接输出本节正文，使用“（1）”“（2）”分条，分段空行分隔；不要输出标题；不要使用Markdown；不要出现任何企业名称、品牌或人员姓名。"
                + ("" if not extra else "\n" + "\n".join(extra)))
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(user)}]


def _cn(m):
    return {",": "，", ";": "；", ":": "：", "!": "！", "?": "？"}[m.group(0)]


def to_cn_punct(s: str) -> str:
    cjk = r"\u4e00-\u9fa5"
    s = re.sub(rf"(?<=[{cjk}])[,;:!?]", _cn, s)
    s = re.sub(rf"[,;:!?](?=[{cjk}])", _cn, s)
    s = re.sub(r"\(([^()]*[" + cjk + r"][^()]*)\)", r"（\1）", s)
    return s


def clean_text(text: str, drop_title: str = "") -> str:
    """清洗大模型输出：去 Markdown、统一中文标点、规范分段。"""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"```.*?```", "", t, flags=re.S)
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)
    t = t.replace("**", "").replace("__", "")
    lines = []
    for ln in t.split("\n"):
        ln = ln.strip()
        ln = re.sub(r"^[-*•·]\s+", "", ln)
        ln = ln.replace("\u00a0", " ").replace("\u3000", " ")
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if drop_title and ln.replace(" ", "") in (drop_title.replace(" ", ""),):
            continue
        lines.append(ln)
    t = "\n".join(lines)
    t = to_cn_punct(t)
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
    if area:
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
    """生成单个小节正文。返回 (text, source)，source ∈ {"llm", "offline"}。"""
    cfg = cfg or {}
    if cfg.get("api_key") and cfg.get("base_url") and cfg.get("model"):
        msgs = build_messages(project, chapter, unit)
        text = chat(cfg["base_url"], cfg["api_key"], cfg["model"], msgs,
                    temperature=float(cfg.get("temperature", 0.6)),
                    max_tokens=int(cfg.get("max_tokens", 4096)))
        return clean_text(text, drop_title=f"{unit.get('num', '')}{unit.get('title', '')}"), "llm"
    return offline_text(project, chapter, unit), "offline"


def estimate_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))