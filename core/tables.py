# -*- coding: utf-8 -*-
"""施工机械、试验仪器、劳动力、危大工程、进度横道图、目标分解表生成。"""
import math

import core.kb as kb


def _factor(project: dict) -> float:
    area = float(project.get("area_m2") or 15000)
    return min(2.2, max(0.6, area / 15000.0))


def _is_env(project: dict) -> bool:
    """环境修复/渣场治理类项目（人员机械模板与方法不同）。"""
    return project.get("tables_profile") == "environmental"


def _ptype(project: dict) -> str:
    try:
        from core import boq as _b
        return project.get("project_type") or _b.detect_project_type(project)
    except Exception:
        return "building"


_BUILDING_ONLY_MECH = {"塔式起重机", "施工升降机", "电动吊篮", "干混砂浆罐", "混凝土输送泵",
                       "木工圆锯", "水泥土桩成桩机械"}


def _extra_mech(ptype: str, project: dict) -> list:
    corpus = str(project.get("name", "")) + str(project.get("scope", "")) + str(project.get("scale", ""))
    base = {
        "municipal": [
            {"name": "沥青混凝土摊铺机", "model": "WBL60", "qty": 1, "power": "75", "capacity": "摊铺宽度2.5～6m", "use": "道路沥青面层摊铺"},
            {"name": "双钢轮压路机", "model": "XD133", "qty": 1, "power": "85", "capacity": "工作质量13t", "use": "沥青面层及基层碾压"},
            {"name": "稳定土厂拌设备", "model": "WBZ500", "qty": 1, "power": "120", "capacity": "500t/h", "use": "水泥稳定碎石基层拌和"},
            {"name": "汽车起重机", "model": "25t", "qty": 1, "power": "—", "capacity": "额定起重量25t", "use": "管道、检查井及构件吊装"},
        ],
        "farmland": [
            {"name": "推土机", "model": "SD16", "qty": 2, "power": "120", "capacity": "160马力", "use": "土地平整及土方推运"},
            {"name": "平地机", "model": "PY180", "qty": 1, "power": "132", "capacity": "铲刀宽3.7m", "use": "田面及田间道路整平"},
            {"name": "深松旋耕机", "model": "1SZL-250", "qty": 2, "power": "—", "capacity": "耕深30～40cm", "use": "耕作层深松与土壤改良"},
            {"name": "渠道衬砌机", "model": "QL-800", "qty": 1, "power": "22", "capacity": "衬砌宽度0.8m", "use": "灌溉渠道混凝土衬砌"},
            {"name": "钻井机", "model": "SPJ-300", "qty": 1, "power": "37", "capacity": "成井深度300m", "use": "机井及观测井施工"},
        ],
        "power": [
            {"name": "抱杆/落地组塔设备", "model": "12t落地抱杆", "qty": 2, "power": "—", "capacity": "额定吊重12t", "use": "铁塔组立"},
            {"name": "张力放线机", "model": "SA-YQ90", "qty": 1, "power": "45", "capacity": "牵引力90kN", "use": "导线张力放线"},
            {"name": "牵引机", "model": "SA-YQ180", "qty": 1, "power": "110", "capacity": "牵引力180kN", "use": "架线牵引"},
            {"name": "汽车起重机", "model": "50t", "qty": 1, "power": "—", "capacity": "额定起重量50t", "use": "设备及塔材吊装"},
        ],
    }.get(ptype, [])
    if "顶管" in corpus and ptype == "municipal":
        base.append({"name": "泥水平衡顶管机", "model": "NPD-800", "qty": 1, "power": "45", "capacity": "管径DN800", "use": "过路顶管施工"})
    return base


