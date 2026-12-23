# -*- coding: utf-8 -*-
"""导出 Word 后转 PDF 核对实际页数：超限自动压缩重转（最多3次），失败交人工。

说明：
- 云主机/Streamlit Cloud 需安装 LibreOffice（仓库根目录 packages.txt 已声明 libreoffice-writer 与中文字体）；
- 本模块只操作导出副本 export_sections，不修改会话正文和磁盘/云端缓存；
- 成功校验前不触发缓存清理，避免用户重跑浪费 token。
"""
import copy
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed


def converter_available() -> bool:
    return bool(shutil.which("soffice") or shutil.which("libreoffice"))


def convert_docx_to_pdf(docx_bytes: bytes, timeout: int = 240) -> tuple:
    """返回 (pdf_bytes | None, error_msg)。自动寻找 LibreOffice 并隔离 HOME 配置目录。"""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None, "当前运行环境未安装 LibreOffice，无法自动转 PDF 核对页数，请人工核对或联系管理员安装 libreoffice-writer 与中文字体"
    tmp = tempfile.mkdtemp(prefix="tbpdf_")
    try:
        src = os.path.join(tmp, "techbid.docx")
        with open(src, "wb") as f:
            f.write(docx_bytes)
        env = dict(os.environ)
        env["HOME"] = tmp
        env.setdefault("LANG", "zh_CN.UTF-8")
        cmd = [exe, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", tmp, src]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env)
        pdfs = [x for x in os.listdir(tmp) if x.lower().endswith(".pdf")]
        if not pdfs:
            err = (proc.stderr or proc.stdout or b"").decode("utf-8", "ignore")[:300]
            return None, f"LibreOffice 转 PDF 失败（退出码{proc.returncode}）：{err or '未生成 PDF 文件'}"
        with open(os.path.join(tmp, pdfs[0]), "rb") as f:
            data = f.read()
        if not data:
            return None, "PDF 转换结果为空"
        return data, ""
    except subprocess.TimeoutExpired:
        return None, f"转 PDF 超时（超过 {timeout} 秒），已交人工处理"
    except Exception as e:
        return None, f"转 PDF 异常：{str(e)[:200]}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def count_pdf_pages(pdf_bytes: bytes) -> int:
    try:
        import fitz
    except Exception:
        import pymupdf as fitz
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return len(doc)
    finally:
        doc.close()


def _condense_export_sections(project, plan, sections, excess_pages, cfg, max_calls=18) -> dict:
    """按超限页数挑选最长的小节，仅压缩导出副本，尽量少调用大模型并保住关键内容。"""
    from core import writer
    sections2 = copy.deepcopy(sections)
    # 粗估每页有效正文约 680 字（表格与标题占页），预留 10% 余量
    needed_chars = max(300, int(excess_pages * 680 * 1.10))
    items = []
    for ch in plan.get("chapters", []):
        for u in ch.get("units", []):
            uid = u.get("id")
            txt = ((sections2.get(uid) or {}).get("text") or "")
            if len(txt) >= 500:
                items.append((len(txt), ch, u, uid, txt))
    if not items:
        return sections2
    items.sort(key=lambda x: -x[0])
    selected, cum = [], 0
    for row in items:
        if cum >= needed_chars or len(selected) >= max_calls:
            break
        selected.append(row)
        cum += max(100, row[0] * 0.25)  # 单次大致可压缩 25%
    if not selected:
        return sections2
    # 依据选中正文总字数按比例分配压缩量，确保压缩后实际减少量≥needed_chars
    total_sel = sum(r[0] for r in selected)
    reduce_ratio = min(0.45, max(0.08, needed_chars * 1.15 / max(1, total_sel)))
    if not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model")):
        return sections2

    def work(row):
        ln, ch, u, uid, txt = row
        target = max(320, int(ln * (1 - reduce_ratio)))
        try:
            new_txt = writer.condense_section_text(project, ch, u, txt, target, cfg)
            if new_txt and len(new_txt) < len(txt) * 0.96:
                return uid, new_txt, None
            return uid, None, "未明显缩短"
        except Exception as e:
            return uid, None, str(e)[:120]

    try:
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(work, r) for r in selected]
            for fut in as_completed(futs):
                uid, new_txt, err = fut.result()
                if new_txt:
                    item = dict(sections2.get(uid) or {})
                    item["text"] = new_txt
                    item["page_condensed"] = True
                    sections2[uid] = item
    except Exception:
        pass
    return sections2


