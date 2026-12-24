# -*- coding: utf-8 -*-
"""案例知识库：SQLite 本地数据库 + GitHub 私有仓库同步 + AI 消化 + 写作提示词注入。

- 用户可上传招标文件、中标技术标、评分办法、专项方案等案例资料；
- 调用大模型提炼为结构化知识（硬性要求、评分办法、目录、高分写法、可复用要点、危大/特殊工艺、平台优化建议）；
- 案例存放在 userdata/case_library.db；配置 GitHub 云备份后自动同步到私有仓库
  cases/case_library.json（跨重启、跨设备、多人共用）；采用条目级时间戳合并 + SHA 乐观锁；
- 正文生成与 AI 写作方向会自动检索匹配项目类型/章节关键词的案例要点，实现“越用越懂”的持续优化。
"""
import json
import os
import re
import sqlite3
import threading
import time
import uuid

from core import storage, parser, llm

_LOCK = threading.RLock()
DB_NAME = "case_library.db"
CLOUD_PATH = "cases/case_library.json"

CASE_TYPES = ["招标文件", "中标技术标", "评分办法", "施工方案/专项方案", "其他案例资料"]

PROJECT_TYPES = {
    "building": "房屋建筑工程",
    "municipal": "市政基础设施工程",
    "farmland": "高标准农田/土地整治",
    "power": "电力工程",
    "environmental": "环境修复/渣场治理",
    "epc": "工程总承包（EPC）",
    "other": "其他/通用",
}

_FIELDS = [
    "id", "title", "case_type", "project_type", "tags", "source_files", "raw_chars",
    "raw_excerpt", "digest_json", "summary", "created_at", "updated_at", "deleted", "workspace_id", "origin",
]


def _now() -> int:
    return int(time.time())


def _db_path() -> str:
    os.makedirs(storage.USER_DIR, exist_ok=True)
    return os.path.join(storage.USER_DIR, DB_NAME)


def _conn():
    con = sqlite3.connect(_db_path(), timeout=25)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with _LOCK:
        con = _conn()
        try:
            con.execute("""
                CREATE TABLE IF NOT EXISTS cases (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    case_type TEXT DEFAULT '',
                    project_type TEXT DEFAULT 'other',
                    tags TEXT DEFAULT '',
                    source_files TEXT DEFAULT '',
                    raw_chars INTEGER DEFAULT 0,
                    raw_excerpt TEXT DEFAULT '',
                    digest_json TEXT DEFAULT '{}',
                    summary TEXT DEFAULT '',
                    created_at INTEGER DEFAULT 0,
                    updated_at INTEGER DEFAULT 0,
                    deleted INTEGER DEFAULT 0,
                    workspace_id TEXT DEFAULT '',
                    origin TEXT DEFAULT 'user'
                )
            """)
            con.commit()
        finally:
            con.close()


def _row_to_case(row) -> dict:
    d = dict(row)
    try:
        d["digest"] = json.loads(d.get("digest_json") or "{}")
    except Exception:
        d["digest"] = {}
    return d


def list_cases(include_deleted: bool = False, project_type: str = None, keyword: str = "") -> list:
    init_db()
    sql = "SELECT * FROM cases"
    cond, args = [], []
    if not include_deleted:
        cond.append("COALESCE(deleted,0)=0")
    if project_type:
        cond.append("project_type=?")
        args.append(project_type)
    if keyword:
        cond.append("(title LIKE ? OR summary LIKE ? OR tags LIKE ?)")
        kw = f"%{keyword}%"
        args += [kw, kw, kw]
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY updated_at DESC, created_at DESC"
    with _LOCK:
        con = _conn()
        try:
            rows = con.execute(sql, args).fetchall()
            return [_row_to_case(r) for r in rows]
        finally:
            con.close()


def get_case(case_id: str) -> dict:
    init_db()
    with _LOCK:
        con = _conn()
        try:
            row = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            return _row_to_case(row) if row else {}
        finally:
            con.close()


