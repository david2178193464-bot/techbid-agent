# -*- coding: utf-8 -*-
"""v1.16 资料查阅 / 杂项助手 + 平台使用建议。"""
import re

from core import standards

PLATFORM_TIPS = [
    {"title": "先图纸、后目录、再正文", "detail": "先把招标文件、工程量清单、施工图（PDF/DWG/DXF 或 CAD 文字包 ZIP）上传完整，查看③图纸分析里的“图纸总概况”和 AI 六段提炼；再到④目录与页数定稿。", "why": "图纸参数会进入工程概况、施工方法、危大工程和平面布置等写作提示词，顺序反了容易返工。"},
    {"title": "平面图是技术标的“加分骨架”", "detail": "在⑤资源与进度上传施工总平面布置图，先让 AI 识别，再逐条回答它提出的问题（塔吊位置、出入口、临设、道路、临水临电等），然后重新解读。", "why": "AI 提问不是找麻烦，而是把图上看不清或缺失的现场条件问清楚；回答后再写，施工部署和平面布置章节会明显更贴合项目。"},
    {"title": "目录先“完成修改”再写正文", "detail": "④目录与页数里的章、节、页数、本节方向都可以直接改；增删改后必须点击“完成修改”，未提交时系统会暂停正文生成。", "why": "防止目录变了、正文还是旧编号，导致返工和重复花钱。"},
    {"title": "资源表先改好再导出", "detail": "⑤资源与进度中的设备表、仪器表、劳动力表、目标表支持直接增删行、改型号数量；导出 Word 自动采用你保存后的表格。", "why": "表格太少显得单薄，评委也看配置是否合理；但不要只凑行数，设备型号和数量要能对应施工方案。"},
    {"title": "标准规范编号别凭记忆写", "detail": "写作时会自动注入平台核验过的规范库；生成后到⑦审标与导出点击“核验标准规范引用”，对“需修正/未收录”的条目按工标网链接人工复核。", "why": "像 SL/T 631.1-2025（不是 SL 631.1）、JTG/T F20-2015 这类编号/名称极易写错，评标专家很敏感。"},
    {"title": "危大工程先预控、再 AI 复核", "detail": "③图纸分析下方有“危大工程识别小 Agent”，规则初筛会列出预控项和待核实问题；点击 AI 复核后，结果会保存到清单、危大表和正文。", "why": "图纸没写层高/深度时不能假装知道，先列预控项并提问，施工前再按专项方案确认，既不漏项也不乱编。"},
    {"title": "案例库当成自己的经验库", "detail": "在⑧案例知识库上传自己整理的中标技术标/招标文件，点击 AI 消化；写正文时会按项目类型和章节关键词自动引用“可复用要点/高分写法”。", "why": "上传越多，相似项目的写法越准；注意先脱敏，且不要照抄其他项目名称和数据。"},
    {"title": "异常中断不要慌，缓存一般还在", "detail": "生成或导出失败时系统保留断点缓存；先看页面提示修复问题再继续，7天清理只清分节断点，不会清空案例库。", "why": "避免误以为要全部重跑，浪费时间和接口费用。"},
]


def _find_standard_in_query(q: str):
    cat = standards.load_catalog()
    rows = []
    seen = set()
    compact = re.sub(r"\s+", "", q)
    for st in cat.get("standards", []):
        code_key = re.sub(r"\s+", "", st["code"]).upper()
        title_key = re.sub(r"\s+", "", st.get("title", ""))
        if code_key in compact.upper() or (title_key and title_key in compact) or any(re.sub(r"\s+", "", a).upper() in compact.upper() for a in st.get("alias", [])):
            if st["code"] not in seen:
                seen.add(st["code"])
                rows.append(st)
    return rows


def run_helper(query: str, cfg: dict = None, mode: str = "资料查阅") -> str:
    """资料查阅/规范查询/文字杂项助手。"""
    q = str(query or "").strip()
    if not q:
        return "请输入要查询或处理的问题。"
    cfg = cfg or {}
    # 规范/标准查询优先查本地核验库（权威、快速），再决定是否调用大模型补充解释
    if mode == "规范标准查询" or re.search(r"(GB|JGJ|CJJ|SL|JTG|规范|标准|图集|编号)", q, re.I):
        hits = _find_standard_in_query(q)
        if hits:
            lines = ["平台核验目录查询结果："]
            for st in hits[:8]:
                lines.append(f"《{st.get('title','')}》{st.get('code','')}（{st.get('status','现行')}；{st.get('dept','')}）")
                if st.get("note"):
                    lines.append(f"  备注：{st['note']}")
                lines.append("  工标网复核：" + standards.CSRES_SEARCH + __import__("urllib.parse").parse.quote(st.get("code", "")))
            lines.append("以上编号来自平台核验目录；正式引用前可点击工标网链接复核现行状态。")
            return "\n".join(lines)
        code_m = re.search(r"(?:GB|JGJ|CJJ|SL|JTG)(?:/[A-Z]+)?\s*[A-Z]?\d[\d.]*\s*[-—–]\s*\d{4}", q, re.I)
        if code_m and mode == "规范标准查询":
            code = standards.norm_code(code_m.group(0))
            try:
                res = standards.lookup_csres(code)
                if res:
                    return "工标网在线查询结果：\n" + "\n".join(
                        f"{r.get('编号','')}｜{r.get('名称','')}｜{r.get('状态','')}｜实施日期：{r.get('实施日期','')}" for r in res[:8])
                return f"工标网未查询到 {code} 的匹配记录，请核对编号是否正确（注意 /T、/Z 和年份）。"
            except Exception as e:
                return f"当前运行环境暂时无法访问工标网（{e}），且本地核验目录未收录 {code}。请稍后重试，或直接打开 http://f.csres.com/ 手工查询。"
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        return "请先在左侧配置大模型接口（API Key、Base URL、模型名称），资料助手才能回答非规范库问题。"
    from core.llm import chat
    extra = ""
    if mode == "规范标准查询" or any(k in q for k in ("规范", "标准", "编号", "图集")):
        extra += "\n\n" + standards.catalog_block()
    if any(k in q for k in ("危大", "超危大", "重大隐患", "37号令", "31号文", "63号")):
        try:
            from core import hazard_agent as _ha
            extra += "\n\n【危大规则摘要】\n" + _ha.rules_brief() + "\n\n【2024版重大事故隐患分类】\n" + _ha.major_hazards_brief()
        except Exception:
            pass
    sys = ("你是技术标编制平台的资料查阅与杂项助手，服务对象是技术标编制新手。"
           "要求：先给结论，再给简洁步骤或要点；解释专业术语要通俗；涉及法律法规/标准必须使用准确名称和编号，不确定就明确说明并建议到工标网核验；"
           "不得编造项目数据、企业名称或人员姓名；只输出中文文本（可用短标题和分条，不要Markdown表格）。")
    msgs = [{"role": "system", "content": sys},
            {"role": "user", "content": f"任务类型：{mode}\n用户问题：{q}{extra}"}]
    return chat(cfg["base_url"], cfg["api_key"], cfg.get("fast_model") or cfg["model"], msgs,
                temperature=min(0.4, float(cfg.get("temperature", 0.1))), max_tokens=1800, timeout=120).strip()
