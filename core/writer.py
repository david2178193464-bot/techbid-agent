# -*- coding: utf-8 -*-
"""技术标正文生成：按项目类型与章节要求调用大模型写作（未配置接口时不允许生成）。"""
import re

from core import boq as boq_mod
from core.llm import chat

PROJECT_TYPE_EXPERT = {
    "building": "房屋建筑工程（住宅、公建、宿舍、厂房等）施工总承包",
    "epc": "房屋建筑工程工程总承包（EPC）设计施工融合管理",
    "municipal": "市政基础设施工程（道路、雨污水管网、给排水、照明、交通、绿化等）",
    "farmland": "高标准农田与土地整治工程（土地平整、灌溉与排水、田间道路、农田防护）",
    "power": "电力工程（变电站土建、铁塔组立、架线、接地、电气安装与停电跨越配合）",
    "environmental": "环境修复与危险废物渣场治理工程（清挖转运、防渗封场、土壤及地下水修复、渗滤液/污水处理）",
    "other": "建设工程施工",
}

BASE_RULES = """写作规范：
1. 只输出正文内容，不输出任何说明、前言、结语或Markdown标记（#、*、-、>`等）；
2. 语言正式、专业、具体，紧扣本工程规模、单体组成、工期、质量目标、图纸参数和现场条件；措施要可操作、可检查、有量化指标，避免空话套话；
3. 分段层次使用“（1）……”“（2）……”；每个分条先写观点再写具体做法、参数、频次、责任岗位或验收标准，不得只堆砌口号；
4. 必须使用【工程概况】【图纸分析要点】【工程量清单】中给出的项目和专业数据，不得编造图纸或清单中没有的数值；数据不确定时用“按设计图纸及专项方案确定”等表述；
5. 不得输出本节标题，直接从正文第一段开始写；
6. 不得编造具体规范编号；涉及法律法规、标准规范时必须使用【已核验标准规范库】中的准确名称与编号，库中未收录的只写规范名称不写编号，不得自行改写编号或年份。"""

DARK_RULE = """7. 技术暗标要求：不得出现投标人名称、人员姓名、企业名称、商标、品牌或项目业绩等可识别身份信息，统一用“施工单位”“项目部”“本工程”等表述；全部使用中文标点（，。；：、（）），正文不得含空格（数字、单位、规范编号、型号可用半角）；不得使用加粗、倾斜、下划线等格式。"""

OPEN_RULE = """7. 本项目为明标（不采用暗标评审）：可用“我公司”“项目部”“施工单位”“本工程”等表述，但不得编造具体企业名称、商标、品牌或人员姓名；可使用中文标点，数字、单位、规范编号可用半角。"""

SECTION_RULE = """【分段与内容深度要求】
- 每节按主题拆分为4～7个层次，用“（1）……”“（2）……”编号，每层约150～300字，形成“观点—依据/参数—具体做法—检查验收/责任”的完整闭环；
- 分项工程施工类小节按“施工准备→工艺流程及操作要点→质量控制与验收→安全环保及成品保护”展开；
- 管理保证类小节按“目标与体系→职责分工→制度/过程控制→检查考核→持续改进”展开；
- 结合本工程单体名称、分部工程、清单工程量、设计参数、特殊工艺和危大工程写针对性措施，避免通用模板语言。"""


def project_type(project: dict) -> str:
    return boq_mod.detect_project_type(project or {})


def industry_direction(project: dict) -> str:
    """用户填写的技术标行业方向（如水利工程、市政给排水、高标准农田）；留空时按项目类型自动推断。"""
    d = str((project or {}).get("industry_direction") or "").strip()
    if d:
        return d
    try:
        from core import standards as _std
        inds = _std.detect_industries("", project_type(project))
        return "、".join(inds) if inds else ""
    except Exception:
        return ""


