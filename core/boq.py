# -*- coding: utf-8 -*-
"""工程量清单分类与层级归并（依据 GB50300-2013 及非建筑工程专业划分）。

核心口径：
- 单位工程（单体）：具备独立施工条件并能形成独立使用功能的建筑物/构筑物，或标段内独立片区；
- 分部工程：按专业性质、工程部位划分（房建按 GB50300 附录 B/C，市政/农田/电力/环境修复按专业工程）；
- 分项工程/清单项：具体清单项目。
"""
import re
from collections import Counter, OrderedDict, defaultdict

# GB50300-2013 附录 B 分部工程顺序
GB_DIVISIONS = [
    "地基与基础", "主体结构", "建筑装饰装修", "建筑屋面",
    "建筑给水排水及供暖", "通风与空调", "建筑电气", "智能建筑",
    "建筑节能", "电梯", "建筑机电抗震支吊架", "室外设施", "室外环境", "措施项目", "其他项目",
]

# 按清单编码前 4 位归入 GB50300 分部
CODE_DIVISION = {
    "0101": "地基与基础", "0102": "地基与基础", "0103": "地基与基础",
    "0104": "主体结构", "0105": "主体结构", "0106": "主体结构", "0107": "主体结构",
    "0108": "建筑装饰装修", "0109": "建筑屋面", "0110": "建筑节能",
    "0111": "建筑装饰装修", "0112": "建筑装饰装修", "0113": "建筑装饰装修",
    "0114": "建筑装饰装修", "0115": "建筑装饰装修", "0116": "其他项目",
    "0117": "措施项目",
    "0301": "建筑给水排水及供暖", "0304": "建筑电气", "0305": "智能建筑",
    "0307": "通风与空调", "0308": "建筑给水排水及供暖", "0309": "建筑给水排水及供暖",
    "0310": "建筑给水排水及供暖", "0311": "智能建筑", "0312": "建筑节能",
    "0313": "措施项目",
}

# 专业工程名称 → 分部工程
SPECIALTY_DIVISION = {
    "给排水工程": "建筑给水排水及供暖", "采暖工程": "建筑给水排水及供暖",
    "消防水工程": "建筑给水排水及供暖", "电气工程": "建筑电气", "弱电工程": "智能建筑",
    "消防电工程": "建筑电气", "通风、防排烟工程": "通风与空调", "通风工程": "通风与空调",
    "电梯工程": "电梯", "抗震支架工程": "建筑机电抗震支吊架",
    "室外道路工程": "室外设施", "室外给排水雨水工程": "室外设施",
    "室外消防水工程": "室外设施", "室外采暖工程": "室外设施", "室强电工程": "室外设施",
    "景观路灯工程": "室外设施", "绿化工程": "室外环境", "绿化灌溉（中水）工程": "室外环境",
    "桩基工程": "地基与基础", "钢结构工程": "主体结构",
}

TYPE_LABEL = {
    "building": "房屋建筑工程", "municipal": "市政基础设施工程",
    "farmland": "高标准农田/土地整治工程", "power": "电力工程",
    "environmental": "环境修复/渣场治理工程", "epc": "工程总承包（EPC）",
    "other": "其他工程", "unknown": "待识别",
}


def detect_project_type(project: dict) -> str:
    """识别项目类型（用于清单分类、写作提示与资源表适配）。"""
    p = project or {}
    txt = " ".join(str(p.get(k, "") or "") for k in ("category", "name", "scope", "scale", "tables_profile"))
    if p.get("tables_profile") == "environmental":
        return "environmental"
    if "工程总承包" in txt or "EPC" in txt.upper():
        return "epc"
    if any(k in txt for k in ("危废", "渣场", "污染土壤", "地下水污染", "环境修复", "土壤修复", "生态修复")):
        return "environmental"
    if any(k in txt for k in ("高标准农田", "土地整治", "土地平整", "农田建设", "灌区")):
        return "farmland"
    if any(k in txt for k in ("送变电", "输变电", "变电站", "输电线路", "电力工程", "配电网", "光伏", "风电")):
        return "power"
    if any(k in txt for k in ("市政", "道路工程", "排水管网", "雨水管网", "污水管网", "给水管网",
                              "基础设施", "桥梁", "隧道", "综合管廊", "路灯", "园林绿化")):
        return "municipal"
    if any(k in txt for k in ("房屋建筑", "学生宿舍", "宿舍", "教学楼", "住宅", "厂房", "办公楼",
                              "医院", "学校", "公建", "建筑工程", "施工总承包")):
        return "building"
    return "other"


