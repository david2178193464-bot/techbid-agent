# -*- coding: utf-8 -*-
"""v1.16 施工平面布置图上传、解析与 AI 互动解读。

支持上传 PDF / DWG / DXF / CAD 文字包 ZIP / TXT（图纸文字）；
AI 先识别并给出总平面布置说明，再自动列出“需用户确认的问题”；
用户回答后重新解读，结果注入施工部署/施工平面布置等章节写作提示词。
"""
import io
import json
import os
import re
import zipfile

from core import drawings


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def analyze_files(file_items: list) -> dict:
    """解析一组上传文件（[{'name','data'}]），返回 {'analysis', 'warnings', 'files'}。"""
    analyses, warnings, files = [], [], []
    for item in file_items or []:
        name = str(item.get("name") or "未命名")
        data = item.get("data") or b""
        low = name.lower()
        files.append({"name": name, "size": len(data)})
        try:
            if low.endswith(".pdf"):
                analyses.append(drawings.analyze_pdf(name, data))
            elif low.endswith(".dwg"):
                analyses.append(drawings.analyze_dwg_bytes(name, data))
            elif low.endswith(".dxf"):
                analyses.append(drawings.analyze_dxf(name, data))
            elif low.endswith((".txt", ".csv")):
                text = _decode_text(data)
                a = drawings.analyze_text_dump(name, text)
                a.setdefault("files", [{"name": name, "type": "txt"}])
                analyses.append(a)
            elif low.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    for zi in zf.infolist():
                        zn = zi.filename
                        if zi.is_dir() or "__MACOSX" in zn or os.path.basename(zn).startswith("."):
                            continue
                        zl = zn.lower()
                        try:
                            payload = zf.read(zi)
                        except Exception:
                            continue
                        if zl.endswith(".txt"):
                            a = drawings.analyze_text_dump(zn, _decode_text(payload), rel_path=zn)
                            a.setdefault("files", [{"name": zn, "type": "txt"}])
                            analyses.append(a)
                        elif zl.endswith(".dxf"):
                            analyses.append(drawings.analyze_dxf(zn, payload, rel_path=zn))
                        elif zl.endswith(".dwg"):
                            analyses.append(drawings.analyze_dwg_bytes(zn, payload, rel_path=zn))
                        elif zl.endswith(".pdf"):
                            analyses.append(drawings.analyze_pdf(zn, payload))
            else:
                warnings.append(f"{name}：该格式暂不支持自动提取文字，请上传PDF/DWG/DXF或CAD文字包ZIP")
        except Exception as e:
            warnings.append(f"{name}：解析失败（{e}），可转换为PDF或上传CAD文字包ZIP重试")
    if not analyses:
        return {"analysis": {}, "warnings": warnings, "files": files, "ok": False}
    an = drawings.merge_analyses(analyses)
    an["files"] = files or an.get("files", [])
    an["ai_overview"] = drawings.build_overview(an)
    return {"analysis": an, "warnings": warnings, "files": files, "ok": True}


def _parse_json_obj(text: str) -> dict:
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        v = json.loads(s)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, flags=re.S)
    if m:
        try:
            v = json.loads(m.group(0))
            if isinstance(v, dict):
                return v
        except Exception:
            pass
    return {}