def system_prompt(project: dict) -> str:
    ptype = project_type(project)
    expert = PROJECT_TYPE_EXPERT.get(ptype, PROJECT_TYPE_EXPERT["other"])
    pname = str(project.get("name") or "本工程")
    dark = bool(project.get("is_dark", True))
    rules = DARK_RULE if dark else OPEN_RULE
    mode = "技术暗标" if dark else "技术标（明标）"
    direction = industry_direction(project)
    dir_rule = ""
    if direction:
        dir_rule = (f"\n\n【本技术标行业方向：{direction}】必须紧扣该行业方向编写：优先采用该行业的施工工艺、验收口径、"
                    "危大工程管理要求和标准规范，不得套用与行业不符的房建或其他专业做法；引用法律法规与标准规范时，"
                    "必须从【已核验标准规范库】中选择该行业对应的现行标准。")
    return (f"你是一名具有20年经验的{expert}技术标编制专家，熟悉建设工程施工质量验收、危大工程管理及{mode}评审规则。"
            f"当前项目：{pname}。\n\n" + BASE_RULES + "\n" + rules + "\n\n" + SECTION_RULE + dir_rule)


def overview_text(project: dict) -> str:
    ptype = project.get("project_type") or project_type(project)
    parts = [
        f"项目名称：{project.get('name', '')}",
        f"项目类型：{boq_mod.TYPE_LABEL.get(ptype, ptype)}",
        f"建设地点：{project.get('location', '')}",
        f"工程规模：{project.get('scale', '')}",
        f"计划工期：{project.get('duration', '')}",
        f"质量标准：{project.get('quality', '')}",
        f"承包范围：{project.get('scope', '')}",
    ]
    _dir_txt = industry_direction(project)
    if _dir_txt:
        parts.append(f"技术标行业方向：{_dir_txt}")
    if project.get("page_limit"):
        if project.get("is_dark", True):
            parts.append(f"技术标页数要求：不超过{project['page_limit']}页（暗标，不得出现投标人身份信息）")
        else:
            parts.append(f"技术标页数要求：招标文件未设页数上限（明标），平台建议按约{project['page_limit']}页控制")
    units = []
    try:
        b = boq_mod.normalize_view(project.get("boq") or {}, project)
        units = [u["name"] for u in (b.get("units") or [])]
        if not units:
            units = boq_mod._parse_scale_units(project)
    except Exception:
        units = boq_mod._parse_scale_units(project)
    if units:
        parts.append("单体/单位工程组成：" + "、".join(units[:10]))
    # 图纸关键参数简要注入（详细由 drawing_context 按小节筛选）
    dr = project.get("drawings") or {}
    if dr.get("params"):
        ps = [f"{p.get('k')}：{p.get('v')}" for p in dr.get("params", [])[:6]]
        parts.append("图纸主要参数：" + "；".join(ps))
    return "\n".join(p for p in parts if p.split("：", 1)[-1])


def _criteria_text(chapter: dict, project: dict) -> str:
    for r in project.get("rubric", []):
        if str(r.get("item", "")).replace(" ", "") in str(chapter.get("title", "")).replace(" ", "") or \
                str(chapter.get("no")) in [str(x) for x in r.get("chapters", [])]:
            return f"评分项：{r.get('item')}（标准分 {r.get('score')} 分）\n评分标准：{r.get('criteria', '')}"
    return f"评分项：{chapter.get('title')}（标准分 {chapter.get('score')} 分）"


def _special_text(project: dict, limit: int = 10) -> str:
    try:
        from core import analysis as _an
        sp = _an.detect_special_processes(project)
        if sp:
            return "、".join(s["name"] for s in sp[:limit])
    except Exception:
        pass
    return ""


def _hazard_text(project: dict) -> str:
    try:
        from core import hazard_agent as _ha
        hz = _ha.effective_hazards(project)
        if not hz:
            return ""
        lines = []
        for h in hz[:22]:
            conf = h.get("confidence") or ""
            extra = f"｜识别方式：{conf}" if conf and "预控" in conf else ""
            lines.append(f"- {h['level']}｜{h['name']}｜部位：{h['part']}｜判定：{h['trigger']}｜管控：{h['control']}{extra}")
        return "\n".join(lines)
    except Exception:
        return ""


def _overview_block(project: dict) -> str:
    try:
        from core import analysis as _an
        return _an.build_overview(project, project.get("boq")).get("text", "")
    except Exception:
        return ""


