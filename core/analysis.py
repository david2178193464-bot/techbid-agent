# -*- coding: utf-8 -*-
"""项目综合研判：工程概况（图纸+招标文件+清单）、危大/超危大工程、非常规工艺识别。"""
import re

from core import boq as boq_mod


def _corpus(project: dict, boq: dict = None) -> str:
    p = project or {}
    parts = [str(p.get(k, "") or "") for k in ("name", "category", "scale", "scope", "location",
                                                "duration", "quality", "project_background")]
    dr = p.get("drawings") or {}
    if dr:
        parts += [str(dr.get("summary", "")), str(dr.get("notes_excerpt", ""))]
        parts += [f"{x.get('k','')}{x.get('v','')}" for x in dr.get("params", [])]
        parts += [str(x) for x in dr.get("keywords", [])]
        parts += [f"{s.get('name','')} {s.get('discipline','')}" for s in dr.get("sheets", [])[:120]]
    b = boq or p.get("boq") or {}
    if b:
        for it in (b.get("items") or [])[:800]:
            parts.append(str(it.get("name", "")))
        for it in (b.get("top_items") or [])[:120]:
            parts.append(str(it.get("name", "")))
        for u in (b.get("units") or []):
            for d in (u.get("divisions") or []):
                parts.append(d.get("name", ""))
                parts += d.get("subitems", [])[:30]
    return "\n".join(parts)


def _num_after(text: str, keys, unit_pat=r"(?:m|米)") -> float:
    if not text:
        return 0.0
    for k in keys:
        m = re.search(k + r"[^\d\n]{0,8}(\d+(?:\.\d+)?)\s*" + unit_pat, text, re.I)
        if m:
            try:
                return float(m.group(1))
            except Exception:
                pass
    return 0.0


# 常用非常规/特殊工艺词典：名称、识别关键词、所属专业
SPECIAL_PROCESS_RULES = [
    ("减隔震（阻尼器）安装", ["阻尼器", "减隔震", "隔震支座", "屈曲约束支撑"], "结构"),
    ("装配式结构构件安装", ["装配式混凝土", "预制外墙板", "预制叠合板", "预制楼梯", "预制柱", "预制梁", "PC构件"], "结构"),
    ("装配式加气混凝土复合保温外墙板", ["复合保温外墙板", "加气混凝土外墙板", "保温外墙板"], "建筑"),
    ("低温热水地面辐射供暖（地暖）", ["地暖", "地面辐射供暖", "低温热水供暖"], "暖通"),
    ("太阳能及热泵热水系统", ["太阳能", "空气源热泵", "热泵热水", "太阳能集热"], "给排水"),
    ("机电抗震支吊架安装", ["抗震支架", "抗震支吊架", "成品支吊架"], "机电"),
    ("电梯安装配合", ["电梯工程", "乘客电梯", "无障碍电梯", "电梯安装"], "电梯"),
    ("BIM技术应用", ["BIM", "建筑信息模型", "管线综合"], "综合"),
    ("钢结构/网架安装", ["钢结构", "网架", "索膜", "钢屋架", "钢梁", "钢柱"], "结构"),
    ("建筑幕墙安装", ["玻璃幕墙", "石材幕墙", "铝板幕墙", "幕墙安装", "幕墙工程"], "装饰"),
    ("深基坑支护与地下水控制", ["深基坑", "基坑支护", "地下连续墙", "排桩", "降水井", "抗浮锚杆"], "地基"),
    ("高大模板支撑体系", ["高支模", "高大模板", "大跨度梁", "大截面梁"], "结构"),
    ("大体积混凝土施工", ["大体积混凝土", "筏板基础", "承台大体积"], "结构"),
    ("人防工程", ["人防", "防空地下室", "防爆波"], "结构"),
    ("海绵城市及雨水回收利用", ["海绵城市", "雨水回收", "雨水调蓄", "中水回用", "绿化灌溉"], "给排水"),
    ("光伏/充电桩安装", ["光伏", "太阳能光伏", "充电桩", "充电设施"], "电气"),
    ("顶管/暗挖施工", ["顶管", "暗挖", "盾构", "矿山法"], "市政"),
    ("HDPE膜防渗与封场", ["HDPE膜", "土工膜", "防渗", "封场", "阻隔层"], "环境"),
    ("危废渣清挖与转运", ["危废渣", "危险废物", "清挖", "清运", "废物转运"], "环境"),
    ("污染土壤异位修复", ["污染土壤", "异位修复", "化学氧化", "稳定化", "热脱附", "土壤修复"], "环境"),
    ("地下水抽出处理", ["地下水抽出", "抽出处理", "抽水井", "抽排井", "水动力控制", "回灌井"], "环境"),
    ("渗滤液/污水处理系统", ["渗滤液", "污水处理", "加药", "混凝沉淀", "压滤", "污泥脱水"], "环境"),
    ("高支模/大跨结构", ["大跨度", "大跨", "体育馆", "报告厅", "屋盖"], "结构"),
    ("特殊防水工程", ["外墙防水", "种植屋面", "地下防水", "泳池防水", "蓄水试验"], "建筑"),
]