def _parse_scale_units(project: dict) -> list:
    """从工程规模文字中提取单体名称，如 215#、216#学生宿舍。"""
    txt = str((project or {}).get("scale", "") or "")
    # 215#、216#学生宿舍 / 1#楼、2#楼 / 综合楼、地下车库
    m = re.search(r"((?:\d+[#＃号]?(?:楼|栋)?[、，及和~～至-]?)+)\s*(学生宿舍|宿舍|住宅楼|住宅|厂房|车间|综合楼|教学楼|办公楼|实验楼|公寓|站房|池体)", txt)
    if m:
        nums = re.findall(r"(\d+[#＃号]?)", m.group(1))
        kind = m.group(2)
        if nums:
            return [f"{n.rstrip('号＃')}#{kind}" if not n.endswith("#") else f"{n}{kind}" for n in nums]
    units = re.findall(r"([\u4e00-\u9fa5A-Za-z0-9]{1,12}(?:学生宿舍|宿舍楼|住宅楼|综合楼|教学楼|办公楼|实验楼|厂房|车间|地下车库|\d+[#＃]楼))", txt)
    out = []
    for u in units:
        u = re.sub(r"^(?:新建|建设|包括|含|及)", "", u).strip()
        if 2 <= len(u) <= 18 and u not in out:
            out.append(u)
    return out[:12]


def _is_outdoor_unit(name: str) -> bool:
    """判断清单中的“单位工程”字段是否实为室外配套专业（应并入室外工程）。"""
    n = str(name or "").strip()
    if not n:
        return False
    if n in ("室外工程", "室外配套工程", "附属工程"):
        return True
    keys = ("景观", "外网", "室外", "绿化", "园林", "庭院", "围墙", "大门", "广场", "道路", "管网", "综合管网")
    # 单体名（含楼栋/宿舍）不能因为名称里有“景观”等误并入
    if re.search(r"(\d+[#＃]|号楼|栋|宿舍楼|综合楼|教学楼|厂房|车间|住宅楼)", n):
        return False
    return any(k in n for k in keys)


