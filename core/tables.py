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


def mech_table(project: dict) -> dict:
    buildings = int(project.get("buildings") or 1)
    f = _factor(project)
    rows = []
    if _is_env(project):
        for i, r in enumerate(kb.TEMPLATES["env_mech"], 1):
            rows.append([i, r["name"], r["model"], int(r["qty"]), "中国", "2024", r["power"], r["capacity"], r["use"], ""])
    else:
        for i, r in enumerate(kb.TEMPLATES["mech"], 1):
            if r["scale"] == "building":
                qty = int(r["qty"]) * max(1, buildings)
            elif r["scale"] == "area":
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
        for i, r in enumerate(kb.TEMPLATES["instruments"], 1):
            qty = max(1, int(round(int(r["qty"]) * min(1.6, max(0.8, f)))))
            rows.append([i, r["name"], r["model"], qty, "中国", "2025", r["hours"], r["use"], ""])
    return {"key": "instruments", "title": "拟配备本工程的试验和检测仪器设备表",
            "columns": ["序号", "仪器设备名称", "型号规格", "数量", "国别产地", "制造年份",
                        "已使用台时数", "用途", "备注"],
            "rows": rows, "widths": [0.9, 2.7, 2.6, 0.9, 1.2, 1.2, 1.3, 5.2, 1.0]}


def labor_table(project: dict) -> dict:
    env = _is_env(project)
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
    for i, h in enumerate(kb.TEMPLATES["env_hazards"] if _is_env(project) else kb.TEMPLATES["hazards"], 1):
        rows.append([i, h["name"], h["part"], h["category"], h["risk"], h["control"]])
    return {"key": "hazards", "title": "本工程危大工程清单及管控措施表",
            "columns": ["序号", "危大工程名称", "所在部位", "类别", "主要风险", "管控要点"],
            "rows": rows, "widths": [0.8, 4.4, 2.4, 1.1, 3.1, 5.2]}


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