def build_messages(project: dict, chapter: dict, unit: dict, target_chars: int = None) -> list:
    target = int(target_chars or unit.get("chars") or 1800)
    target = max(800, min(target, 6000))
    hint = unit.get("hint") or []
    points = unit.get("points") or []
    title = str(unit.get("title", ""))
    chapter_title = str(chapter.get("title", ""))
    user = [f"【工程概况】\n{overview_text(project)}",
            f"【所属章节】{chapter.get('no')}{chapter_title}（本章分配 {chapter.get('pages')} 页）\n{_criteria_text(chapter, project)}",
            f"【本节标题】{unit.get('num')}{title}",
            f"【本节目标篇幅】约 {target} 字（正文不少于 {int(target * 0.78)} 字）"]
    _dir_txt = industry_direction(project)
    if _dir_txt:
        user.append("【技术标行业方向（必须贯穿全文）】\n" + _dir_txt +
                    "\n写作要求：结合该行业方向的施工规范、验收标准、工艺特点和常用管理措施写作；"
                    "法律法规与标准规范只引用【已核验标准规范库】中对应本行业的条目。")

    if project.get("drawings"):
        try:
            from core import drawings as _drawings
            dctx = _drawings.drawing_context(project, title, chapter_title)
            if dctx:
                user.append("【图纸分析要点】（来自施工图解析，请优先引用其中的结构形式、材料等级、尺寸做法、图号参数；数据不得与图纸矛盾）\n" + dctx)
        except Exception:
            pass

    # 章节/小节手动或 AI 生成的针对性写作方向
    dirs = project.get("wr_directions") or {}
    ch_dir = str(dirs.get(f"ch_{chapter.get('no')}", "") or "").strip()
    u_dir = str(dirs.get(f"u_{unit.get('id')}", "") or unit.get("direction", "") or "").strip()
    if ch_dir:
        user.append("【本章针对性写作方向】（必须逐条落实）\n" + ch_dir)
    if u_dir:
        user.append("【本节针对性写作要求】（必须逐条落实，不得遗漏）\n" + u_dir)

    # 工程概况：招标文件 + 清单 + 图纸 + 基本信息融合，按总/分结构
    if "工程概况" in title:
        ov = _overview_block(project)
        if ov:
            user.append("【工程概况结构化数据（招标文件+清单+图纸综合）】\n" + ov[:4200])
        user.append("【工程概况必须按以下结构编写】\n（1）工程基本信息：项目名称、建设地点、招标人、计划工期、质量标准、承包范围及最高限价等；\n（2）总概况：项目类型、建设规模、单体/单位工程组成、专业构成、合同范围与界面、建设条件及主要设计参数；\n（3）具体工程概况：按单位工程（单体）→分部工程逐项说明主要施工内容、清单工程量、设计参数和特殊做法；不得只写空泛描述。")

    # 危大工程：区分危大与超危大
    if "危大" in title or "超危大" in title or "专项施工方案" in title:
        hz = _hazard_text(project)
        if hz:
            user.append("【本工程危大/超危大工程识别结果（按住建部令第37号、建办质〔2018〕31号）】\n" + hz)
        user.append("【危大工程章节必须按以下层次编写】\n（1）危大工程清单及部位；（2）超过一定规模的危大工程清单及判定条件；（3）专项施工方案编制、审核与专家论证计划（超危大工程须不少于5名专家论证）；（4）方案交底、现场监管、旁站与验收；（5）监测监控与预警；（6）应急处置。危大与超危大必须分开列明，不得混写。")

    # 特殊工艺
    sp = _special_text(project)
    if sp and any(k in title + chapter_title for k in ("特殊", "非常规", "专项", "施工方法", "施工方案", "技术措施")) and \
            not any(k in title for k in ("质量", "进度", "安全", "文明")):
        user.append("【本工程识别到的非常规工艺/特殊做法】\n" + sp + "\n写作要求：对本节涉及的特殊工艺逐项写明施工准备、工艺流程、技术参数、质量验收标准、安全环保及成品保护措施；若本节标题为“非常规工艺及特殊做法”，须逐项分条展开，不得只列名称。")

    if "质量" in title and any(k in title for k in ("分部分项", "分项", "质量保证措施")):
        try:
            b = boq_mod.normalize_view(project.get("boq") or {}, project)
            divs = []
            for u in b.get("units", []):
                for d in u.get("divisions", []):
                    if d["name"] not in divs:
                        divs.append(d["name"])
            if divs:
                user.append("【质量保证应覆盖的分部工程】\n" + "、".join(divs[:18]) + "\n要求逐一说明质量控制要点、检验批划分、验收标准和常见质量问题防治。")
        except Exception:
            pass

    if hint:
        lines = "\n".join(f"{i + 1}.{h}" for i, h in enumerate(hint))
        user.append(f"【建议子结构】（可结合本工程实际适当增删，但不得缺失关键控制环节）\n{lines}")
    if points:
        lines = "\n".join(f"- {p}" for p in points)
        user.append(f"【写作要点】\n{lines}")
    # 施工平面布置图 AI 解读（仅相关章节注入）
    if project.get("plan_drawing"):
        try:
            from core import plan_drawing as _pd
            pctx = _pd.context_for_writer(project.get("plan_drawing"), title, chapter_title, limit=1500)
            if pctx:
                user.append("【施工平面布置图AI解读要点】（用于施工部署、总平面布置、临时设施、临水临电、运输吊装、消防等小节；必须与已确认问答保持一致）\n" + pctx)
        except Exception:
            pass

    # 资源表要点（已编辑的设备/仪器/劳动力表，确保正文与表格一致）
    if any(k in title for k in ("资源", "机具", "机械设备", "设备表", "仪器", "劳动力", "施工机械", "试验和检测")):
        try:
            from core import tables as _tb
            briefs = []
            if any(k in title for k in ("资源", "机具", "机械设备", "设备表", "施工机械")):
                sp = _tb.get_table(project, "mech")
                names = [" ".join(str(x) for x in r[1:3]) for r in sp.get("rows", [])[:12]]
                briefs.append(f"主要施工设备表共{len(sp.get('rows', []))}行，前12项：" + "、".join(names))
            if any(k in title for k in ("资源", "仪器", "试验和检测", "试验检测")):
                sp = _tb.get_table(project, "instruments")
                names = [" ".join(str(x) for x in r[1:3]) for r in sp.get("rows", [])[:10]]
                briefs.append(f"试验和检测仪器设备表共{len(sp.get('rows', []))}行，前10项：" + "、".join(names))
            if any(k in title for k in ("资源", "劳动力", "劳动力计划")):
                sp = _tb.get_table(project, "labor")
                names = [str(r[0]) for r in sp.get("rows", [])[:18]]
                briefs.append(f"劳动力计划表共{len(sp.get('rows', []))}行，工种包括：" + "、".join(names))
            if briefs:
                user.append("【本工程资源表配置（用户可编辑，正文须与表格保持一致，但不要逐行照抄表格）】\n" + "\n".join(briefs))
        except Exception:
            pass

    # 标准规范核验库：写编制依据、法律法规、标准规范、验收标准等小节时注入
    if any(k in title + chapter_title for k in ("编制依据", "法律", "法规", "标准", "规范", "依据", "验收")):
        try:
            from core import standards as _std
            user.append(_std.catalog_block(direction=project.get("industry_direction") or "",
                                           project_type=project.get("project_type") or project_type(project)))
        except Exception:
            pass

    # 案例知识库：按项目类型 + 章节/小节关键词检索已消化案例的可复用要点（越用越准）
    try:
        from core import case_db as _case_db
        _cctx = ""
        if hasattr(_case_db, "context_for_section"):
            _cctx = _case_db.context_for_section(
                project.get("project_type") or project_type(project), title, chapter_title, limit=6)
        if _cctx:
            user.append("【案例知识库可复用要点（经验要点）】（来自平台已消化案例库，请结合本工程实际借鉴写法与检查要点，不得照抄其他项目名称，不得编造数据）\n" + _cctx)
        else:
            _cpts = _case_db.points_for_section(
                project.get("project_type") or project_type(project), title, chapter_title, limit=5)
            if _cpts:
                user.append("【案例知识库可复用要点】（来自平台已消化案例，请结合本工程实际借鉴写法与检查要点，不得照抄其他项目名称，不得编造数据）\n"
                            + "\n".join(f"- {x}" for x in _cpts))
    except Exception:
        pass
    extra = []
    if "表" in title:
        extra.append("本节如涉及表格，正文只需说明配备原则、数量与管理要求，表格由平台自动插入，不要自行绘制表格。")
    if "横道图" in title or "进度网络图" in title:
        extra.append("本节正文说明进度计划编制原则、关键线路与保证措施，横道图/进度表由平台自动插入，不要自行绘制表格。")
    dark = bool(project.get("is_dark", True))
    if dark:
        tail = "【输出要求】直接输出本节正文，使用“（1）”“（2）”分条，分段分层清晰；不要输出标题；不要使用Markdown；不要出现任何企业名称、品牌、人员姓名或空格。"
    else:
        tail = "【输出要求】直接输出本节正文，使用“（1）”“（2）”分条，分段分层清晰；不要输出标题；不要使用Markdown；本项目为明标，可按通用技术标规范表述（不编造具体企业名称与人员姓名）。"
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
    """不调用大模型时的离线草稿（当前界面在未配置接口时不会调用）。"""
    title = unit.get("title", "")
    chapter_title = chapter.get("title", "")
    points = unit.get("points") or []
    hint = unit.get("hint") or []
    lead = f"{title}是{chapter_title}的重要内容。"
    lead += f"本工程{project.get('scale', '').split('；')[0]}，计划工期{project.get('duration', '')}，质量目标为{project.get('quality', '')}。"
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
    "修复工程", "土地平整", "灌溉", "田间道路", "组塔", "架线", "接地",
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
    """判断小节模型档位：core=主模型（质量优先），fast=轻量模型（通用管理类）。"""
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