def _name_division(ptype: str, name: str, specialty: str = "") -> str:
    """按清单名称 + 专业名称判定分部工程。"""
    nm = name or ""
    sp = specialty or ""
    if "暂列金额" in sp or "暂估" in nm or "总承包服务费" in nm or "计日工" in nm:
        return "其他项目"
    if any(k in nm for k in ("脚手架", "垂直运输", "超高增加费", "大型机械进出场", "安全文明施工")):
        return "措施项目"

    if ptype in ("building", "epc"):
        if sp in SPECIALTY_DIVISION:
            return SPECIALTY_DIVISION[sp]
        if any(k in sp for k in ("绿化", "景观")) or any(k in nm for k in ("绿化", "景观", "室外环境")):
            return "室外环境"
        if any(k in sp for k in ("室外", "外网", "管网", "综合管网", "围墙", "大门", "广场", "庭院")) or any(
                k in nm for k in ("室外设施", "室外", "道路", "围墙", "大门", "广场", "庭院")):
            return "室外设施"
        # 建筑工程内部按分项名称进一步细分到 GB50300 分部（顺序体现部位优先）
        _nm_clean = re.sub(r"[（(].*?[）)]", "", nm)
        if any(k in _nm_clean for k in ("楼地面", "楼面", "地面")):
            return "建筑装饰装修"
        if any(k in _nm_clean for k in ("平整场地", "土方", "基坑", "支护", "降水", "桩", "地基", "褥垫层",
                                         "基础", "承台", "地梁", "换填", "边坡", "回填", "余方弃置", "垫层")):
            return "地基与基础"
        if any(k in _nm_clean for k in ("保温", "隔热", "节能")):
            return "建筑节能"
        if any(k in _nm_clean for k in ("抹灰", "涂料", "油漆", "面砖", "墙板", "吊顶", "地砖", "踢脚", "栏杆",
                                         "扶手", "装饰", "块料", "天棚", "墙面", "轻质墙板", "幕墙", "钢丝网",
                                         "网格布", "门窗", "窗帘", "门", "窗", "滴水线", "散水", "台阶",
                                         "手机托盘", "镜", "卫浴", "洁具", "台面", "外墙防水", "玻璃",
                                         "洗漱台", "晾衣杆", "置物", "纸巾", "毛巾")):
            return "建筑装饰装修"
        if any(k in _nm_clean for k in ("屋面", "排水板")):
            return "建筑屋面"
        if any(k in _nm_clean for k in ("钢筋", "混凝土", "模板", "砌体", "砌块", "钢结构", "钢柱", "钢梁",
                                         "预制构件", "楼板", "屋面板", "套筒", "剪力墙", "构造柱", "圈梁",
                                         "过梁", "楼梯", "实心楼板", "基础墙")):
            return "主体结构"
        if any(k in _nm_clean for k in ("防水", "卷材", "涂膜", "落水", "雨水管")):
            return "建筑屋面"
        if sp == "建筑工程":
            return "主体结构"
        return "其他项目"

    if ptype == "municipal":
        if any(k in sp + nm for k in ("雨水", "污水", "给水", "排水", "管道", "检查井", "沟槽", "顶管", "泵站", "涵洞", "管涵")):
            return "排水与管网工程"
        if any(k in sp + nm for k in ("道路", "沥青", "水泥稳定", "路缘石", "人行道", "路基", "路面", "基层", "面层")):
            return "道路工程"
        if any(k in sp + nm for k in ("路灯", "照明", "电缆", "配电", "箱变", "电力", "强电")):
            return "照明与电力工程"
        if any(k in sp + nm for k in ("交通", "标线", "标志", "信号", "护栏")):
            return "交通工程"
        if any(k in sp + nm for k in ("绿化", "种植", "园林", "景观")):
            return "绿化景观工程"
        if any(k in sp + nm for k in ("桥", "隧道", "隧道")):
            return "桥涵隧道工程"
        return "其他工程"

    if ptype == "farmland":
        if any(k in sp + nm for k in ("土地平整", "平整", "耕作层", "土壤改良", "深松", "土地复垦")):
            return "土地平整工程"
        if any(k in sp + nm for k in ("灌溉", "渠道", "管道", "泵站", "机井", "蓄水池", "排水沟", "渡槽", "涵管", "给水")):
            return "灌溉与排水工程"
        if any(k in sp + nm for k in ("道路", "田间路", "生产路", "机耕路", "桥涵", "错车道")):
            return "田间道路工程"
        if any(k in sp + nm for k in ("防护林", "植树", "种草", "草皮", "护坡", "生态", "农田防护", "水土保持")):
            return "农田防护与生态环境保持工程"
        if any(k in sp + nm for k in ("输配电", "电缆", "变压器", "电线", "电力")):
            return "输配电工程"
        return "其他工程"

    if ptype == "power":
        if any(k in sp + nm for k in ("基础", "土石方", "开挖", "浇筑", "垫层", "桩", "承台")):
            return "基础工程"
        if any(k in sp + nm for k in ("铁塔", "组塔", "塔材", "钢结构", "组立")):
            return "组塔工程"
        if any(k in sp + nm for k in ("架线", "导线", "地线", "绝缘子", "金具", "放线", "紧线", "光缆")):
            return "架线工程"
        if any(k in sp + nm for k in ("接地", "防雷", "降阻")):
            return "接地工程"
        if any(k in sp + nm for k in ("变电", "设备安装", "开关柜", "主变", "电气", "二次", "保护")):
            return "电气安装工程"
        if any(k in sp + nm for k in ("跨越", "封网", "停电", "带电")):
            return "跨越与停电配合工程"
        if any(k in sp + nm for k in ("土建", "建筑", "装饰", "给排水", "通风", "消防")):
            return "建筑工程"
        return "其他工程"

    if ptype == "environmental":
        if any(k in sp + nm for k in ("污水", "渗滤液", "处理站", "加药", "压滤", "污泥", "设备", "管道", "泵")):
            return "污水处理与渗滤液工程"
        if any(k in sp + nm for k in ("土壤", "异位", "化学氧化", "稳定化", "药剂", "修复", "筛分", "热脱附")):
            return "土壤修复工程"
        if any(k in sp + nm for k in ("地下水", "抽水井", "抽排井", "抽出", "水动力", "回灌")):
            return "地下水修复工程"
        if any(k in sp + nm for k in ("防渗", "HDPE", "膜", "覆盖", "封场", "阻隔", "帷幕", "止水")):
            return "防渗与封场工程"
        if any(k in sp + nm for k in ("监测", "检测", "采样", "观测井")):
            return "环境监测工程"
        if any(k in sp + nm for k in ("危废", "渣", "清挖", "清运", "开挖", "回填", "堆存", "土方")):
            return "土石方与危废清挖工程"
        if any(k in sp + nm for k in ("绿化", "道路", "围挡", "围墙", "附属", "临时")):
            return "附属配套工程"
        return "其他工程"

    # 其他类型：按专业名称尽量归并
    if any(k in sp + nm for k in ("道路", "沥青")):
        return "道路工程"
    if any(k in sp + nm for k in ("给排水", "雨水", "污水", "给水", "管道")):
        return "给排水工程"
    if any(k in sp + nm for k in ("电气", "照明", "电力")):
        return "电气工程"
    if any(k in sp + nm for k in ("建筑", "土建", "结构")):
        return "建筑工程"
    return sp or "其他工程"