def detect_special_processes(project: dict, boq: dict = None) -> list:
    """识别非常规工艺/特殊做法，供工程概况、章节增补与写作提示使用。"""
    text = _corpus(project, boq)
    outline_titles = " ".join(str(ch.get("title", "")) + " " + " ".join(
        (x.get("title", "") if isinstance(x, dict) else str(x)) for x in ch.get("children", [])
    ) for ch in (project.get("outline") or []))
    out = []
    for name, kws, disc in SPECIAL_PROCESS_RULES:
        hit = [k for k in kws if k and k in text]
        if not hit:
            continue
        covered = any((k in outline_titles) for k in kws)
        out.append({"name": name, "keywords": hit[:6], "discipline": disc, "covered": covered})
    return out


def _hazard_item(name, level, part, trigger, control, basis="住建部令第37号、建办质〔2018〕31号",
                 confidence="规则识别", evidence="", questions=None, category=""):
    return {"name": name, "level": level, "part": part or "全场/相关单体",
            "trigger": trigger, "control": control, "basis": basis,
            "confidence": confidence, "evidence": evidence,
            "questions": list(questions or []), "category": category or ""}


def detect_hazards(project: dict, boq: dict = None) -> list:
    """按住建部令第37号及建办质〔2018〕31号识别危大/超危大工程。

    图纸/清单未给出具体深度、高度时，按常见分部分项给出预控项并注明“施工前复核”，
    具体阈值以专项施工方案及属地补充规定为准。
    """
    p = project or {}
    text = _corpus(p, boq)
    mtype = boq_mod.detect_project_type(p)
    dr = p.get("drawings") or {}
    params_text = "\n".join(f"{x.get('k','')}：{x.get('v','')}" for x in dr.get("params", []))
    all_text = text + "\n" + params_text

    depth = _num_after(all_text, ["开挖深度", "基坑深度", "槽深", "沟槽深度", "埋深"])
    building_height = _num_after(all_text, ["建筑高度", "结构高度", "檐高"])
    support_height = _num_after(all_text, ["支撑高度", "搭设高度", "模板支架高度", "支架高度"])
    floor_height = _num_after(all_text, ["层高", "标准层层高"])
    span = _num_after(all_text, ["跨度", "跨径", "梁跨"])
    if support_height <= 0 and floor_height >= 5:
        support_height = floor_height
    # 建筑高度也常出现在 scale 中
    if not building_height:
        m = re.search(r"(?:建筑高度|檐高|结构高度)[^\d]{0,6}(\d+(?:\.\d+)?)\s*(?:米|m)", str(p.get("scale", "")), re.I)
        if m:
            building_height = float(m.group(1))
    units = boq_mod._parse_scale_units(p)
    part_default = "、".join(units) if units else "全场"

    rows = []

    def has(*kws):
        return any(k in all_text for k in kws)

    # 1 基坑工程
    if mtype in ("building", "epc", "environmental", "power", "other"):
        if depth >= 5 or has("深基坑"):
            rows.append(_hazard_item("深基坑工程（土方开挖、支护、降水）", "超危大工程", part_default,
                                     f"开挖深度≥5m" + (f"（当前识别约{depth:g}m）" if depth else "（深度需按图复核）"),
                                     "编制专项施工方案并组织不少于5名专家论证；实施基坑监测、支护验收与应急抢险预案"))
        elif depth >= 3 or has("基坑", "地下室", "基槽", "筏板", "桩基", "抗浮"):
            rows.append(_hazard_item("基坑（槽）工程（土方开挖、支护、降水）", "危大工程", part_default,
                                     "开挖深度≥3m，或未达3m但地质/周边环境复杂" + (f"（当前识别约{depth:g}m）" if depth else ""),
                                     "编制专项施工方案，经施工单位技术负责人审核、总监理工程师审查后实施；做好临边防护、排水与监测"))
    # 2 模板工程及支撑体系（仅在达到或可能达到阈值时列入）
    if mtype in ("building", "epc", "other"):
        if support_height >= 8 or span >= 18 or has("高支模", "高大模板"):
            rows.append(_hazard_item("混凝土模板支撑工程", "超危大工程", part_default,
                                     f"搭设高度≥8m或跨度≥18m或总荷载≥15kN/m²" + (f"（识别高度约{support_height:g}m/跨度约{span:g}m）" if support_height or span else ""),
                                     "编制专项施工方案并专家论证；支撑架搭设完成验收合格后方可浇筑；浇筑期间专人监测巡查"))
        elif support_height >= 5 or span >= 10:
            rows.append(_hazard_item("混凝土模板支撑工程", "危大工程", part_default,
                                     "搭设高度≥5m，或跨度≥10m，或总荷载≥10kN/m²" + (f"（识别高度约{support_height:g}m/跨度约{span:g}m）" if support_height or span else ""),
                                     "编制专项施工方案并交底；按方案搭设、验收；控制材料质量与混凝土浇筑顺序"))
    # 3 起重吊装及起重机械安装拆卸（以施工机械/构件吊装为准）
    _lift_kws = ("塔吊", "塔式起重机", "施工升降机", "物料提升机", "施工电梯", "起重吊装", "汽车吊", "履带吊", "构件吊装", "钢结构")
    if has(*_lift_kws) or has("预制外墙板", "预制叠合板", "预制楼梯", "PC构件"):
        rows.append(_hazard_item("起重吊装及起重机械安装拆卸工程", "危大工程", part_default,
                                 "采用起重机械安装/拆卸或吊装；非常规起重设备单件起吊重量≥10kN",
                                 "编制专项施工方案；核验机械备案、安拆单位资质与人员证件；设置警戒区、试吊与旁站；塔吊防碰撞专项措施"))
        if has("钢结构") and span >= 36:
            rows.append(_hazard_item("钢结构安装工程", "超危大工程", part_default,
                                     "跨度≥36m（当前识别约%g m）" % span,
                                     "编制专项施工方案并组织专家论证；吊装工况验算、临时支撑与缆风绳验算；验收后进入下道工序"))
    # 4 脚手架工程
    _scaffold_special = ("附着式升降脚手架", "爬架", "悬挑", "吊篮", "卸料平台", "操作平台")
    if building_height >= 50 or has("附着式升降脚手架", "爬架"):
        rows.append(_hazard_item("脚手架工程", "超危大工程", part_default,
                                 "落地式钢管脚手架高度≥50m或提升高度≥150m的附着式升降脚手架" + (f"（建筑高度约{building_height:g}m）" if building_height else ""),
                                 "专项方案专家论证；分段验收挂牌；连墙件、剪刀撑、卸荷与防坠装置重点检查"))
    elif building_height >= 24 or has(*_scaffold_special):
        rows.append(_hazard_item("脚手架及高处作业工程", "危大工程", part_default,
                                 "落地式脚手架≥24m，或悬挑式/附着式/高处作业吊篮/卸料平台" + (f"（建筑高度约{building_height:g}m）" if building_height else ""),
                                 "编制专项施工方案；架体分段验收；悬挑梁锚固与斜拉验算；吊篮安全锁标定及安全绳设置"))
    # 5 拆除工程（排除“拆除模板”等普通措辞）
    if re.search(r"拆除(?:工程|施工|原|既有)|破除|既有建筑.*拆除|拆除.*(?:建筑物|构筑物|障碍)", all_text):
        rows.append(_hazard_item("拆除工程", "危大工程", part_default,
                                 "可能影响行人、交通、电力或周边建（构）筑物安全的拆除作业",
                                 "编制专项施工方案；先支后拆、先非承重后承重；设置围挡警戒、洒水降尘与旁站监护"))
    # 6 暗挖 / 顶管
    if has("暗挖", "顶管", "盾构", "矿山法"):
        rows.append(_hazard_item("暗挖/顶管工程", "超危大工程", part_default,
                                 "采用矿山法、盾构法、顶管法施工的隧道、洞室、管廊工程",
                                 "专项方案专家论证；专项施工监测（沉降、轴线、顶力）；始发/接收井支护与应急注浆预案"))
    # 7 幕墙（排除规范名称中的“建筑幕墙、门窗通用技术条件”）
    _curtain = bool(re.search(r"(?:玻璃|石材|铝板|金属)幕墙|幕墙(?:安装|施工|工程)", all_text))
    if _curtain:
        rows.append(_hazard_item("建筑幕墙安装工程", "超危大工程" if building_height >= 50 else "危大工程", part_default,
                                 "施工高度≥50m的幕墙安装属超危大工程" if building_height >= 50 else "建筑幕墙安装属危大工程",
                                 "编制专项施工方案；预埋件/后置埋件复核；高空作业吊篮与防坠措施；按检验批做淋水/气密性检测"))
    # 8 钢结构（非起重已包含则单列）
    if has("钢结构", "网架", "索膜") and (not span or span < 36):
        rows.append(_hazard_item("钢结构/网架安装工程", "危大工程", part_default,
                                 "钢结构、网架和索膜结构安装工程",
                                 "编制专项施工方案；吊装分段、临时支撑、焊缝检测与高强螺栓终拧检查"))
    # 9 人工挖孔桩
    if has("人工挖孔桩", "挖孔桩"):
        rows.append(_hazard_item("人工挖孔桩工程", "危大工程", part_default,
                                 "人工挖孔桩工程；开挖深度≥16m属超危大工程",
                                 "专项方案；孔内通风、有毒有害气体检测、护壁与提升设备检查；严禁盲目施救"))
    # 10 装配式混凝土预制构件安装（排除“装配式加气混凝土复合保温外墙板”等非结构构件误判）
    if has("预制外墙板", "预制叠合板", "预制楼梯", "预制柱", "预制梁", "PC构件", "装配式混凝土结构", "装配式混凝土建筑"):
        rows.append(_hazard_item("装配式混凝土预制构件安装工程", "危大工程", part_default,
                                 "装配式建筑混凝土预制构件安装工程",
                                 "专项施工方案；构件堆放、吊点、临时支撑与连接节点验收；吊装区域隔离"))
    # 11 市政沟槽 / farmland / power specifics
    if mtype == "municipal" or (depth >= 3 and has("沟槽", "管沟")):
        if depth >= 5:
            rows.append(_hazard_item("深沟槽开挖与支护工程", "超危大工程", part_default,
                                     "沟槽开挖深度≥5m" + (f"（当前识别约{depth:g}m）" if depth else "（深度按图复核）"),
                                     "专项方案专家论证；分层开挖、钢板桩/支护与降水；管线保护与监测"))
        else:
            rows.append(_hazard_item("沟槽开挖、支护及管道安装", "危大工程", part_default,
                                     "沟槽开挖深度≥3m，或未达3m但周边地下管线/道路复杂" + (f"（当前识别约{depth:g}m）" if depth else ""),
                                     "编制专项施工方案；探明地下管线；放坡/支护验算；临边防护、上下通道与有限空间审批"))
    if mtype == "farmland" or has("沟渠", "蓄水池", "泵站", "机井"):
        rows.append(_hazard_item("沟渠/蓄水池开挖与砌护工程", "危大工程" if depth >= 3 else "重点危险作业", part_default,
                                 "沟渠、蓄水池、泵站基坑开挖或临水作业",
                                 "编制专项方案或安全技术措施；放坡支护、临水临电防护；机械作业半径隔离"))
    if mtype == "power" or has("铁塔", "组塔", "架线", "跨越", "停电"):
        rows.append(_hazard_item("铁塔组立及架线跨越施工", "危大工程", part_default,
                                 "起重吊装、高处作业及跨越铁路/公路/电力线路施工",
                                 "专项施工方案；跨越架/封网验算；停电计划与双确认；高处作业防坠落与感应电防护"))
        if has("人工挖孔桩", "挖孔桩"):
            pass
    # 12 环境修复专项
    if mtype == "environmental":
        if has("危废渣", "污染土壤", "清挖", "清运"):
            rows.append(_hazard_item("危废渣/污染土清挖转运工程", "危大工程", part_default,
                                     "有毒有害渣土清挖、装车、转运及暂存，可能造成中毒、扬尘扩散及二次污染",
                                     "专项施工方案与污染防治方案；分区清挖、覆盖抑尘、车辆冲洗；人员防护、气体检测与应急物资"))
        if has("渗滤液", "污水处理", "加药", "有限空间"):
            rows.append(_hazard_item("有限空间及污水处理作业", "危大工程", part_default,
                                     "渗滤液池、集水井、管沟等有限空间及加药/污水设备安装作业",
                                     "有限空间作业审批；先通风、再检测、后作业；专人监护与应急救援三脚架；化学品防泄漏"))
        if has("边坡", "高边坡", "堆体", "坝体"):
            rows.append(_hazard_item("高边坡/堆体稳定与防护工程", "危大工程", part_default,
                                     "高边坡、堆体开挖或临边作业",
                                     "专项方案；分级放坡、截排水与位移监测；雨季巡查与应急撤离路线"))
    # 13 通用其他：有限空间/水下
    if has("有限空间", "检查井", "集水井", "污水井") and not any("有限空间" in r["name"] for r in rows):
        rows.append(_hazard_item("有限空间作业", "危大工程", part_default,
                                 "检查井、集水井、管沟等有限空间作业",
                                 "作业审批；通风、气体检测、专人监护；应急救援设备齐全"))
    if has("水下作业"):
        rows.append(_hazard_item("水下作业工程", "超危大工程", part_default, "水下作业工程",
                                 "专项方案专家论证；潜水作业资质与设备检验；水下监测与应急救生"))
    # 14 v1.16 危大/超危大“预控项”：房建/EPC 常见但参数尚未明确的危大类别也列入，并标注待复核问题，
    #    避免只识别出深基坑等少数几项；施工前由技术负责人按图纸/方案确认后确定危大或超危大等级。
    if mtype in ("building", "epc"):
        if not any("基坑" in r["name"] for r in rows):
            rows.append(_hazard_item(
                "基坑（槽）工程（预控）", "危大工程", part_default,
                "开挖深度≥3m，或<3m但地质条件、周边环境和地下管线复杂或影响毗邻建（构）筑物安全；开挖深度≥5m属超危大工程",
                "施工前复核基础埋深、地下室层数及周边管线；达危大标准编制专项施工方案，达超危大组织专家论证；落实支护、降水、临边防护与基坑监测",
                confidence="预控项（施工前复核）",
                questions=["基础/地下室开挖深度是否明确？", "基坑周边是否有既有建筑、道路或地下管线？"],
                category="基坑工程"))
        if not any("模板" in r["name"] for r in rows):
            rows.append(_hazard_item(
                "混凝土模板支撑工程（预控）", "危大工程", part_default,
                "搭设高度≥5m，或跨度≥10m，或总荷载设计值≥10kN/m²，或集中线荷载设计值≥15kN/m；达8m/18m/15kN/m²/20kN/m 升级超危大",
                "依据层高、梁板跨度及荷载施工前复核；编制专项施工方案并交底，按方案搭设、验收；浇筑时控制顺序并安排专人监测",
                confidence="预控项（施工前复核）",
                questions=["最大模板支撑高度、跨度、梁截面及施工总荷载是多少？", "是否存在高支模或工具式模板（滑模/爬模等）？"],
                category="模板工程及支撑体系"))
        if not any("起重" in r["name"] for r in rows):
            rows.append(_hazard_item(
                "起重机械安装拆卸及起重吊装工程（预控）", "危大工程", part_default,
                "塔式起重机、施工升降机、物料提升机等安装拆卸；采用起重机械进行安装或非常规起重单件起吊≥10kN；起重量≥300kN或搭设总高度/基础标高≥200m属超危大",
                "施工前按施工组织设计确认塔吊/施工升降机布置；核查安拆单位资质、设备备案及人员证件；编制专项方案，设置警戒区并旁站",
                confidence="预控项（施工前复核）",
                questions=["现场配置塔式起重机、施工升降机或其他起重机械吗？", "最大起重量、安装高度及是否群塔作业？"],
                category="起重吊装及安装拆卸工程"))
        if not any("脚手架" in r["name"] for r in rows):
            rows.append(_hazard_item(
                "脚手架工程（预控）", "危大工程", part_default,
                "落地式钢管脚手架≥24m；悬挑式脚手架、附着式升降脚手架、高处作业吊篮、卸料平台、操作平台、异型脚手架；落地式≥50m或悬挑架体分段≥20m或提升高度≥150m属超危大",
                "按建筑高度和外架形式编制专项施工方案；架体基础、连墙件、剪刀撑、卸荷及防坠装置验收；分段验收挂牌，定期检查",
                confidence="预控项（施工前复核）",
                questions=["外脚手架采用落地式、悬挑式还是附着式升降脚手架？", "建筑高度及是否设置卸料平台、高处作业吊篮？"],
                category="脚手架工程"))
        if not any("吊篮" in r["name"] for r in rows):
            rows.append(_hazard_item(
                "高处作业吊篮及卸料平台工程（预控）", "危大工程", part_default,
                "高处作业吊篮、悬挑式卸料平台或操作平台；悬挑式脚手架分段架体搭设高度≥20m属超危大",
                "编制专项施工方案；吊篮安全锁标定、安全绳独立悬挂；卸料平台搁置点/拉结点/支撑点连接可靠并限定荷载",
                confidence="预控项（施工前复核）",
                questions=["外墙装饰/幕墙是否使用高处作业吊篮？", "是否设置悬挑式卸料平台或操作平台？"],
                category="高处作业"))
        if not any("有限空间" in r["name"] for r in rows) and has("地下室", "集水坑", "消防水池", "检查井", "化粪池", "污水井", "管沟", "排水沟"):
            rows.append(_hazard_item(
                "有限空间作业", "危大工程", part_default,
                "地下室集水坑、消防水池、检查井、化粪池、管沟等有限空间作业，存在中毒窒息风险",
                "执行作业审批和“先通风、再检测、后作业”；设专人监护，配备气体检测、机械通风、呼吸防护及应急救援设备",
                confidence="预控项（施工前复核）",
                questions=["本项目哪些部位属于有限空间？是否委托专业队伍作业？"],
                category="有限空间"))
        try:
            _sp = detect_special_processes(p, boq)
        except Exception:
            _sp = []
        if _sp:
            rows.append(_hazard_item(
                "新技术、新工艺、新材料、新设备工程（预控）", "危大工程", part_default,
                "采用尚无国家、行业、地方技术标准的新技术、新工艺、新材料、新设备，或设计采用非常规工艺（如阻尼器、特殊防水/保温系统等）",
                "逐项核查是否具备国家标准/行业标准/地方标准或经过论证的企业标准；无标准的组织专家技术论证，编制专项施工方案及验收标准，首件样板引路",
                confidence="预控项（施工前复核）",
                evidence="识别到非常规工艺/特殊做法：" + "、".join(x["name"] for x in _sp[:8]),
                questions=["所列非常规工艺是否有现行国家/行业/地方标准？是否需组织专家论证？"],
                category="新技术新工艺"))
    # 去重（按名称）
    seen, out = set(), []
    for r in rows:
        if r["name"] in seen:
            continue
        seen.add(r["name"])
        r.setdefault("confidence", "规则识别")
        r.setdefault("evidence", "")
        r.setdefault("questions", [])
        r.setdefault("category", "")
        out.append(r)
    return out


