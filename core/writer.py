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


# --------------------------------------------------------------------------- #
# 模型分层：核心方案类用主模型，通用管理类用轻量模型（同一 API Key）
# --------------------------------------------------------------------------- #
CORE_TITLE_KEYWORDS = (
    "施工方案", "施工方法", "施工工艺", "施工技术", "专项施工", "专项方案", "危大工程",
    "重难点", "关键技术", "施工部署", "施工顺序", "施工流程", "主要分部分项", "技术要点",
    "工艺要点", "计算", "验算", "季节性施工", "防污染", "环境保护措施", "质量保证措施",
    "质量控制措施", "质量通病", "安全技术措施", "进度保证措施", "施工进度计划",
    "施工总平面布置", "施工现场平面布置", "施工测量", "土方开挖", "基坑支护", "降水",
    "桩基", "基础工程", "主体结构", "混凝土工程", "钢筋工程", "模板工程", "脚手架",
    "砌体", "防水工程", "装饰装修", "屋面", "给排水", "电气", "暖通", "通风", "电梯",
    "节能工程", "试验检测方案", "检测方案", "技术措施", "保证措施", "应急预案",
)
GENERAL_TITLE_KEYWORDS = (
    "编制依据", "编制原则", "编制说明", "组织机构", "岗位职责", "管理制度", "管理体系",
    "保证体系", "管理目标", "质量目标", "目标控制", "管理方针", "教育培训", "技术培训",
    "成品保护", "回访", "保修", "资料管理", "信息管理", "协调管理", "沟通协调", "应急管理",
    "应急响应", "应急保障", "后勤保障", "成本控制", "成本管理", "绿色施工", "文明施工",
    "环境保护管理", "节能", "节水", "节材", "试验检测管理", "机械设备管理", "劳动力管理",
    "档案管理", "竣工资料", "项目管理制度", "考核", "风险分级", "双重预防", "治安保卫",
    "施工场地", "管理计划", "管理要求", "管理方案", "配备原则", "设备表", "劳动力投入计划",
    "考核表", "协调",
)


def classify_tier(project: dict, chapter: dict, unit: dict) -> str:
    """判断小节模型档位：core=主模型（质量优先），fast=轻量模型（通用管理类）。

    先判断核心方案/技术/措施类关键词，命中即用主模型；未命中核心词、但命中通用管理类
    关键词时才走轻量模型，确保高分值技术方案不降档。
    """
    title = str((unit or {}).get("title", ""))
    if any(k in title for k in CORE_TITLE_KEYWORDS):
        return "core"
    if any(k in title for k in GENERAL_TITLE_KEYWORDS):
        return "fast"
    return "core"


def choose_model(cfg: dict, tier: str) -> tuple:
    """返回 (实际模型名, 实际档位)。未启用分层/未填轻量模型时统一回主模型。"""
    cfg = cfg or {}
    main = (cfg.get("model") or "").strip()
    fast = (cfg.get("fast_model") or "").strip()
    enabled = bool(cfg.get("tier_enabled", False))
    if enabled and fast and fast != main and tier == "fast":
        return fast, "fast"
    return main, "core"


def _chat_with_usage(model: str, msgs: list, cfg: dict, usage: dict, max_tokens: int = None) -> str:
    """调用 chat 并兼容不支持 usage_out 的旧 mock/封装。"""
    kwargs = dict(temperature=float(cfg.get("temperature", 0.6)),
                  max_tokens=int(max_tokens or cfg.get("max_tokens", 8192)))
    try:
        return chat(cfg["base_url"], cfg["api_key"], model, msgs, usage_out=usage, **kwargs)
    except TypeError as e:
        if "usage_out" in str(e):
            return chat(cfg["base_url"], cfg["api_key"], model, msgs, **kwargs)
        raise


def generate_section(project: dict, chapter: dict, unit: dict, cfg: dict = None) -> tuple:
    """生成单个小节正文。返回 (text, source)，source ∈ {"llm"}。

    未配置接口（接口地址 / 模型名称 / 接口密钥任一缺失）时直接抛出异常，不再回退离线草稿。
    支持单 Key 模型分层：通用章节走轻量模型；轻量模型调用失败时自动降级主模型。
    调用摘要写入 cfg["_meta"]（若调用方传入 dict），供界面统计模型/费用。
    """
    cfg = cfg or {}
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("未配置大模型接口（接口地址、模型名称、接口密钥），不能生成小节正文")
    meta = cfg.get("_meta") if isinstance(cfg.get("_meta"), dict) else None
    main_model = (cfg.get("model") or "").strip()
    tier = classify_tier(project, chapter, unit)
    req_model, used_tier = choose_model(cfg, tier)
    msgs = build_messages(project, chapter, unit)

    def _finish(text: str, model_used: str, actual_tier: str, fallback: bool, reason: str, usage: dict):
        if meta is not None:
            meta.update({
                "model_used": model_used,
                "main_model": main_model,
                "requested_model": req_model,
                "tier": actual_tier,
                "fallback": fallback,
                "fallback_reason": reason,
                "usage": dict(usage or {}),
            })
        return clean_text(text, drop_title=f"{unit.get('num', '')}{unit.get('title', '')}",
                          dark=bool(project.get("is_dark", True))), "llm"

    usage = {}
    # 按本节目标篇幅约束输出上限，避免模型无谓拉长、缩短单节响应时间并降低费用
    target_chars = max(600, min(int(unit.get("chars") or 1500), 4500))
    out_tokens = max(1200, min(8192, int(target_chars * 1.8) + 500))
    try:
        text = _chat_with_usage(req_model, msgs, cfg, usage, max_tokens=out_tokens)
        return _finish(text, req_model, used_tier, False, "", usage)
    except Exception as e:
        # 仅当本来是轻量模型时降级；主模型失败直接向上抛出，由外层决定重试
        if req_model != main_model:
            usage_main = {}
            text = _chat_with_usage(main_model, msgs, cfg, usage_main, max_tokens=out_tokens)
            return _finish(text, main_model, "core", True, str(e)[:200], usage_main)
        raise


def estimate_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))