# -*- coding: utf-8 -*-
"""v1.16 法律/标准规范引用核验。

- 本地核验目录：data/standards_catalog.json（工标网 f.csres.com 核验整理）；
- 在线查询：http://f.csres.com/s.jsp?keyword=...（部署环境可联网时可用；vm 环境可能被网络策略阻断）；
- 生成正文“编制依据”类小节时，将核验目录注入提示词，要求模型只能引用目录内编号，避免编造/写错编号；
- UI 可对已生成正文逐条核验，给出“通过/需修正/未收录待人工核验/待补充编号”。
"""
import html
import json
import os
import re
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG_PATH = os.path.join(BASE_DIR, "data", "standards_catalog.json")
CSRES_SEARCH = "http://f.csres.com/s.jsp?keyword="
CSRES_SEARCH = CSRES_SEARCH


def load_catalog() -> dict:
    try:
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"laws": [], "standards": []}


def norm_code(code: str) -> str:
    """把各种写法规范为统一格式，如 gb/t13663.2-2018 → GB/T 13663.2-2018。"""
    s = str(code or "").strip().upper()
    s = s.replace("—", "-").replace("–", "-").replace("－", "-").replace("_", "-")
    s = re.sub(r"\s+", "", s)
    m = re.match(r"^(GB|JGJ|CJJ|SL|JTG)(/T|/Z)?([A-Z]?\d+(?:\.\d+)*)-(\d{4})$", s)
    if not m:
        return s
    pre, suf, body, year = m.groups()
    basic = f"{pre}{suf or ''} {body}-{year}"
    # 若目录中存在同义写法（如 SL631.1-2025 / SL 631.1-2025 → SL/T 631.1-2025），返回目录规范写法
    try:
        k = _key(basic)
        for row in load_catalog().get("standards", []):
            if _key(row.get("code")) == k:
                return str(row.get("code"))
            if any(_key(a) == k for a in row.get("alias", [])):
                return str(row.get("code"))
    except Exception:
        pass
    return basic


def _key(code: str) -> str:
    return re.sub(r"\s+", "", str(code or "").upper())


def _norm_title(t: str) -> str:
    s = str(t or "")
    s = re.sub(r"[《》\s　]", "", s)
    s = s.replace("（", "(").replace("）", ")")
    return s


def _build_index(cat: dict):
    idx = {}
    for row in cat.get("standards", []):
        c = row["code"]
        idx[_key(c)] = {"canonical": c, "row": row, "alias_hit": False}
        for a in row.get("alias", []):
            ak = _key(a)
            if ak and ak not in idx:
                idx[ak] = {"canonical": c, "row": row, "alias_hit": True}
    return idx


# 提取《名称》+ 标准编号，或独立编号
_TITLE_CODE_RE = re.compile(
    r"《([^》]{2,90})》\s*((?:GB|GB/T|JGJ|CJJ|SL|SL/T|SL/Z|JTG/T|JTG)\s*[A-Za-z]?\d[\d.]{0,12}\s*[-—–]\s*\d{4})",
    re.I)
_STANDALONE_RE = re.compile(
    r"(?<![A-Za-z0-9/])((?:GB|GB/T|JGJ|CJJ|SL|SL/T|SL/Z|JTG/T|JTG)\s*[A-Za-z]?\d[\d.]{0,12}\s*[-—–]\s*\d{4})",
    re.I)