def _division_order(ptype: str, division: str, idx: int = 999) -> tuple:
    if ptype in ("building", "epc") and division in GB_DIVISIONS:
        return (0, GB_DIVISIONS.index(division))
    orders = {
        "municipal": ["道路工程", "排水与管网工程", "桥涵隧道工程", "照明与电力工程", "交通工程", "绿化景观工程", "其他工程"],
        "farmland": ["土地平整工程", "灌溉与排水工程", "田间道路工程", "农田防护与生态环境保持工程", "输配电工程", "其他工程"],
        "power": ["基础工程", "组塔工程", "架线工程", "接地工程", "电气安装工程", "建筑工程", "跨越与停电配合工程", "其他工程"],
        "environmental": ["土石方与危废清挖工程", "防渗与封场工程", "土壤修复工程", "地下水修复工程", "污水处理与渗滤液工程", "环境监测工程", "附属配套工程", "其他工程"],
    }
    arr = orders.get(ptype, [])
    if division in arr:
        return (0, arr.index(division))
    return (1, idx)


def classify_item(it: dict, project: dict, ptype: str = None) -> dict:
    """为单条清单项标注 单位工程（单体）、分部工程。"""
    ptype = ptype or detect_project_type(project)
    specialty = str(it.get("specialty") or it.get("unit_project") or "").strip()
    name = str(it.get("name") or "").strip()
    single = str(it.get("single_project") or "").strip()
    if not single:
        # 兼容旧数据：若 unit_project 本身像单体名，则视为单体
        if re.search(r"(\d+[#＃]|号楼|栋|宿舍楼|综合楼|教学楼|厂房|车间)", specialty) and not any(
                k in specialty for k in ("工程", "分部")):
            single = specialty
        else:
            single = ""
    if not single:
        units = _parse_scale_units(project)
        if len(units) == 1:
            single = units[0]
        elif len(units) > 1:
            single = f"本标段（{len(units)}个单体）"
        else:
            single = "本标段"
    division = _name_division(ptype, name, specialty)
    if ptype in ("building", "epc") and specialty == "建筑工程":
        code = str(it.get("code") or "")
        # 编码可辅助判定，但名称规则优先，避免“模板/脚手架”等被误分
        if code[:4] in CODE_DIVISION and division == "其他项目":
            division = CODE_DIVISION[code[:4]]
    return {"unit_project": single, "specialty": specialty, "division": division,
            "name": name, "unit": it.get("unit") or "", "qty": it.get("qty"),
            "code": it.get("code") or ""}