def mech_table(project: dict) -> dict:
    buildings = int(project.get("buildings") or 1)
    f = _factor(project)
    rows = []
    if _is_env(project):
        for i, r in enumerate(kb.TEMPLATES["env_mech"], 1):
            rows.append([i, r["name"], r["model"], int(r["qty"]), "中国", "2024", r["power"], r["capacity"], r["use"], ""])
    else:
        pt = _ptype(project)
        selected = list(kb.TEMPLATES["mech"])
        if pt in ("municipal", "farmland", "power"):
            selected = [r for r in selected if r["name"] not in _BUILDING_ONLY_MECH]
            selected = selected + _extra_mech(pt, project)
        for i, r in enumerate(selected, 1):
            _sc = r.get("scale", "fixed")
            if _sc == "building":
                qty = int(r["qty"]) * max(1, buildings)
            elif _sc == "area":
                qty = max(1, int(round(r["qty"] * f)))
            else:
                qty = int(r["qty"])
            rows.append([i, r["name"], r["model"], qty, "中国", "2024", r["power"], r["capacity"], r["use"], ""])
    return {"key": "mech", "title": "拟投入本工程的主要施工设备表",
            "columns": ["序号", "设备名称", "型号规格", "数量", "国别产地", "制造年份",
                        "额定功率（KW）", "生产能力", "用于施工部位", "备注"],
            "rows": rows, "widths": [0.9, 2.2, 2.5, 0.9, 1.2, 1.2, 1.5, 2.5, 3.2, 0.9]}


def instrument_table(project: dict) -> dict:
    f = _factor(project)
    rows = []
    if _is_env(project):
        for i, r in enumerate(kb.TEMPLATES["env_instruments"], 1):
            rows.append([i, r["name"], r["model"], int(r["qty"]), "中国", "2025", r["hours"], r["use"], ""])
    else:
        pt = _ptype(project)
        insts = list(kb.TEMPLATES["instruments"])
        if pt in ("municipal", "farmland", "power"):
            drop = {"混凝土回弹仪", "钢筋保护层测定仪", "楼板测厚仪", "砂浆试模", "标准养护箱", "激光垂准仪"}
            insts = [r for r in insts if r["name"] not in drop]
            if pt == "municipal":
                insts += [{"name": "管道闭水试验装置", "model": "定制DN300～DN1200", "qty": 2, "hours": "—", "use": "排水管道闭水/严密性试验"},
                          {"name": "压实度检测仪", "model": "灌砂法/核子密度仪", "qty": 2, "hours": "—", "use": "路基及回填压实度检测"}]
            elif pt == "farmland":
                insts += [{"name": "土壤水分/养分速测仪", "model": "TZS-2X", "qty": 2, "hours": "—", "use": "耕作层土壤检测"},
                          {"name": "渠道流量计", "model": "LDB-50", "qty": 2, "hours": "—", "use": "灌溉渠道流量复核"}]
            elif pt == "power":
                insts += [{"name": "接地电阻测试仪", "model": "ZC-8", "qty": 3, "hours": "150", "use": "铁塔及变电站接地电阻测试"},
                          {"name": "绝缘电阻测试仪", "model": "ZC-7", "qty": 3, "hours": "150", "use": "电气设备绝缘检测"}]
        for i, r in enumerate(insts, 1):
            qty = max(1, int(round(int(r["qty"]) * min(1.6, max(0.8, f)))))
            rows.append([i, r["name"], r["model"], qty, "中国", "2025", r["hours"], r["use"], ""])
    return {"key": "instruments", "title": "拟配备本工程的试验和检测仪器设备表",
            "columns": ["序号", "仪器设备名称", "型号规格", "数量", "国别产地", "制造年份",
                        "已使用台时数", "用途", "备注"],
            "rows": rows, "widths": [0.9, 2.7, 2.6, 0.9, 1.2, 1.2, 1.3, 5.2, 1.0]}