def add_case(title: str, case_type: str, project_type: str, digest: dict,
             source_files: list = None, raw_text: str = "", tags: str = "",
             workspace_id: str = "", origin: str = "user") -> dict:
    init_db()
    now = _now()
    cid = "c" + uuid.uuid4().hex[:10]
    title = (title or "未命名案例").strip()[:160]
    digest = normalize_digest(digest)
    ptype = project_type if project_type in PROJECT_TYPES else digest.get("project_type") or "other"
    if ptype not in PROJECT_TYPES:
        ptype = "other"
    digest["project_type"] = ptype
    rec = {
        "id": cid, "title": title, "case_type": (case_type or "").strip(),
        "project_type": ptype, "tags": (tags or "").strip()[:300],
        "source_files": "、".join(source_files or [])[:500],
        "raw_chars": len(raw_text or ""), "raw_excerpt": (raw_text or "")[:6000],
        "digest_json": json.dumps(digest, ensure_ascii=False),
        "summary": str(digest.get("summary") or "")[:2500],
        "created_at": now, "updated_at": now, "deleted": 0,
        "workspace_id": workspace_id or "", "origin": origin or "user",
    }
    with _LOCK:
        con = _conn()
        try:
            con.execute(
                "INSERT INTO cases (" + ",".join(_FIELDS) + ") VALUES (" + ",".join(["?"] * len(_FIELDS)) + ")",
                [rec[f] for f in _FIELDS],
            )
            con.commit()
        finally:
            con.close()
    return get_case(cid)


def update_case(case_id: str, **updates) -> dict:
    init_db()
    allowed = {"title", "case_type", "project_type", "tags", "digest", "summary"}
    sets, args = [], []
    if "digest" in updates and isinstance(updates["digest"], dict):
        d = normalize_digest(updates["digest"])
        updates["digest_json"] = json.dumps(d, ensure_ascii=False)
        updates["summary"] = str(d.get("summary") or "")[:2500]
    for k in ("title", "case_type", "project_type", "tags", "digest_json", "summary"):
        if k in updates:
            sets.append(f"{k}=?")
            args.append(updates[k])
    if not sets:
        return get_case(case_id)
    sets.append("updated_at=?")
    args.append(_now())
    args.append(case_id)
    with _LOCK:
        con = _conn()
        try:
            con.execute("UPDATE cases SET " + ",".join(sets) + " WHERE id=?", args)
            con.commit()
        finally:
            con.close()
    return get_case(case_id)


def soft_delete_case(case_id: str) -> bool:
    init_db()
    with _LOCK:
        con = _conn()
        try:
            cur = con.execute("UPDATE cases SET deleted=1, updated_at=? WHERE id=?", (_now(), case_id))
            con.commit()
            return cur.rowcount > 0
        finally:
            con.close()


def count_cases() -> int:
    init_db()
    with _LOCK:
        con = _conn()
        try:
            return int(con.execute("SELECT COUNT(*) FROM cases WHERE COALESCE(deleted,0)=0").fetchone()[0])
        finally:
            con.close()


def _as_list_str(val, limit: int = 30) -> list:
    if not val:
        return []
    if isinstance(val, str):
        parts = re.split(r"[\n；;]+", val)
        return [p.strip(" -·•\t") for p in parts if p.strip()][:limit]
    if isinstance(val, (list, tuple)):
        out = []
        for x in val:
            if isinstance(x, dict):
                s = x.get("text") or x.get("point") or x.get("name") or x.get("建议") or json.dumps(x, ensure_ascii=False)
            else:
                s = str(x)
            s = re.sub(r"\s+", " ", s).strip(" -·•\t")
            if s:
                out.append(s)
            if len(out) >= limit:
                break
        return out
    return [str(val)]