def classify_boq(boq: dict, project: dict = None) -> dict:
    """对 parse_boq 结果做单位工程/分部工程归并，返回增强后的字典（原地补充新字段）。"""
    project = project or {}
    ptype = detect_project_type(project)
    out = dict(boq or {})
    out["project_type"] = ptype
    out["project_type_label"] = TYPE_LABEL.get(ptype, ptype)
    items = list(out.get("items") or [])

    if items:
        enriched = [classify_item(it, project, ptype) for it in items]
        if ptype in ("building", "epc"):
            # v1.16：按 GB50300-2013 附录 B/C，景观、外网/室外配套统一归入“室外工程”单位工程
            # （其下设“室外设施”“室外环境”两个分部工程），避免把专业分部误当成独立单位工程。
            for it in enriched:
                un = str(it.get("unit_project") or "")
                sp = str(it.get("specialty") or "")
                if _is_outdoor_unit(un) or _is_outdoor_unit(sp):
                    it["source_unit_project"] = un or sp
                    if sp and sp not in ("建筑工程",) and _is_outdoor_unit(sp):
                        it["specialty"] = sp
                    it["unit_project"] = "室外工程"
                    if it.get("division") not in ("室外设施", "室外环境", "措施项目", "其他项目"):
                        it["division"] = _name_division(ptype, it.get("name", ""), it.get("specialty", ""))
        out["items"] = enriched
        units = OrderedDict()
        div_index = {}
        for it in enriched:
            un = it["unit_project"]
            dv = it["division"]
            div_index.setdefault(dv, len(div_index))
            u = units.setdefault(un, {"name": un, "items": 0, "divisions": OrderedDict()})
            u["items"] += 1
            d = u["divisions"].setdefault(dv, {"name": dv, "items": 0, "top_items": [],
                                                "subitems": Counter(), "_agg": defaultdict(float)})
            d["items"] += 1
            if it["name"]:
                d["subitems"][it["name"]] += 1
            if it["qty"] is not None:
                d["_agg"][(it["name"], it["unit"])] += float(it["qty"] or 0)
        # 单位工程按首次出现顺序（通常与清单 1、2、3 单体顺序一致）
        units_list = []
        grouped_top = []
        for un, u in units.items():
            divs = []
            for dv, d in sorted(u["divisions"].items(), key=lambda kv: _division_order(ptype, kv[0], div_index.get(kv[0], 999))):
                agg = d.pop("_agg", {})
                tops = sorted([{"name": k[0], "unit": k[1], "qty": round(v, 2)}
                               for k, v in agg.items()], key=lambda x: -x["qty"])
                d["top_items"] = tops[:20]
                d["subitems"] = [k for k, _ in d["subitems"].most_common(12)]
                for t in tops:
                    grouped_top.append({"unit_project": un, "division": dv, "name": t["name"],
                                        "unit": t["unit"], "qty": t["qty"], "specialty": ""})
                divs.append(d)
            units_list.append({"name": un, "items": u["items"], "divisions": divs})
        # 建筑/EPC：单体（单位工程）在前，室外工程统一排在最后，便于阅读
        if ptype in ("building", "epc"):
            units_list.sort(key=lambda u: (1 if u["name"] == "室外工程" else 0,))
        # 给分组后的主要工程量回填专业名称（便于展示来源）
        spec_by_key = defaultdict(set)
        for it in enriched:
            spec_by_key[(it["unit_project"], it["division"], it["name"], it["unit"])].add(it["specialty"])
        for row in grouped_top:
            specs = spec_by_key.get((row["unit_project"], row["division"], row["name"], row["unit"]), set())
            row["specialty"] = "、".join(sorted(s for s in specs if s))[:40]
        out["units"] = units_list
        out["grouped_top_items"] = grouped_top[:400]
        out["division_count"] = sum(len(u["divisions"]) for u in units_list)
        out["unit_count"] = len(units_list)
        out["classification_note"] = _note_for(ptype)
        return out

    # 旧格式/无明细：只能按专业工程归并为分部，单位工程按项目类型给出合理层级
    up = list(out.get("unit_projects") or [])
    tops = list(out.get("top_items") or [])
    fallback_unit = _fallback_unit_name(project, ptype)
    div_map = {}
    div_order = []
    for row in up:
        nm = row.get("name", "")
        dv = _name_division(ptype, nm, nm)
        if dv not in div_map:
            div_map[dv] = {"name": dv, "items": 0, "top_items": [], "subitems": []}
            div_order.append(dv)
        div_map[dv]["items"] += int(row.get("items") or 0)
    grouped = []
    for row in tops:
        dv = _name_division(ptype, row.get("name", ""), row.get("unit_project", ""))
        if dv not in div_map:
            div_map[dv] = {"name": dv, "items": 0, "top_items": [], "subitems": []}
            div_order.append(dv)
        row2 = {"unit_project": fallback_unit, "division": dv, "name": row.get("name", ""),
                "unit": row.get("unit", ""), "qty": row.get("qty"), "specialty": row.get("unit_project", "")}
        div_map[dv]["top_items"].append(row2)
        grouped.append(row2)
    units_list = []
    if div_map:
        divs = []
        for idx, dv in enumerate(div_order):
            d = div_map[dv]
            d["top_items"] = sorted(d["top_items"], key=lambda x: -(x.get("qty") or 0))[:20]
            divs.append(d)
        divs.sort(key=lambda d: _division_order(ptype, d["name"], div_order.index(d["name"])))
        units_list.append({"name": fallback_unit, "items": int(out.get("item_count") or sum(d["items"] for d in divs)),
                           "divisions": divs})
    out["units"] = units_list
    out["grouped_top_items"] = grouped
    out["division_count"] = len(div_map)
    out["unit_count"] = len(units_list)
    out["classification_note"] = _note_for(ptype) + " 当前清单明细不足，单体未拆分，仅按专业工程归并为分部。"
    return out