def labor_table(project: dict) -> dict:
    env = _is_env(project)
    pt = _ptype(project)
    if not env and pt in ("municipal", "farmland", "power"):
        cfg = {
            "municipal": {
                "stages": ["施工准备", "道路工程", "管网工程", "附属工程", "收尾验收"],
                "rows": [("管理人员", [8, 8, 8, 6, 4]), ("测量工", [2, 3, 3, 2, 1]),
                         ("机械操作工", [4, 12, 10, 6, 2]), ("管道工", [0, 0, 14, 4, 2]),
                         ("钢筋工", [0, 6, 8, 2, 0]), ("混凝土工", [0, 10, 8, 4, 0]),
                         ("瓦工/铺装工", [0, 6, 2, 10, 2]), ("电工", [0, 2, 3, 4, 2]),
                         ("焊工", [0, 2, 2, 2, 0]), ("司机", [3, 8, 6, 4, 2]), ("普工", [8, 16, 16, 14, 6])],
            },
            "farmland": {
                "stages": ["施工准备", "土地平整", "灌溉与排水", "田间道路", "防护与收尾"],
                "rows": [("管理人员", [6, 6, 6, 6, 4]), ("测量工", [2, 2, 3, 2, 1]),
                         ("机械操作工", [3, 12, 8, 8, 2]), ("瓦工", [0, 0, 12, 6, 2]),
                         ("混凝土工", [0, 0, 8, 6, 0]), ("管道工", [0, 0, 8, 0, 1]),
                         ("电工", [0, 1, 2, 1, 1]), ("植树/绿化工", [0, 0, 0, 0, 8]),
                         ("司机", [2, 6, 4, 5, 2]), ("普工", [6, 12, 14, 10, 6])],
            },
            "power": {
                "stages": ["施工准备", "基础工程", "组塔工程", "架线工程", "电气调试收尾"],
                "rows": [("管理人员", [8, 8, 8, 8, 5]), ("测量工", [3, 2, 2, 2, 1]),
                         ("钢筋工", [0, 8, 2, 0, 0]), ("混凝土工", [0, 8, 2, 0, 0]),
                         ("机械操作工", [2, 4, 6, 4, 2]), ("起重工", [0, 4, 10, 4, 0]),
                         ("高空作业工", [0, 0, 12, 14, 4]), ("电工", [1, 2, 4, 8, 8]),
                         ("焊工", [0, 4, 6, 2, 2]), ("普工", [6, 10, 10, 10, 4])],
            },
        }[pt]
        stages = cfg["stages"]
        rows = [[name] + counts + [max(counts)] for name, counts in cfg["rows"]]
        totals = [sum(counts[i] for _, counts in cfg["rows"]) for i in range(len(stages))]
        peak_all = sum(max(counts) for _, counts in cfg["rows"])
        rows.append(["合计"] + totals + [peak_all])
        return {"key": "labor", "title": "拟投入本工程的劳动力计划表",
                "columns": ["工种"] + stages + ["高峰人数"],
                "rows": rows, "widths": [1.8] + [1.85] * len(stages) + [1.2]}
    stages = kb.TEMPLATES["env_labor_stages"] if env else kb.TEMPLATES["labor_stages"]
    f = _factor(project)
    rows = []
    totals = [0] * len(stages)
    peak_all = 0
    for r in (kb.TEMPLATES["env_labor"] if env else kb.TEMPLATES["labor"]):
        if env or r["trade"] == "管理人员":
            counts = list(r["counts"])
        else:
            counts = [0 if c == 0 else max(1, int(round(c * f))) for c in r["counts"]]
        for i, c in enumerate(counts):
            totals[i] += c
        peak = max(counts)
        peak_all += peak
        rows.append([r["trade"]] + counts + [peak])
    rows.append(["合计"] + totals + [peak_all])
    return {"key": "labor", "title": "拟投入本工程的劳动力计划表",
            "columns": ["工种"] + stages + ["高峰人数"],
            "rows": rows, "widths": [1.8] + [1.75] * len(stages) + [1.2]}


def hazard_table(project: dict) -> dict:
    rows = []
    try:
        from core import analysis as _an
        hz = _an.detect_hazards(project)
    except Exception:
        hz = []
    if hz:
        for i, h in enumerate(hz, 1):
            rows.append([i, h["name"], h["level"], h["part"], h["trigger"], h["control"]])
        return {"key": "hazards", "title": "本工程危大工程与超危大工程清单及管控措施表",
                "columns": ["序号", "工程名称", "类别", "所在部位", "判定条件/规模", "主要管控要点"],
                "rows": rows, "widths": [0.7, 3.4, 1.5, 2.0, 3.6, 5.8]}
    for i, h in enumerate(kb.TEMPLATES["env_hazards"] if _is_env(project) else kb.TEMPLATES["hazards"], 1):
        rows.append([i, h["name"], "危大工程", h["part"], h["category"], h["risk"] + "；" + h["control"]])
    return {"key": "hazards", "title": "本工程危大工程与超危大工程清单及管控措施表",
            "columns": ["序号", "工程名称", "类别", "所在部位", "判定条件/规模", "主要管控要点"],
            "rows": rows, "widths": [0.7, 3.4, 1.5, 2.0, 3.6, 5.8]}