def verify_text(text: str) -> list:
    """核验一段文本中的标准规范引用，返回逐条结果（字典列表）。"""
    cat = load_catalog()
    idx = _build_index(cat)
    out = []
    seen = set()
    src = str(text or "")
    for m in _TITLE_CODE_RE.finditer(src):
        raw_title, raw_code = m.group(1).strip(), m.group(2).strip()
        code = norm_code(raw_code)
        k = _key(code)
        if k in seen:
            continue
        seen.add(k)
        hit = idx.get(k)
        row = {
            "原文": f"《{raw_title}》{raw_code}",
            "识别编号": code,
            "原文名称": raw_title,
            "目录名称": "",
            "建议写法": "",
            "核验结果": "未收录（待人工核验）",
            "说明": "未在平台核验目录中找到该编号，请点击工标网链接人工复核",
            "工标网链接": CSRES_SEARCH + urllib.parse.quote(code),
        }
        if hit:
            c = hit["canonical"]
            canon = hit["row"]
            row["目录名称"] = canon.get("title", "")
            title_ok = _norm_title(raw_title) == _norm_title(canon.get("title", ""))
            alias_hit = hit["alias_hit"]
            if not title_ok and canon.get("title", ""):
                # 宽容：允许名称主体一致（去除括注/部分字样）
                rt = _norm_title(raw_title)
                ct = _norm_title(canon.get("title", ""))
                title_ok = rt in ct or ct in rt
            if c != code or alias_hit or not title_ok:
                row["核验结果"] = "需修正"
                reasons = []
                if c != code:
                    reasons.append(f"编号应为 {c}")
                if not title_ok:
                    reasons.append(f"名称应为《{canon.get('title', '')}》")
                row["说明"] = "；".join(reasons) + ("；" + canon.get("note", "") if canon.get("note") else "")
                row["建议写法"] = f"《{canon.get('title', raw_title)}》{c}"
                # 同编号仅名称有点差异（如空格）不判需修正
                if _norm_title(raw_title) == _norm_title(canon.get("title", "")) and c == code:
                    row["核验结果"] = "通过"
                    row["建议写法"] = row["原文"]
                    row["说明"] = ""
            else:
                row["核验结果"] = "通过"
                row["建议写法"] = f"《{canon.get('title', raw_title)}》{c}"
                row["说明"] = canon.get("note", "") or "编号与名称与平台核验目录一致"
        else:
            # 检查编号是否可映射到别名但大小写/斜杠写法不同（已由norm_code处理）
            pass
        out.append(row)

    # 独立编号（无《》名称）：只核验编号是否在目录
    for m in _STANDALONE_RE.finditer(src):
        raw_code = m.group(1).strip()
        code = norm_code(raw_code)
        k = _key(code)
        if k in seen:
            continue
        seen.add(k)
        hit = idx.get(k)
        row = {
            "原文": raw_code,
            "识别编号": code,
            "原文名称": "（未写标准名称）",
            "目录名称": "",
            "建议写法": "",
            "核验结果": "未收录（待人工核验）",
            "说明": "未写标准名称，且未在目录中找到该编号",
            "工标网链接": CSRES_SEARCH + urllib.parse.quote(code),
        }
        if hit:
            c = hit["canonical"]
            canon = hit["row"]
            row["目录名称"] = canon.get("title", "")
            if c != code or hit["alias_hit"]:
                row["核验结果"] = "需修正"
                row["建议写法"] = f"《{canon.get('title', '')}》{c}"
                row["说明"] = f"编号应写作 {c}；建议补充标准名称《{canon.get('title', '')}》"
            else:
                row["核验结果"] = "通过"
                row["建议写法"] = f"《{canon.get('title', '')}》{c}"
                row["说明"] = "编号与平台核验目录一致（建议同时写明标准名称）"
        out.append(row)

    # 目录中的标准名称出现但后面未跟编号 → 提示补充编号
    for st in cat.get("standards", []):
        title = st.get("title", "")
        base_title = re.sub(r"\s+", "", title)
        if base_title and base_title in re.sub(r"\s+", "", src):
            # 若文本里已有该编号则跳过
            if _key(st["code"]) in seen:
                continue
            raw_compact = re.sub(r"\s+", "", src)
            if re.search(re.escape(base_title) + r"[》\s]{0,4}" + re.escape(re.sub(r"\s+", "", st["code"])), raw_compact):
                continue
            out.append({
                "原文": f"《{title}》（未见编号）",
                "识别编号": st["code"],
                "原文名称": title,
                "目录名称": title,
                "建议写法": f"《{title}》{st['code']}",
                "核验结果": "待补充编号",
                "说明": "文中提及该标准名称但后面未写编号，建议补充完整编号",
                "工标网链接": CSRES_SEARCH + urllib.parse.quote(st["code"]),
            })
    return out


def verify_sections(sections: dict) -> tuple:
    """汇总核验多节正文，返回 (rows, summary_dict)。rows 带“小节”。"""
    rows = []
    for uid, item in (sections or {}).items():
        text = item.get("text", "") if isinstance(item, dict) else str(item or "")
        if not text.strip():
            continue
        for r in verify_text(text):
            rr = dict(r)
            rr["小节"] = str(uid)
            rows.append(rr)
    summ = {"通过": 0, "需修正": 0, "未收录（待人工核验）": 0, "待补充编号": 0}
    for r in rows:
        summ[r.get("核验结果", "")] = summ.get(r.get("核验结果", ""), 0) + 1
    return rows, summ


def catalog_block(limit: int = 45) -> str:
    """供写作提示词使用的标准规范核验库文本。"""
    cat = load_catalog()
    lines = []
    for st in cat.get("standards", [])[:limit]:
        lines.append(f"- 《{st.get('title', '')}》{st.get('code', '')}（{st.get('status', '现行')}）")
    laws = cat.get("laws", [])
    head = "【已核验法律法规及标准规范库（平台维护，仅可引用下列编号）】\n"
    head += "法律法规：《" + "》《".join(laws) + "》\n标准规范：\n"
    tail = "\n写作要求：编制依据/规范引用必须使用上述核验库中的准确编号与名称，不得编造或改写编号；库中未收录的规范只写规范名称，不写编号，或注明“以招标文件及现行有效版本为准”。"
    return head + "\n".join(lines) + tail


def lookup_csres(code: str, timeout: int = 8) -> list:
    """到工标网查询标准编号（返回列表；网络不可用时抛 RuntimeError）。"""
    code = norm_code(code)
    url = CSRES_SEARCH + urllib.parse.quote(code)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Accept-Language": "zh-CN,zh;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(200000)
    except Exception as e:
        raise RuntimeError(f"无法连接工标网：{e}")
    text = None
    for enc in ("gb18030", "utf-8"):
        try:
            text = raw.decode(enc, errors="replace")
            break
        except Exception:
            continue
    if not text:
        return []
    # 简单解析表格中的“标准编号/名称/部门/实施日期/状态”
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, flags=re.S | re.I):
        tds = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        if len(tds) >= 4:
            code_cell = tds[0]
            if re.search(r"(GB|JGJ|CJJ|SL|JTG)", code_cell, re.I) and re.search(r"\d{4}", code_cell):
                rows.append({
                    "编号": code_cell,
                    "名称": tds[1],
                    "发布部门": tds[2] if len(tds) > 2 else "",
                    "实施日期": tds[3] if len(tds) > 3 else "",
                    "状态": tds[4] if len(tds) > 4 else "",
                })
    return rows