def export_with_page_check(project: dict, plan: dict, sections: dict, cfg: dict,
                           build_fn, audit_fix_fn, max_attempts: int = 3,
                           company_names=None, person_names=None,
                           progress_cb=None) -> dict:
    """构建 Word → 审标自动修正 → 转 PDF 数页数 → 超限压缩重转，最多 max_attempts 次。

    返回 dict：
      docx: bytes（最后一次的 Word，供下载/交人工）
      pdf: bytes 或 None（成功转出的 PDF，供下载）
      ok: bool（页面校验是否通过；未设限时视为通过）
      manual: bool（是否因转换失败/3次仍超限需人工处理）
      pages / page_limit / attempts: 校验记录
      report: 最后一次审标报告
      sections_used: 导出用副本（成功压缩时与原文不同，但不会回写会话）
      message: 中文结果说明
    """
    limit = plan.get("page_limit") if plan.get("page_limited") else None
    try:
        limit = int(limit) if limit else None
    except Exception:
        limit = None
    is_dark = bool(project.get("is_dark", True))
    export_sections = copy.deepcopy(sections)
    attempts = []
    last_docx, last_pdf, last_report = b"", None, {}
    message = ""
    ok, manual = True, False

    for attempt in range(1, max_attempts + 1):
        if progress_cb:
            try:
                progress_cb(f"第 {attempt}/{max_attempts} 次生成 Word 并核对页数…")
            except Exception:
                pass
        raw = build_fn(project, plan, export_sections, include_tables=True)
        fixed, report = audit_fix_fn(raw, project, is_dark=is_dark, company_names=company_names,
                                     person_names=person_names, page_limit=limit)
        last_docx, last_report = fixed, report
        try:
            est_chars = sum(len((v or {}).get("text", "") if isinstance(v, dict) else str(v))
                            for v in export_sections.values())
        except Exception:
            est_chars = 0
        if not limit:
            record = {"attempt": attempt, "pages": None, "limit": None, "chars": est_chars,
                      "status": "无需页数校验"}
            attempts.append(record)
            message = "招标文件未设技术标页数上限，已跳过 PDF 页数上限校验。"
            ok, manual = True, False
            break
        pdf, err = convert_docx_to_pdf(fixed)
        if not pdf:
            record = {"attempt": attempt, "pages": None, "limit": limit, "chars": est_chars,
                      "status": "转PDF失败", "error": err}
            attempts.append(record)
            last_pdf = None
            ok, manual = False, True
            message = f"Word 已生成，但无法自动转 PDF 核对页数（{err}）。已保留全部缓存与 Word 供人工核对，未清理缓存。"
            break
        pages = count_pdf_pages(pdf)
        last_pdf = pdf
        record = {"attempt": attempt, "pages": pages, "limit": limit, "chars": est_chars,
                  "status": "通过" if pages <= limit else "超出限值"}
        attempts.append(record)
        if progress_cb:
            try:
                progress_cb(f"第 {attempt} 次实际页数：{pages} 页（限 {limit} 页）")
            except Exception:
                pass
        if pages <= limit:
            low = pages < max(1, int(limit * 0.62))
            record["status"] = "通过（页数偏少，建议补充）" if low else "通过"
            ok, manual = True, False
            message = (f"PDF 页数校验通过：实际 {pages} 页，限 {limit} 页。"
                       + (" 注意：页数明显偏少，建议适当补充内容提高技术标完整性。" if low else ""))
            break
        if attempt >= max_attempts:
            ok, manual = False, True
            message = (f"已自动压缩并重转 {max_attempts} 次，实际页数仍为 {pages} 页，超过限值 {limit} 页。"
                       "已停止自动压缩并保留缓存与 Word/PDF，请人工删减后重新导出。")
            break
        # 准备下一轮：仅压缩导出副本，不改会话和缓存
        excess = pages - int(limit * 0.97)
        next_sections = _condense_export_sections(project, plan, export_sections, excess, cfg)
        if next_sections == export_sections:
            ok, manual = False, True
            no_api = not (cfg.get("api_key") and cfg.get("base_url") and cfg.get("model"))
            why = "未配置大模型改写接口，无法自动压缩改写" if no_api else "自动压缩改写未产生有效缩短（接口异常或正文过短）"
            message = (f"PDF 页数校验未通过：实际 {pages} 页，超过限值 {limit} 页；{why}，已停止重复转换并保留全部缓存与 Word/PDF，"
                       "请人工删减后重新导出。")
            break
        export_sections = next_sections
        if progress_cb:
            try:
                progress_cb(f"页数超过限值，已按比例压缩导出副本，准备第 {attempt + 1} 次重转…")
            except Exception:
                pass

    return {"docx": last_docx, "pdf": last_pdf, "ok": ok, "manual": manual,
            "pages": attempts[-1].get("pages") if attempts else None,
            "page_limit": limit, "attempts": attempts, "report": last_report,
            "sections_used": export_sections, "message": message}