def _norm_list(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [x.strip(" -·•") for x in re.split(r"[\n；;]+", v) if x.strip(" -·•")]
    return []


def ai_interpret(an: dict, project: dict, cfg: dict, extra_notes: str = "", qa: list = None) -> dict:
    """调用 AI 识别施工平面布置图，返回结构化解读（含待确认问题）。"""
    from core.llm import chat
    cfg = cfg or {}
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("请先配置大模型接口后再进行平面图AI识别")
    an = an or {}
    sheets = an.get("sheets", [])[:120]
    sh_txt = "\n".join(f"- {s.get('no', '')} {s.get('name', '')}（{s.get('discipline', '')}）" for s in sheets)
    params_txt = "\n".join(f"- {p.get('k')}：{p.get('v')}" for p in an.get("params", []))
    notes = (an.get("notes_excerpt") or "")[:7000]
    qa_lines = []
    for x in (qa or []):
        if not isinstance(x, dict):
            continue
        q, a = str(x.get("q") or "").strip(), str(x.get("a") or "").strip()
        if q and a:
            qa_lines.append(f"问：{q}\n答：{a}")
    qa_txt = "\n\n".join(qa_lines) or "（暂无已回答问题）"
    prompt = f"""以下是本工程“施工平面布置图/总平面图”的上传文件解析结果和用户补充信息。请站在施工总承包技术标编制角度，输出可直接用于“施工部署及现场平面布置”章节的解读。

【工程基本信息】
项目名称：{project.get('name','')}
建设地点：{project.get('location','')}
工程规模/单体：{project.get('scale','')}
承包范围：{project.get('scope','')}

【平面图纸文件】{'、'.join(f.get('name','') for f in an.get('files', [])[:12])}
【图纸目录/图名】
{sh_txt or '（未解析到图名，请以用户补充说明和参数为准）'}

【自动提取的参数/文字】
{params_txt or '无'}

【图纸识别文字/设计说明节选】
{notes or '无'}

【用户补充说明】
{extra_notes.strip() or '无'}

【用户已回答的问题】
{qa_txt}

请严格只输出JSON对象（不要Markdown代码块，不要多余解释），字段如下：
{{
  "site_overview": "总概况（150～250字）：项目单体/楼栋在图上的相对位置、场地形状与周边道路、主要出入口、总体布置特点；原文未明确的注明‘待确认’",
  "layout_description": "施工总平面布置说明（400～800字）：按拟建建筑及单体位置、施工出入口与门禁、场内临时道路及消防通道、材料堆场与加工棚、办公生活临设、塔吊/施工升降机等垂直运输布置、临水临电及排水、围挡与大门、消防设施等分条说明；只写图上/补充信息能支持的内容，推测需明确标注‘建议/待确认’",
  "deployment_advice": "施工部署与流水段建议（200～400字）：单体施工顺序、流水段划分、阶段平面调整（基础/主体/装饰）",
  "logistics_and_access": "场内运输、吊装与交通组织要点（150～300字）",
  "hazards_focus": ["平面布置相关危大/重点风险1", "风险2"],
  "questions": ["需要用户确认的具体问题1（如图上未看清的塔吊位置/出入口/临设位置/尺寸等）", "问题2"]
}}
要求：问题要具体、可回答（3～8个）；不要把不存在的图号/尺寸当事实编造；若上传的只是非平面图，直接在questions中说明并请用户补传总平面布置图。"""
    msgs = [{"role": "system", "content": "你是具有20年现场经验的施工总平面布置与技术标编制专家，熟悉施工部署、临时设施、临水临电、消防通道、塔吊布置及危大工程管理。"},
            {"role": "user", "content": prompt}]
    model = cfg.get("model")
    text = chat(cfg["base_url"], cfg["api_key"], model, msgs,
                temperature=min(0.35, float(cfg.get("temperature", 0.1))), max_tokens=4200, timeout=240)
    obj = _parse_json_obj(text)
    if not obj:
        obj = {"site_overview": "", "layout_description": text.strip(), "deployment_advice": "",
               "logistics_and_access": "", "hazards_focus": [], "questions": ["AI返回格式未识别，请点击重新识别或人工补充平面布置说明"]}
    return {
        "site_overview": str(obj.get("site_overview") or "").strip(),
        "layout_description": str(obj.get("layout_description") or "").strip(),
        "deployment_advice": str(obj.get("deployment_advice") or "").strip(),
        "logistics_and_access": str(obj.get("logistics_and_access") or "").strip(),
        "hazards_focus": _norm_list(obj.get("hazards_focus")),
        "questions": _norm_list(obj.get("questions")),
    }


def merge_answers(data: dict, answers: list) -> list:
    """把用户回答合并进问答列表。answers 为 [{q, a}]，data['questions'] 为问题列表。"""
    old = {str(x.get("q")): str(x.get("a") or "") for x in (data.get("qa") or []) if isinstance(x, dict)}
    for item in answers or []:
        if not isinstance(item, dict):
            continue
        q, a = str(item.get("q") or "").strip(), str(item.get("a") or "").strip()
        if q and a:
            old[q] = a
    return [{"q": q, "a": a} for q, a in old.items()]


def context_for_writer(plan_data: dict, unit_title: str = "", chapter_title: str = "", limit: int = 1400) -> str:
    """生成注入正文写作提示词的施工平面图要点文本。"""
    data = plan_data or {}
    interp = data.get("interpretation") or {}
    if not data:
        return ""
    title = (unit_title or "") + " " + (chapter_title or "")
    keys = ("平面", "布置", "部署", "临设", "临水", "临电", "道路", "交通", "运输", "吊装", "塔吊", "施工总", "资源", "机械", "消防", "文明", "进度")
    if not any(k in title for k in keys):
        return ""
    parts = []
    an = data.get("analysis") or data
    if an.get("summary") or an.get("ai_overview"):
        parts.append("平面图纸概况：" + str(an.get("ai_overview") or an.get("summary") or "")[:500])
    for key, label in (("site_overview", "平面图总概况"), ("layout_description", "施工总平面布置说明"),
                       ("deployment_advice", "施工部署建议"), ("logistics_and_access", "运输与吊装组织")):
        v = str(interp.get(key) or "").strip() if isinstance(interp, dict) else ""
        if v:
            parts.append(f"{label}：{v}")
    hz = interp.get("hazards_focus") if isinstance(interp, dict) else []
    if hz:
        parts.append("平面布置风险关注：" + "、".join(hz[:8]))
    qa = data.get("qa") or []
    if qa:
        lines = [f"问：{x.get('q')}\n答：{x.get('a')}" for x in qa if isinstance(x, dict) and x.get("a")]
        if lines:
            parts.append("已确认的现场条件（必须遵照）：\n" + "\n".join(lines[:8]))
    return "\n".join(parts)[:limit]