def _fallback_unit_name(project: dict, ptype: str) -> str:
    if ptype == "environmental":
        return "渣场修复标段（按治理分区）"
    if ptype == "farmland":
        return "高标准农田标段（按片区）"
    if ptype == "power":
        return "电力工程标段（按线路/站区）"
    if ptype == "municipal":
        return "市政工程标段（按道路/片区）"
    units = _parse_scale_units(project)
    if len(units) == 1:
        return units[0]
    if len(units) > 1:
        return "本标段（含" + "、".join(units[:4]) + "）"
    return "本标段"


def _note_for(ptype: str) -> str:
    if ptype in ("building", "epc"):
        return ("分类口径：依据《建筑工程施工质量验收统一标准》GB50300-2013，单位工程为具备独立施工条件的单体（如215#、216#学生宿舍）；"
                "景观、外网等室外配套统一归入“室外工程”单位工程，其下设“室外设施”“室外环境”分部。其余分部工程按专业性质/工程部位划分"
                "（地基与基础、主体结构、建筑装饰装修、建筑屋面、建筑给水排水及供暖、通风与空调、建筑电气、智能建筑、建筑节能、电梯等），措施项目单列。")
    if ptype == "municipal":
        return "分类口径：单位工程按独立道路/片区/标段划分，分部工程按道路、排水与管网、桥涵隧道、照明与电力、交通、绿化景观等专业划分。"
    if ptype == "farmland":
        return "分类口径：单位工程按片区/标段划分，分部工程按土地平整、灌溉与排水、田间道路、农田防护与生态环境保持、输配电划分。"
    if ptype == "power":
        return "分类口径：单位工程按站区/线路/标段划分，分部工程按基础、组塔、架线、接地、电气安装、建筑工程、跨越与停电配合划分。"
    if ptype == "environmental":
        return "分类口径：单位工程按治理分区/标段划分，分部工程按土石方与危废清挖、防渗封场、土壤修复、地下水修复、污水处理、监测等工艺划分。"
    return "分类口径：按单位工程（单体/标段）→分部工程（专业）→分项工程/清单项归并。"