def normalize_digest(raw) -> dict:
    """把大模型返回的 JSON 规范成固定结构，容错处理缺字段/类型漂移。"""
    d = raw if isinstance(raw, dict) else {}
    ptype = str(d.get("project_type") or "").strip()
    ptype_map = {
        "房建": "building", "房屋建筑": "building", "建筑工程": "building",
        "市政": "municipal", "农田": "farmland", "高标准农田": "farmland",
        "电力": "power", "环境": "environmental", "环境修复": "environmental",
        "epc": "epc", "EPC": "epc",
    }
    if ptype not in PROJECT_TYPES:
        ptype = ptype_map.get(ptype, "other")

    scoring = []
    for x in d.get("scoring") or []:
        if isinstance(x, dict):
            scoring.append({
                "item": str(x.get("item") or x.get("name") or "").strip(),
                "score": str(x.get("score") or "").strip(),
                "criteria": str(x.get("criteria") or x.get("standard") or "").strip()[:400],
            })
        elif str(x).strip():
            scoring.append({"item": str(x).strip(), "score": "", "criteria": ""})

    outline = []
    for x in d.get("outline") or []:
        if isinstance(x, dict):
            secs = x.get("sections") or x.get("children") or []
            outline.append({
                "chapter": str(x.get("chapter") or x.get("title") or "").strip(),
                "sections": _as_list_str(secs, limit=30),
            })
        elif str(x).strip():
            outline.append({"chapter": str(x).strip(), "sections": []})

    points = []
    for x in d.get("reusable_points") or []:
        if isinstance(x, dict):
            kws = x.get("keywords") or x.get("keys") or x.get("section_keywords") or []
            if isinstance(kws, str):
                kws = [k.strip() for k in re.split(r"[,，、;；\s]+", kws) if k.strip()]
            point = str(x.get("point") or x.get("text") or x.get("content") or "").strip()
            if point:
                points.append({"keywords": [str(k).strip() for k in kws if str(k).strip()][:8], "point": point[:600]})
        elif str(x).strip():
            points.append({"keywords": [], "point": str(x).strip()[:600]})

    reqs = _as_list_str(d.get("tender_requirements") or d.get("hard_requirements"), limit=20)
    highlights = _as_list_str(d.get("highlights") or d.get("writing_highlights"), limit=20)
    hazards = _as_list_str(d.get("hazards_special") or d.get("special_processes"), limit=20)
    suggests = _as_list_str(d.get("optimization_suggestions") or d.get("suggestions"), limit=20)

    return {
        "summary": str(d.get("summary") or "").strip()[:2500],
        "project_type": ptype,
        "tender_requirements": reqs,
        "scoring": scoring[:30],
        "outline": outline[:30],
        "highlights": highlights,
        "reusable_points": points[:60],
        "hazards_special": hazards,
        "optimization_suggestions": suggests,
        "parse_error": str(d.get("parse_error") or ""),
    }


