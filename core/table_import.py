# -*- coding: utf-8 -*-
"""v1.17 资源表批量导入：图片 OCR、粘贴文本解析、AI 辅助整理、重复行过滤。

支持资源表：mech（施工设备）、instruments（试验检测仪器）、labor（劳动力计划）、targets（目标分解）。
"""
import json
import os
import re
import shutil
import subprocess

# 表头常见别名（用于识别/跳过表头行）
_HEADER_WORDS = ("序号", "设备名称", "仪器设备名称", "工种", "型号规格", "数量", "国别产地",
                 "制造年份", "额定功率", "生产能力", "用于施工部位", "备注", "用途", "高峰人数",
                 "施工准备", "目标维度", "分解指标")


def _norm(v) -> str:
    s = str(v if v is not None else "").strip().lower()
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"\s+", "", s)
    return s


def _clean_cell(v) -> str:
    s = str(v if v is not None else "").strip()
    s = s.strip("|").strip()
    s = re.sub(r"\s+", " ", s)
    return s


def _is_separator(line: str) -> bool:
    return bool(re.match(r"^[\s|+\-:—–_=]+$", line or ""))


def _is_header(parts: list, columns: list) -> bool:
    joined = "".join(_norm(x) for x in parts)
    if not joined:
        return True
    hits = sum(1 for w in _HEADER_WORDS if _norm(w) in joined)
    col_hits = sum(1 for c in columns if _norm(c) and _norm(c) in joined)
    return col_hits >= max(2, len(columns) // 2) or (hits >= 3 and not re.search(r"\d", joined))


def _split_line(line: str) -> list:
    line = line.strip()
    if not line:
        return []
    if "|" in line:
        parts = [p.strip() for p in line.strip("|").split("|")]
    elif "\t" in line:
        parts = [p.strip() for p in line.split("\t")]
    elif re.search(r"\s{2,}", line):
        parts = [p.strip() for p in re.split(r"\s{2,}", line)]
    else:
        parts = [p.strip() for p in line.split()]
    return [_clean_cell(p) for p in parts if _clean_cell(p) != ""]


def _parse_numeric_row(parts: list, columns: list) -> list:
    """把设备/仪器表一行解析为与 columns 等长的列表。"""
    n = len(columns)
    parts = [p for p in parts if p != ""]
    if not parts:
        return []
    # 去掉独立序号（仅当不是唯一内容时）
    if len(parts) > 2 and re.fullmatch(r"\d+[.、]?", parts[0]):
        parts = parts[1:]
    # 表头别名（如“设备名称”）不当作数据
    if any(_norm(parts[0]) == _norm(h) for h in _HEADER_WORDS) and len(parts) < 3:
        return []
    if len(parts) < 2:
        return []
    # 第 2 列与第 3 列（名称/型号）合并缺失容错：不足则补空，超出则把多余文本并入“生产能力/用途”列
    row = [""] * n
    if n <= 2:
        row[:len(parts)] = parts[:n]
    elif len(parts) <= n - 1:
        # 不含序号列：列 1.. 对齐
        for i, v in enumerate(parts[: n - 1], start=1):
            row[i] = v
    elif len(parts) == n:
        # 可能含序号列，或正好完整（无序号）
        if str(parts[0]).strip().isdigit():
            row[:] = parts
        else:
            row[0] = ""
            row[1:] = parts[1:n]
            # 第一个非序号列应是名称；如果首列是名称，则前面错位
            if _norm(parts[0]) and not _norm(parts[0]).isdigit():
                row[1:] = parts[: n - 1]
    else:
        # 超出：把第 n-2 列之后的都并入倒数第二列（用途/产能）
        head = parts[: n - 2]
        tail = parts[n - 2:]
        row[:len(head)] = head
        row[n - 2] = " ".join(tail[: max(1, len(tail) - 1)])
        row[n - 1] = tail[-1] if len(tail) > 1 else ""
    if n > 0 and columns[0] == "序号":
        idx = row[0]
        if str(idx).strip().isdigit():
            row[0] = int(str(idx).strip())
        else:
            row[0] = ""
    # 常见数字列转 int/float 字符串
    for ci, col in enumerate(columns):
        if col in ("数量", "制造年份", "已使用台时数", "额定功率（KW）") and re.fullmatch(r"-?\d+(?:\.\d+)?", str(row[ci]).strip()):
            num = float(row[ci])
            row[ci] = int(num) if num.is_integer() else num
    # 必须至少有名称
    if n > 1 and not str(row[1]).strip():
        return []
    return row


def _parse_labor_row(parts: list, columns: list) -> list:
    n = len(columns)
    if len(parts) < 2:
        return []
    trade = str(parts[0]).strip()
    rest = parts[1:]
    nums = []
    for x in rest:
        sx = str(x).strip()
        m = re.fullmatch(r"(\d+)\s*人?", sx)
        if m:
            nums.append(int(m.group(1)))
        elif re.fullmatch(r"[\d.]+", sx):
            nums.append(int(float(sx)))
    if not nums:
        return []
    stages = n - 2
    row = [""] * n
    row[0] = trade
    vals = nums[:stages]
    # 若提供的数字正好是 stages+1（含高峰人数），前 stages 个为各阶段，最后一个为高峰人数
    if len(nums) >= stages + 1:
        vals = nums[:stages]
        peak = nums[stages]
    else:
        peak = max(vals) if vals else 0
    for i, v in enumerate(vals[:stages]):
        row[i + 1] = v
    for i in range(len(vals), stages):
        row[i + 1] = 0
    row[n - 1] = peak
    return row


def _parse_target_row(parts: list, columns: list) -> list:
    n = len(columns)
    if len(parts) < n:
        return []
    return [str(x).strip() for x in parts[:n]]


def parse_text_rows(text: str, key: str, columns: list) -> list:
    """把粘贴文本/OCR 文本解析为表格行（确定性解析，不调用大模型）。"""
    rows = []
    for raw_line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line or _is_separator(line):
            continue
        parts = _split_line(line)
        if not parts or _is_header(parts, columns):
            continue
        if key in ("mech", "instruments"):
            row = _parse_numeric_row(parts, columns)
        elif key == "labor":
            row = _parse_labor_row(parts, columns)
        elif key == "targets":
            row = _parse_target_row(parts, columns)
        else:
            row = _parse_numeric_row(parts, columns)
        if row:
            # 去掉因逗号分隔产生的尾部标点
            row = [str(x).strip().rstrip("；;，,") if isinstance(x, str) else x for x in row]
            rows.append(row)
    return rows


def _ai_extract_rows(text: str, key: str, columns: list, cfg: dict) -> list:
    """复杂格式（多行合并、列错位）时调用轻量模型整理为 JSON 行。"""
    if not (cfg and cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        return []
    try:
        from core import llm
    except Exception:
        return []
    prompt = (f"请把下面这段资源表文字整理成 JSON 二维数组（只输出 JSON，不要 Markdown）。表头列顺序固定为：{json.dumps(columns, ensure_ascii=False)}。"
              "每一行必须与表头列数一致；原文没有的列填空字符串；序号列留空；数量等数字用数字类型。"
              "无法识别的说明行直接忽略。\n\n【原始文字】\n" + str(text or "")[:12000])
    try:
        model = cfg.get("fast_model") if (cfg.get("tier_enabled") and cfg.get("fast_model")) else cfg.get("model")
        raw = llm.chat(cfg["base_url"], cfg["api_key"], model, [
            {"role": "system", "content": "你是严谨的表格数据整理助手，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ], temperature=0.0, max_tokens=2400, timeout=90)
    except Exception:
        return []
    m = re.search(r"\[.*\]", raw or "", flags=re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            row = [item.get(c, "") for c in columns]
        elif isinstance(item, list):
            row = list(item)[: len(columns)]
            row += [""] * (len(columns) - len(row))
        else:
            continue
        if len(columns) > 1 and not str(row[1]).strip():
            continue
        out.append([_clean_cell(x) if isinstance(x, str) else x for x in row])
    return out


def parse_rows(text: str, key: str, columns: list, cfg: dict = None, use_ai: bool = False) -> dict:
    """解析文本为行。返回 {"rows": [...], "source": "规则解析"/"AI整理", "error": ""}。"""
    txt = str(text or "").strip()
    if not txt:
        return {"rows": [], "source": "", "error": "请先粘贴表格文字或上传图片识别。"}
    rows = parse_text_rows(txt, key, columns)
    if use_ai and cfg:
        ai_rows = _ai_extract_rows(txt, key, columns, cfg)
        if ai_rows:
            return {"rows": ai_rows, "source": "AI整理", "error": ""}
    if not rows:
        return {"rows": [], "source": "规则解析",
                "error": "未能自动识别出数据行。请检查每行是否包含名称与内容（列之间用空格、制表符或竖线分隔），或勾选“用 AI 整理复杂格式”。"}
    return {"rows": rows, "source": "规则解析", "error": ""}


def _row_key(row: list, key: str, columns: list) -> str:
    vals = list(row or [])
    vals += [""] * (len(columns) - len(vals))

    def cell(i):
        return _norm(vals[i]) if i < len(vals) else ""

    if key in ("mech", "instruments", "labor"):
        name = cell(1) if key != "labor" else cell(0)
        if key == "labor":
            return name
        model = cell(2)
        return f"{name}||{model}" if model else name
    if key == "targets":
        return cell(0)
    return "||".join(cell(i) for i in range(min(3, len(columns))))


def display_name(row: list, key: str, columns: list) -> str:
    vals = list(row or []) + [""] * (len(columns) - len(row))
    if key == "labor":
        return str(vals[0] or "（未命名）")
    if key == "targets":
        return str(vals[0] or "（未命名）")
    name = str(vals[1] or "（未命名）")
    model = str(vals[2] or "").strip()
    return f"{name} {model}".strip()


def merge_rows(existing_rows: list, new_rows: list, key: str, columns: list) -> tuple:
    """把新行合并到已有表，按表类型自动去重。返回 (合并后全部行, 新增行, 重复行列表)。

    - 已有重复键的跳过并在 duplicates 中返回，便于界面提示；
    - 自动重整序号列；
    - 若已有表为空，也会做表内自身去重（防止一次粘贴里重复）。
    """
    n = len(columns)
    merged = []
    seen = {}
    for r in existing_rows or []:
        row = list(r or []) + [""] * max(0, n - len(r or []))
        row = row[:n]
        k = _row_key(row, key, columns)
        if k in seen:
            # 已有表自身若已重复，保留一条
            continue
        seen[k] = len(merged)
        merged.append(row)
    added = []
    dups = []
    for r in new_rows or []:
        row = list(r or []) + [""] * max(0, n - len(r or []))
        row = row[:n]
        k = _row_key(row, key, columns)
        if not k.replace("|", "").strip():
            continue
        if k in seen:
            dups.append({"name": display_name(row, key, columns), "reason": "与表中已有内容重复"})
            continue
        seen[k] = len(merged)
        merged.append(row)
        added.append(row)
    # 重新编号
    if columns and columns[0] == "序号":
        for i, row in enumerate(merged, 1):
            row[0] = i
    return merged, added, dups


def ocr_image(data: bytes, lang: str = "chi_sim+eng") -> str:
    """识别表格截图/照片中的文字。优先 pytesseract；未安装时调用系统 tesseract；均不可用抛 RuntimeError。"""
    if not data:
        raise RuntimeError("图片为空，请重新上传。")
    text = ""
    # 预处理：灰度 + 适当放大，提升截图小字识别率
    try:
        from PIL import Image, ImageOps
        import io
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("L")
        w, h = img.size
        if max(w, h) < 2200:
            scale = min(2.2, 2200.0 / max(w, h))
            img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()
    except Exception:
        png = data
    try:
        import pytesseract  # type: ignore
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(png))
        text = pytesseract.image_to_string(img, lang=lang, config="--psm 6")
    except Exception:
        text = ""
    if not text.strip():
        exe = shutil.which("tesseract")
        if not exe:
            raise RuntimeError("当前运行环境未安装图片文字识别组件（tesseract）。请先用文字粘贴方式，或联系管理员在 packages.txt 安装 tesseract-ocr 与 chi_sim 语言包。")
        try:
            proc = subprocess.run([exe, "stdin", "stdout", "-l", lang, "--psm", "6"],
                                  input=png, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
            text = proc.stdout.decode("utf-8", errors="replace")
        except Exception as e:
            raise RuntimeError(f"图片文字识别失败：{str(e)[:160]}")
    # 清理 OCR 常见噪点
    lines = []
    for ln in str(text or "").splitlines():
        ln = ln.replace("｜", "|").replace("—", "-").strip()
        ln = re.sub(r"[ \t]{2,}", "  ", ln)
        if ln:
            lines.append(ln)
    out = "\n".join(lines).strip()
    if not out:
        raise RuntimeError("未从图片中识别到文字。请上传清晰、正向的表格截图，或直接复制文字粘贴到下方输入框。")
    return out