def _norm_param_value(v: str) -> str:
    v = re.sub(r"\s+", "", str(v or "")).strip("：:；;，,。")
    for pre in ("抗震设防烈度为", "抗震设防烈度", "建筑高度为", "结构体系：", "结构体系:",
                "混凝土强度等级为", "钢筋级别", "管材均采用", "钢筋级别为"):
        if v.startswith(pre):
            v = v[len(pre):]
    return v.strip("：:；;，,。")


def _clean_design_params(raw_params: list, project: dict = None) -> list:
    """清洗图纸参数：去重、合并同键多值并标出冲突，过滤无意义/量纲错误项。"""
    from collections import Counter, OrderedDict
    p = project or {}
    groups = OrderedDict()
    for x in raw_params or []:
        k = str(x.get("k", "") or "").strip()
        v = _norm_param_value(x.get("v", ""))
        if not k or not v:
            continue
        if "提及" in k:
            continue
        # 过滤“防水层”这类无信息量的泛称，以及用重量冒充体积/方量的错误项
        if v in ("防水层", "管材", "金属管", "防水", "保温", "混凝土"):
            continue
        if ("体积" in k or "方量" in k) and re.search(r"吨|t$", v, re.I):
            continue
        if k == "抗震设防":
            m = re.search(r"(\d+(?:\.\d+)?)\s*度", v)
            if m:
                v = f"{m.group(1)}度"
        elif k == "建筑高度":
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m|米)", v, re.I)
            if m:
                v = f"{m.group(1)}m"
        elif k in ("混凝土强度等级", "混凝土等级"):
            m = re.search(r"(C\d{2,3})", v, re.I)
            if m:
                v = m.group(1).upper()
        # 只保留有明确数字/强度等级/结构体系等实质内容的参数
        if k not in ("结构形式", "管材", "钢筋级别", "管径规格") and not re.search(r"[A-Za-z0-9]", v):
            continue
        groups.setdefault(k, []).append(v)
    out = []
    for k, vals in groups.items():
        cnt = Counter(vals)
        # 出现次数相同时保留首次出现值，顺序稳定
        best = max(cnt.keys(), key=lambda z: (cnt[z], -vals.index(z)))
        if len(cnt) > 1:
            others = [z for z in cnt if z != best]
            if k == "抗震设防":
                out.append(f"{k}：{best}（图纸另有\u201c{'、'.join(others)}\u201d标注，需按结构设计总说明及图纸会审确认）")
            elif k == "建筑高度":
                out.append(f"{k}：{best}（图纸另有\u201c{'、'.join(others)}\u201d标注，需核对）")
            else:
                out.append(f"{k}：{best}（另有\u201c{'、'.join(others)}\u201d，需核对）")
        else:
            out.append(f"{k}：{best}")
    # 招标文件建设规模中的建筑高度与图纸参数不一致时，显式提醒核对
    scale = str(p.get("scale") or "")
    m = re.search(r"建筑高度[^\d]{0,4}(\d+(?:\.\d+)?)\s*(?:米|m)", scale)
    if m:
        sh = f"{m.group(1)}m"
        for i, row in enumerate(out):
            if row.startswith("建筑高度："):
                dv = row.split("：", 1)[1].split("（", 1)[0]
                if dv != sh and "招标信息" not in row and sh not in row:
                    out[i] = row + f"（招标文件建设规模为{sh}，需核对）"
    return out[:10]