def _chat_with_usage(model: str, msgs: list, cfg: dict, usage: dict, max_tokens: int = None,
                     timeout: int = None) -> str:
    """调用 chat 并兼容不支持 usage_out 的旧 mock/封装。"""
    kwargs = dict(temperature=float(cfg.get("temperature", 0.6)),
                  max_tokens=int(max_tokens or cfg.get("max_tokens", 8192)))
    if timeout:
        kwargs["timeout"] = timeout
    try:
        return chat(cfg["base_url"], cfg["api_key"], model, msgs, usage_out=usage, **kwargs)
    except TypeError as e:
        if "usage_out" in str(e) or "timeout" in str(e):
            kwargs.pop("usage_out", None)
            kwargs.pop("timeout", None)
            return chat(cfg["base_url"], cfg["api_key"], model, msgs, **kwargs)
        raise


def generate_section(project: dict, chapter: dict, unit: dict, cfg: dict = None) -> tuple:
    """生成单个小节正文。返回 (text, source)，source 恒为 {"llm"}。

    未配置接口（接口地址 / 模型名称 / 接口密钥任一缺失）时直接抛出异常，不再回退离线草稿。
    支持单 Key 模型分层：通用章节走轻量模型；轻量模型调用失败时自动降级主模型。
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
    target_chars = max(800, min(int(unit.get("chars") or 1800), 6000))
    out_tokens = max(1400, min(8192, int(target_chars * 1.7) + 600))
    try:
        text = _chat_with_usage(req_model, msgs, cfg, usage, max_tokens=out_tokens)
        return _finish(text, req_model, used_tier, False, "", usage)
    except Exception as e:
        if req_model != main_model:
            usage_main = {}
            text = _chat_with_usage(main_model, msgs, cfg, usage_main, max_tokens=out_tokens)
            return _finish(text, main_model, "core", True, str(e)[:200], usage_main)
        raise


def condense_section_text(project: dict, chapter: dict, unit: dict, old_text: str,
                          target_chars: int, cfg: dict = None) -> str:
    """导出页数超限时，把单节正文压缩改写为目标字数（不修改会话/缓存原文）。"""
    cfg = cfg or {}
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        return old_text
    target = max(400, int(target_chars))
    dark = bool(project.get("is_dark", True))
    prompt = (f"请将下面技术标小节正文压缩改写为约{target}字（不超过{int(target * 1.08)}字），"
              "必须保留原有全部关键信息：项目/单体名称、工程量、设计参数、工艺步骤、质量安全措施、验收要求、分条编号；"
              "删去重复表述和空泛套话，保持专业书面语、层次清晰。不得输出标题、说明或Markdown，只输出压缩后的正文。"
              + ("暗标要求：不得出现空格、企业名称、人员姓名，全部中文标点。" if dark else ""))
    msgs = [{"role": "system", "content": "你是资深技术标编辑，擅长在不丢失关键数据与措施的前提下压缩篇幅。"},
            {"role": "user", "content": prompt + "\n\n【原正文】\n" + (old_text or "")[:16000]}]
    model, _ = choose_model(cfg, "fast" if not dark or cfg.get("tier_enabled") else "core")
    # 压缩属于保真改写，优先用主模型确保质量
    model = (cfg.get("model") or "").strip()
    text = _chat_with_usage(model, msgs, cfg, {}, max_tokens=max(1200, min(6000, int(target * 1.6) + 400)),
                            timeout=240)
    return clean_text(text, drop_title=f"{unit.get('num', '')}{unit.get('title', '')}", dark=dark)


def auto_chapter_directions(project: dict, chapter: dict, cfg: dict = None, boq: dict = None) -> str:
    """调用大模型为某一章节生成针对本项目的写作方向（人工可再编辑）。"""
    cfg = cfg or {}
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("未配置大模型接口，不能自动生成写作方向")
    try:
        from core import analysis as _an
        ov = _an.build_overview(project, boq or project.get("boq")).get("text", "")
    except Exception:
        ov = overview_text(project)
    criteria = _criteria_text(chapter, project)
    units = chapter.get("units") or []
    unit_titles = "；".join(f"{u.get('num','')}{u.get('title','')}" for u in units[:20])
    _case_ctx = ""
    try:
        from core import case_db as _case_db
        _cp = _case_db.points_for_chapter(project.get("project_type") or project_type(project),
                                          str(chapter.get("title", "")), limit=4)
        if _cp:
            _case_ctx = "\n\n【案例知识库可借鉴写法】\n" + "\n".join(f"- {x}" for x in _cp)
    except Exception:
        pass
    _extra_ctx = ""
    try:
        from core import hazard_agent as _ha
        _hz = _ha.effective_hazards(project)
        if _hz and any(k in str(chapter.get("title", "")) for k in ("部署", "平面", "安全", "施工方法", "施工方案", "技术措施")):
            _extra_ctx += "\n\n【本工程危大/超危大识别】\n" + "\n".join(
                f"- {h.get('level')}｜{h.get('name')}｜{h.get('part')}" for h in _hz[:15])
    except Exception:
        pass
    if project.get("plan_drawing"):
        try:
            from core import plan_drawing as _pd
            _pctx = _pd.context_for_writer(project.get("plan_drawing"), str(chapter.get("title", "")), str(chapter.get("title", "")), limit=800)
            if _pctx:
                _extra_ctx += "\n\n【施工平面图AI解读】\n" + _pctx
        except Exception:
            pass
    _dir_txt = industry_direction(project)
    _dir_line = f"【技术标行业方向】{_dir_txt}（写作方向必须围绕该行业，不得套用房建或其他行业做法）\n" if _dir_txt else ""
    prompt = (f"你是技术标评审专家。请结合以下项目资料、评分标准和本章小节，梳理本章的针对性写作方向（即评委关注点、必须结合本工程写的内容、容易失分的点）。\n"
              f"【项目综合概况】\n{ov[:3000]}\n{_dir_line}【本章】{chapter.get('no')}{chapter.get('title')}（{chapter.get('score')}分，{chapter.get('pages')}页）\n{criteria}\n"
              f"【本章小节】{unit_titles}{_case_ctx}{_extra_ctx}\n\n要求：用“1. ……”“2. ……”列出6～10条，每条一句话、具体可执行，紧扣本工程单体、专业、工程量、特殊工艺、危大工程或项目类型；不要空话，不要Markdown，不要输出标题。")
    msgs = [{"role": "system", "content": "你是具有20年评标经验的技术标专家，擅长把项目特点转化为章节写作指令。"},
            {"role": "user", "content": prompt}]
    model, _ = choose_model(cfg, "fast")
    text = _chat_with_usage(model, msgs, cfg, {}, max_tokens=1200, timeout=120)
    return clean_text(text, dark=False).strip()


def estimate_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))