def target_table(project: dict) -> dict:
    if _is_env(project):
        rows = [
            ["进度目标", f"总工期{project.get('duration', '240日历天')}，按覆盖土剥离、危废渣清运、土壤及地下水修复、污水处理站建设、回填封场验收节点控制",
             "项目经理、计划管理员", "覆盖土剥离完成、危废渣清完、修复达标、竣工验收", "月度进度对比、节点考核"],
            ["质量目标", f"{project.get('quality', '合格')}，土壤及地下水修复效果达到设计与检测标准，池体抗渗及设备安装一次验收合格",
             "项目技术负责人、质量负责人", "清挖验收、修复检测、闭水试验、分项验收", "检验批统计、第三方检测报告"],
            ["安全目标", "无较大及以上事故、无亡人事故、无中毒窒息及坍塌事故，危大工程受控",
             "项目经理、安全负责人", "深基坑、有限空间、危废运输、起重吊装、临电", "隐患排查率、整改闭环率"],
            ["环保目标", "危废渣及渗滤液全过程防渗、防遗撒，扬尘噪声达标，无二次污染事件",
             "项目经理、环保负责人", "清挖转运、暂存、修复、污水达标排放", "环境监测、检查通报"],
            ["造价目标", "结算不超合同价及最高投标限价，变更签证受控",
             "造价负责人、合同管理员", "清单计量、变更审批、进度款支付", "动态成本分析、结算审核"],
            ["合同与分包目标", "按合同履约，劳务用工实名制，农民工工资按月足额支付",
             "项目经理、合同管理员", "合同交底、劳务实名制、工资专户", "合同检查、工资发放台账"],
        ]
        return {"key": "targets", "title": "项目目标分解及考核表",
                "columns": ["目标维度", "分解指标", "主要责任岗位", "控制节点", "考核方式"],
                "rows": rows, "widths": [1.6, 5.0, 2.5, 4.2, 3.7]}
    rows = [
        ["进度目标", f"总工期{project.get('duration', '按合同工期')}，按基础、主体、装饰、竣工节点控制",
         "项目经理、计划管理员", "基础完成、主体封顶、装饰完成、竣工验收", "月度进度对比、节点考核"],
        ["质量目标", f"{project.get('quality', '合格')}，单位工程一次交验合格，无质量事故",
         "项目技术负责人、质量负责人", "样板验收、隐蔽验收、检验批、分部验收", "实测实量、检验批统计"],
        ["安全目标", "无较大及以上事故、无亡人事故、无火灾坍塌事故，危大工程受控",
         "项目经理、安全负责人", "危大工程实施、临电消防、季节性施工", "隐患排查率、整改闭环率"],
        ["环保目标", "扬尘噪声达标，建筑垃圾减量，无环境污染事件",
         "项目经理、环境管理员", "土方阶段、装饰阶段、重污染天气", "环境监测、检查通报"],
        ["造价目标", "结算不超合同价及批准概算，变更签证受控",
         "造价负责人、设计负责人", "设计优化、材料采购、变更审批", "动态成本分析、结算审核"],
    ]
    if project.get("bim") or "总承包" in project.get("category", ""):
        rows.append(["设计与BIM目标", "施工图一次审查通过，BIM模型精度满足合同要求（LOD300/350）",
                     "设计负责人、BIM负责人", "出图、深化、竣工模型", "审查意见数、模型审核"])
    rows.append(["合同与分包目标", "按合同履约，分包管理规范，农民工工资按月足额支付",
                 "项目经理、合同管理员", "分包招标、履约评价、工资专户", "合同检查、份额统计"])
    return {"key": "targets", "title": "项目目标分解及考核表",
            "columns": ["目标维度", "分解指标", "主要责任岗位", "控制节点", "考核方式"],
            "rows": rows, "widths": [1.6, 5.0, 2.5, 4.2, 3.7]}