def merge_outdoor_units_in_view(b: dict, ptype: str = None) -> dict:
    """对已有分类视图（无原始 items）合并“景观/外网工程/室外…”为“室外工程”单位工程。

    幂等，供 normalize_view 每次调用；确保旧缓存清单也能按 GB50300 正确展示。
    """
    ptype = ptype or b.get("project_type") or ""
    if ptype not in ("building", "epc"):
        return b
    units = list(b.get("units") or [])
    if not units:
        return b
    outdoor = [u for u in units if u.get("name") in ("景观", "外网工程", "外网", "绿化", "园林") or _is_outdoor_unit(u.get("name", ""))]
    # 保留本身已命名为“室外工程”的单位；只有存在需要合并的其他室外单位时重建
    needs = any(u.get("name") != "室外工程" for u in outdoor)
    if not needs:
        # 仅确保排序：室外工程排最后
        if any(u.get("name") == "室外工程" for u in units):
            units = [u for u in units if u.get("name") != "室外工程"] + [u for u in units if u.get("name") == "室外工程"]
            b["units"] = units
        return b
    merged = {"name": "室外工程", "items": 0, "divisions": OrderedDict(), "source_units": []}
    for u in outdoor:
        merged["source_units"].append(u.get("name"))
        merged["items"] += int(u.get("items") or 0)
        for d in u.get("divisions") or []:
            dv = d.get("name") or "其他项目"
            tgt = merged["divisions"].setdefault(dv, {"name": dv, "items": 0, "top_items": [], "subitems": []})
            tgt["items"] += int(d.get("items") or 0)
            tgt["top_items"].extend(d.get("top_items") or [])
            for s in d.get("subitems") or []:
                if s not in tgt["subitems"]:
                    tgt["subitems"].append(s)
    divs = []
    for dv, d in sorted(merged["divisions"].items(), key=lambda kv: _division_order(ptype, kv[0], 999)):
        d["top_items"] = sorted(d["top_items"], key=lambda x: -(x.get("qty") or 0))[:30]
        divs.append(d)
    merged["divisions"] = divs
    out_units = [u for u in units if u not in outdoor]
    out_units.append(merged)
    b["units"] = out_units
    old_names = set(merged["source_units"])
    g = []
    for row in b.get("grouped_top_items") or []:
        r = dict(row)
        if r.get("unit_project") in old_names:
            r["unit_project"] = "室外工程"
        g.append(r)
    b["grouped_top_items"] = g[:400]
    b["unit_count"] = len(out_units)
    b["division_count"] = sum(len(u.get("divisions") or []) for u in out_units)
    note = str(b.get("classification_note") or "")
    extra = " 景观、外网等室外配套已统一并入“室外工程”单位工程（下设室外设施、室外环境分部）。"
    if "室外工程" not in note:
        b["classification_note"] = note + extra
    return b


def normalize_view(boq: dict, project: dict = None) -> dict:
    """界面取数入口：确保已有 units/grouped_top_items；旧缓存自动补算/归并。"""
    b = dict(boq or {})
    ptype = detect_project_type(project)
    if not b.get("units") or b.get("project_type") != ptype:
        b = classify_boq(b, project)
    else:
        b = merge_outdoor_units_in_view(b, ptype)
    return b