def sample_text(text: str, max_chars: int = 26000) -> str:
    """控制送入模型的案例文本长度：保留开头、中间与结尾，兼顾评分办法与目录/正文亮点。"""
    t = re.sub(r"\n{3,}", "\n\n", text or "")
    if len(t) <= max_chars:
        return t
    head = int(max_chars * 0.34)
    mid = int(max_chars * 0.30)
    tail = max_chars - head - mid
    c = len(t) // 2
    return t[:head] + "\n\n……（中间节选）……\n\n" + t[max(0, c - mid // 2):c + mid // 2] + "\n\n……（后部节选）……\n\n" + t[-tail:]


DIGEST_SYSTEM = """你是具有20年经验的建设工程评标专家与技术标知识工程师。你的任务是“消化”用户上传的招标案例/中标技术标，把它沉淀为可复用的结构化知识，用于优化后续同类技术标编制。必须只输出一个合法 JSON 对象，不要输出 Markdown 代码块、解释或前后缀。不得编造原文没有的数字、评分项或规范编号；原文未明确的内容写“原文未明确”。"""

DIGEST_SCHEMA = """请严格输出以下 JSON 结构（字段名不可改，全部中文内容）：
{
  "summary": "200~400字案例摘要：项目类型、规模、招标/评审特点、最值得借鉴的3~5点",
  "project_type": "building|municipal|farmland|power|environmental|epc|other 之一（按内容判断）",
  "tender_requirements": ["招标文件对技术标的硬性要求：页数上限、暗标/明标、字体字号行距、目录/页眉页脚限制、禁止事项等，逐条列出"],
  "scoring": [{"item": "评分项名称", "score": "分值（如15分或空）", "criteria": "评分标准要点"}],
  "outline": [{"chapter": "一级章节名称", "sections": ["二级小节1", "二级小节2"]}],
  "highlights": ["中标技术标/案例中最值得学习的高分写法，5~12条，具体可操作"],
  "reusable_points": [
    {"keywords": ["质量", "保证措施"], "point": "可直接复用的具体写作要点/句意（60~160字，含做法、参数、验收或量化指标）"}
  ],
  "hazards_special": ["案例中危大工程、超危大工程、特殊工艺、重难点清单"],
  "optimization_suggestions": ["对技术标智能编制平台的优化建议：目录、配页、写作提示词、知识库、审标规则等，3~8条，具体可执行"]
}
要求：
1. reusable_points 给 8~20 条，keywords 用 2~5 个常见章节标题词（如 施工部署、工程概况、主体结构、装饰装修、给排水、暖通、电气、质量保证、安全文明、危大工程、进度计划、资源配置、特殊工艺、成品保护、雨季施工等），确保后续能按章节标题匹配；
2. 优先提炼“评分标准如何对应写作内容”“中标技术标目录如何设置”“每个评分项怎么写能得高分”；
3. optimization_suggestions 要区分“本案例可借鉴做法”和“平台可落地优化动作”；
4. 只输出 JSON，不要输出任何 JSON 以外的文字。"""


def parse_digest_json(text: str) -> tuple:
    """解析大模型返回 JSON；返回 (dict, error_msg)。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    candidates = [raw]
    i, j = raw.find("{"), raw.rfind("}")
    if i >= 0 and j > i:
        candidates.append(raw[i:j + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj, ""
        except Exception:
            continue
    # 容错：去掉行尾逗号后再试一次
    if i >= 0 and j > i:
        try:
            fixed = re.sub(r",\s*([}\]])", r"\1", raw[i:j + 1])
            obj = json.loads(fixed)
            if isinstance(obj, dict):
                return obj, ""
        except Exception:
            pass
    return {}, "模型返回不是合法 JSON，已保留原文摘要，建议重新消化一次"


def digest_case(title: str, case_type: str, files: list, cfg: dict,
                selected_project_type: str = "") -> dict:
    """调用大模型消化上传案例。

    files: [(filename, bytes), ...]；cfg 为 OpenAI 兼容接口配置。
    返回 {digest, raw_text, raw_chars, source_files, usage, parse_error}。
    """
    if not (cfg and cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        raise RuntimeError("未配置大模型接口，无法自动消化案例；请先在左侧配置接口地址、模型名称和接口密钥")
    if not files:
        raise RuntimeError("请先上传至少一个案例文件（PDF / DOCX / TXT / MD）")
    parts, names, total = [], [], 0
    for fname, data in files:
        try:
            txt = parser.extract_text(fname, data, max_pages=220)
        except Exception as e:
            raise RuntimeError(f"读取《{fname}》失败：{e}")
        txt = (txt or "").strip()
        if not txt:
            continue
        names.append(fname)
        total += len(txt)
        parts.append(f"【文件：{fname}】\n{txt[:60000]}")
    if not parts:
        raise RuntimeError("上传文件中没有提取到可用文字（可能是扫描件 PDF），请先 OCR 或上传可复制文字的版本")
    combined = "\n\n".join(parts)
    sampled = sample_text(combined, max_chars=26000)
    ptype_hint = PROJECT_TYPES.get(selected_project_type, "自动识别") if selected_project_type else "自动识别"
    user = (f"【案例标题】{title}\n【资料类型】{case_type}\n【项目类型提示】{ptype_hint}\n"
            f"【原文总字数】约{total}字（以下为节选，最长26000字）\n\n{sampled}\n\n{DIGEST_SCHEMA}")
    msgs = [{"role": "system", "content": DIGEST_SYSTEM}, {"role": "user", "content": user}]
    usage = {}
    temp = 0.15
    try:
        temp = min(0.3, max(0.0, float(cfg.get("temperature", 0.15))))
    except Exception:
        pass
    text = llm.chat(cfg["base_url"], cfg["api_key"], cfg["model"], msgs,
                    temperature=temp, max_tokens=7000, timeout=240, usage_out=usage)
    obj, err = parse_digest_json(text)
    if not obj:
        digest = normalize_digest({"summary": text[:2000], "parse_error": err})
    else:
        digest = normalize_digest(obj)
    if selected_project_type and selected_project_type in PROJECT_TYPES:
        digest["project_type"] = selected_project_type
    return {"digest": digest, "raw_text": combined, "raw_chars": total,
            "source_files": names, "usage": usage, "parse_error": err}


# --------------------------------------------------------------------------- #
# 导出 / 导入 / 云端同步
# --------------------------------------------------------------------------- #
def export_payload() -> dict:
    rows = list_cases(include_deleted=True)
    cases = []
    for r in rows:
        c = {k: r.get(k) for k in _FIELDS if k != "digest_json"}
        c["digest"] = r.get("digest") or {}
        cases.append(c)
    return {"version": 1, "updated": _now(), "cases": cases}


def _merge_payload_into_local(payload: dict) -> int:
    """按 id + updated_at 合并远端/导入案例；较新版本覆盖，返回变更条数。"""
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not isinstance(cases, list):
        return 0
    init_db()
    changed = 0
    with _LOCK:
        con = _conn()
        try:
            for c in cases:
                if not isinstance(c, dict) or not c.get("id"):
                    continue
                cid = str(c["id"])
                old = con.execute("SELECT updated_at FROM cases WHERE id=?", (cid,)).fetchone()
                if old and int(c.get("updated_at") or 0) <= int(old["updated_at"] or 0):
                    continue
                digest = c.get("digest") if isinstance(c.get("digest"), dict) else normalize_digest({})
                vals = {
                    "id": cid,
                    "title": str(c.get("title") or "未命名案例")[:160],
                    "case_type": str(c.get("case_type") or ""),
                    "project_type": c.get("project_type") if c.get("project_type") in PROJECT_TYPES else "other",
                    "tags": str(c.get("tags") or "")[:300],
                    "source_files": str(c.get("source_files") or "")[:500],
                    "raw_chars": int(c.get("raw_chars") or 0),
                    "raw_excerpt": str(c.get("raw_excerpt") or "")[:6000],
                    "digest_json": json.dumps(normalize_digest(digest), ensure_ascii=False),
                    "summary": str(c.get("summary") or digest.get("summary") or "")[:2500],
                    "created_at": int(c.get("created_at") or _now()),
                    "updated_at": int(c.get("updated_at") or _now()),
                    "deleted": int(c.get("deleted") or 0),
                    "workspace_id": str(c.get("workspace_id") or ""),
                    "origin": str(c.get("origin") or "cloud"),
                }
                if old:
                    con.execute("UPDATE cases SET " + ",".join(f"{k}=?" for k in _FIELDS if k != "id") + " WHERE id=?",
                                [vals[k] for k in _FIELDS if k != "id"] + [cid])
                else:
                    con.execute("INSERT INTO cases (" + ",".join(_FIELDS) + ") VALUES (" + ",".join(["?"] * len(_FIELDS)) + ")",
                                [vals[k] for k in _FIELDS])
                changed += 1
            con.commit()
        finally:
            con.close()
    return changed


def import_payload(payload: dict) -> dict:
    """导入案例库 JSON（与本地合并，较新版本覆盖）。"""
    n = _merge_payload_into_local(payload)
    return {"imported": n, "total": count_cases()}


def sync_cloud(cfg: dict, timeout: int = 25) -> dict:
    """把本地案例库与 GitHub 私有仓库 cases/case_library.json 双向合并并回写。

    - 未配置/未启用云备份时返回 ok=False（本地 SQLite 仍可正常使用）；
    - 失败抛 RuntimeError（由页面提示），成功后本地即包含远端最新合并结果。
    """
    from core import gh_backup
    if not (cfg and cfg.get("on") and cfg.get("repo") and cfg.get("token")):
        return {"ok": False, "note": "未启用 GitHub 私有仓库备份：案例只保存在当前容器本地数据库，重启/重新部署后可能丢失。"}
    last_err = ""
    for attempt in range(2):
        remote_obj, remote_sha = gh_backup.fetch_generic_json(cfg, CLOUD_PATH, timeout=timeout)
        _merge_payload_into_local(remote_obj or {})
        payload = export_payload()
        # 判断是否需要回写：远端缺失/远端 updated 较旧/条目数不同/首次创建
        need_push = False
        if not remote_obj or not remote_sha:
            need_push = True
        else:
            remote_cases = {str(c.get("id")): c for c in (remote_obj.get("cases") or []) if isinstance(c, dict)}
            local_cases = {str(c.get("id")): c for c in payload.get("cases") or []}
            if set(remote_cases.keys()) != set(local_cases.keys()):
                need_push = True
            else:
                for cid, lc in local_cases.items():
                    rc = remote_cases.get(cid) or {}
                    if int(lc.get("updated_at") or 0) > int(rc.get("updated_at") or 0):
                        need_push = True
                        break
        if not need_push:
            return {"ok": True, "pushed": False, "local_count": count_cases(),
                    "note": f"已从云端同步案例库（共 {count_cases()} 个有效案例）"}
        try:
            gh_backup.push_generic_json(
                cfg, CLOUD_PATH, payload,
                message=f"chore: 同步技术标案例知识库（{count_cases()} 个有效案例）",
                sha=remote_sha, timeout=timeout)
            return {"ok": True, "pushed": True, "local_count": count_cases(),
                    "note": f"案例库已与云端同步（共 {count_cases()} 个有效案例）"}
        except RuntimeError as e:
            last_err = str(e)
            if "冲突" in last_err and attempt == 0:
                continue
            raise
    raise RuntimeError(last_err or "案例库云端同步失败")


# --------------------------------------------------------------------------- #
# 检索写作提示词可用的案例要点
# --------------------------------------------------------------------------- #
_CASE_TERMS = (
    "施工部署", "施工平面", "平面布置", "工程概况", "施工方法", "主要技术", "技术措施", "施工方案",
    "质量保证", "质量控制", "质量通病", "质量验收", "安全生产", "文明施工", "绿色施工", "施工进度",
    "进度计划", "工期保证", "资源配置", "施工机械", "机械设备", "试验检测", "仪器设备", "劳动力",
    "危大工程", "超危大", "专项方案", "特殊工艺", "非常规", "装配式", "防水", "钢结构", "幕墙",
    "给排水", "暖通", "通风", "电气", "电梯", "节能", "季节性施工", "雨季施工", "应急", "成本",
    "BIM", "总承包", "工程总承包", "高标准农田", "土地平整", "灌溉", "排水", "田间道路", "修复",
    "环保", "环境", "市政", "管网", "基坑", "模板", "脚手架", "起重吊装", "拆除", "暗挖", "顶管",
    "编制依据", "组织机构", "岗位职责", "管理制度", "成品保护", "测量", "桩基", "基础",
)


def _case_tokens(text: str) -> list:
    t = str(text or "")
    toks = [k for k in _CASE_TERMS if k in t]
    for seg in re.split(r"[\s、，,。；;（）()/与及和]+", t):
        s = seg.strip()
        for w in ("施工", "工程", "主要", "技术", "措施", "方案", "保证", "管理", "质量", "安全", "的", "及", "和"):
            s = s.replace(w, "")
        if 2 <= len(s) <= 8 and s not in toks:
            toks.append(s)
    return toks or [t.strip()[:4]]


def _rank_case_points(project_type: str, section_title: str, chapter_title: str = ""):
    """返回按相关度排序的候选 [(score, kind, case_title, text, idx)]；kind=point|highlight。"""
    try:
        cases = list_cases(include_deleted=False)
    except Exception:
        return []
    text = f"{chapter_title} {section_title}"
    tokens = _case_tokens(text)
    ptype = project_type or "other"
    scored = []
    for c in cases:
        cp = c.get("project_type") or "other"
        base = 2 if cp == ptype else (1 if cp in ("other", "") else 0)
        if base == 0 and ptype != "other":
            if {cp, ptype} <= {"building", "epc"}:
                base = 1
            else:
                continue
        digest = c.get("digest") or {}
        meta_txt = " ".join([str(c.get("title") or ""), str(c.get("tags") or ""), str(digest.get("summary") or ""),
                             " ".join(str(t) for t in (c.get("tags_list") or []))])
        meta_hits = sum(1 for tk in tokens if tk and tk in meta_txt)
        for idx, rp in enumerate(digest.get("reusable_points") or []):
            if not isinstance(rp, dict):
                continue
            kws = [str(k) for k in (rp.get("keywords") or []) if len(str(k)) >= 2]
            hits = sum(1 for k in kws if k in text)
            if hits <= 0 and meta_hits <= 0:
                continue
            # 同类型 + 关键词命中优先；若该案例元信息与章节标题高度匹配，可适度带入其要点
            if hits <= 0 and meta_hits < 2:
                continue
            point = str(rp.get("point") or "").strip()
            if not point:
                continue
            score = base * 2 + hits * 4 + meta_hits + (1 if cp == ptype else 0)
            scored.append((score, 0, "point", c.get("title", ""), point, idx))
        # 高分写法 highlights 作为补充经验（仅当标题有匹配词且案例同类型/元信息匹配）
        if meta_hits > 0 or any(k in text for k in _CASE_TERMS):
            for hi, h in enumerate(digest.get("highlights") or []):
                hs = str(h or "").strip()
                if not hs:
                    continue
                hhits = sum(1 for tk in tokens if tk and (tk in hs or tk in meta_txt))
                if hhits <= 0:
                    continue
                score = base * 2 + hhits * 2 + meta_hits
                if score > 2:
                    scored.append((score, 1, "highlight", c.get("title", ""), hs, hi))
    scored.sort(key=lambda x: (-x[0], x[1], x[5]))
    return scored


def points_for_section(project_type: str, section_title: str, chapter_title: str = "", limit: int = 6) -> list:
    """按项目类型 + 章节/小节标题关键词，检索案例库可复用写作要点（自动注入正文提示词）。"""
    scored = [x for x in _rank_case_points(project_type, section_title, chapter_title) if x[2] == "point"]
    out, seen = [], set()
    for _sc, _kindorder, _kind, ctitle, point, _idx in scored:
        key = point[:60]
        if key in seen:
            continue
        seen.add(key)
        out.append(f"（案例《{ctitle[:24]}》）{point}")
        if len(out) >= limit:
            break
    return out


def context_for_section(project_type: str, section_title: str, chapter_title: str = "", limit: int = 6) -> str:
    """比 points_for_section 更完整的经验上下文：可复用要点 + 高分写法亮点（供正文提示词注入）。"""
    ranked = _rank_case_points(project_type, section_title, chapter_title)
    out, seen, n_point = [], set(), 0
    for _sc, _ko, kind, ctitle, text, _idx in ranked:
        key = re.sub(r"\s+", "", text)[:48]
        if key in seen:
            continue
        seen.add(key)
        if kind == "highlight":
            # 高亮最多取 2 条，避免喧宾夺主
            if sum(1 for x in out if "高分写法" in x) >= 2:
                continue
            out.append(f"- 【高分写法】{text}（参考《{ctitle[:20]}》）")
        else:
            out.append(f"- 【可复用要点】{text}（参考《{ctitle[:20]}》）")
            n_point += 1
        if len(out) >= limit:
            break
    return "\n".join(out)


def points_for_chapter(project_type: str, chapter_title: str, limit: int = 5) -> list:
    return points_for_section(project_type, chapter_title, chapter_title, limit=limit)