def schedule_data(project: dict) -> dict:
    sched = project.get("schedule") or []
    if not sched:
        return {"columns": [], "rows": [], "fills": [], "total": 0, "bounds": []}
    total = int(project.get("duration_days") or max(s["start"] + s["days"] - 1 for s in sched))
    step = 30 if total <= 365 else 50
    n = math.ceil(total / step)
    bounds = [min(total, (i + 1) * step) for i in range(n)]
    cols = ["序号", "工作内容", "工期（天）", "开始（天）", "完成（天）"] + [str(b) for b in bounds]
    rows, fills = [], []
    for i, s in enumerate(sched, 1):
        st, en = int(s["start"]), int(s["start"]) + int(s["days"]) - 1
        row = [i, s["name"], s["days"], st, en] + [""] * n
        fill = []
        for k in range(n):
            lo = 1 if k == 0 else bounds[k - 1] + 1
            hi = bounds[k]
            fill.append(st <= hi and en >= lo)
        rows.append(row)
        fills.append(fill)
    base_w = [0.9, 3.5, 1.2, 1.2, 1.2]
    time_w = round((17.0 - sum(base_w)) / max(1, n), 3)
    return {"key": "schedule", "title": "施工进度计划横道图", "columns": cols, "rows": rows,
            "fills": fills, "total": total, "bounds": bounds,
            "widths": base_w + [time_w] * n}


def tables_for_unit(title: str) -> list:
    """根据小节标题判断应插入哪些自动表格。"""
    out = []
    t = (title or "").replace(" ", "")
    if "主要施工资源配置" in t:
        out += ["mech", "instruments", "labor"]
    if "主要施工设备表" in t or "主要机械设备配置" in t:
        out.append("mech")
    if "试验和检测仪器设备表" in t:
        out.append("instruments")
    if "主要劳动力投入计划" in t or "劳动力计划表" in t:
        out.append("labor")
    if "危大工程" in t:
        out.append("hazards")
    if "进度计划网络图" in t or "工程进度计划与措施" in t or "进度图" in t or "进度计划图谱" in t or "进度网络图" in t or "横道图" in t:
        out.append("schedule")
    if "项目目标分解" in t:
        out.append("targets")
    # 去重保序
    seen, res = set(), []
    for k in out:
        if k not in seen:
            seen.add(k)
            res.append(k)
    return res


def get_table(project: dict, key: str) -> dict:
    if key == "mech":
        return mech_table(project)
    if key == "instruments":
        return instrument_table(project)
    if key == "labor":
        return labor_table(project)
    if key == "hazards":
        return hazard_table(project)
    if key == "targets":
        return target_table(project)
    if key == "schedule":
        return schedule_data(project)
    raise KeyError(key)


def gantt_html(project: dict) -> str:
    """网页预览用横道图（黑条白底，与暗标黑色图表要求一致）。"""
    s = schedule_data(project)
    if not s["rows"]:
        return ""
    n = len(s["bounds"])
    th = "".join(f"<th>{b}</th>" for b in s["bounds"])
    body = []
    for row, fill in zip(s["rows"], s["fills"]):
        cells = "".join(
            f'<td class="bar"><div style="background:#111;height:12px;width:100%"></div></td>'
            if f else "<td></td>" for f in fill)
        body.append(f"<tr><td>{row[0]}</td><td class='name'>{row[1]}</td><td>{row[2]}</td>"
                    f"<td>{row[3]}</td><td>{row[4]}</td>{cells}</tr>")
    return f"""
    <style>
      .gantt {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
      .gantt th, .gantt td {{ border: 1px solid #333; padding: 3px 5px; text-align: center; }}
      .gantt td.name {{ text-align: left; white-space: nowrap; }}
      .gantt td.bar {{ padding: 2px; }}
    </style>
    <table class="gantt">
      <tr><th>序号</th><th>工作内容</th><th>工期(天)</th><th>开始(天)</th><th>完成(天)</th>{th}</tr>
      {''.join(body)}
    </table>"""