def _drawing_brief(dr: dict) -> str:
    """生成不重复参数的精炼图纸概况。"""
    if not dr:
        return ""
    nf = len(dr.get("files") or [])
    ns = len(dr.get("sheets") or [])
    parts = []
    if nf or ns:
        parts.append(f"共{nf}个图纸文件、识别{ns}张图纸")
    disc_counts = dr.get("discipline_counts") or {}
    if disc_counts:
        parts.append("专业构成：" + "、".join(f"{k}{v}张" for k, v in sorted(disc_counts.items(), key=lambda x: -x[1])[:10]))
    kws = [str(k) for k in (dr.get("keywords") or []) if k]
    if kws:
        parts.append("图纸关键词：" + "、".join(kws[:14]))
    return "；".join(parts)


def build_overview(project: dict, boq: dict = None) -> dict:
    """把招标文件、图纸、清单、项目基本信息整合为分层工程概况。"""
    p = project or {}
    b = boq_mod.normalize_view(boq or p.get("boq") or {}, p)
    ptype = b.get("project_type") or boq_mod.detect_project_type(p)
    dr = p.get("drawings") or {}
    specials = detect_special_processes(p, b)
    hazards = detect_hazards(p, b)
    basic = []
    for label, key in (("项目名称", "name"), ("招标人", "owner"), ("建设地点", "location"),
                       ("计划工期", "duration"), ("质量标准", "quality"), ("承包范围", "scope"),
                       ("最高投标限价", "limit_price")):
        val = str(p.get(key) or "").strip()
        if val:
            basic.append((label, val))
    params = _clean_design_params(dr.get("params") or [], p)
    units = b.get("units") or []
    unit_desc = "；".join(f"{u['name']}（{len(u.get('divisions') or [])}个分部，{u.get('items', 0)}项清单）" for u in units[:8])
    disc_counts = dr.get("discipline_counts") or {}
    disc_txt = "、".join(f"{k}{v}张" for k, v in sorted(disc_counts.items(), key=lambda x: -x[1])[:10])
    drawing_brief = _drawing_brief(dr)
    overall = {
        "project_type": b.get("project_type_label") or boq_mod.TYPE_LABEL.get(ptype, ptype),
        "scale": str(p.get("scale") or ""),
        "units": unit_desc,
        "disciplines": disc_txt or "以招标文件及工程量清单为准",
        "design_params": params,
        "special_processes": [s["name"] for s in specials],
        "hazards_summary": [f"{h['level']}：{h['name']}" for h in hazards[:8]],
        "drawing_summary": drawing_brief,
    }
    specific = []
    for u in units:
        divs = []
        for d in u.get("divisions") or []:
            top = d.get("top_items") or []
            kq = "、".join(f"{t['name']}{t.get('qty', '')}{t.get('unit', '')}" for t in top[:4])
            divs.append({"name": d["name"], "items": d.get("items", 0),
                         "subitems": d.get("subitems") or [], "key_items": kq})
        specific.append({"unit": u["name"], "items": u.get("items", 0), "divisions": divs})
    lines = []
    lines.append("一、工程基本信息")
    for k, v in basic:
        lines.append(f"{k}：{v}")
    lines.append("\n二、总概况")
    lines.append(f"项目类型：{overall['project_type']}")
    lines.append(f"建设规模：{overall['scale']}")
    if unit_desc:
        lines.append(f"单体/单位工程组成：{unit_desc}")
    lines.append(f"专业构成：{overall['disciplines']}")
    if params:
        lines.append("主要设计参数：" + "；".join(params[:10]))
    if drawing_brief:
        lines.append("图纸概况：" + drawing_brief)
    if overall["special_processes"]:
        lines.append("非常规工艺及特殊做法：" + "、".join(overall["special_processes"]))
    lines.append("\n三、具体工程概况")
    for s in specific:
        lines.append(f"{s['unit']}：共{s['items']}项清单，涉及" + "、".join(d["name"] for d in s["divisions"]) + "。")
        for d in s["divisions"]:
            extra = "；主要工程量：" + d["key_items"] if d["key_items"] else ""
            lines.append(f"  - {d['name']}（{d['items']}项）：" + "、".join(d["subitems"][:6]) + extra)
    return {"basic": basic, "overall": overall, "specific": specific,
            "special_processes": specials, "hazards": hazards,
            "text": "\n".join(lines)}
