# -*- coding: utf-8 -*-
"""CAD 图纸文字提取小助手（本地运行，Windows + AutoCAD 2022）。

作用：递归扫描指定文件夹中的所有 .dwg 文件，调用本机 AutoCAD 自带的
accoreconsole.exe（无界面核心控制台，不会弹出 AutoCAD 窗口），逐张图纸
提取全部文字（TEXT / MTEXT / ATTRIB / ATTDEF，含图层），打包成一个
“*_图纸文本包.zip”，上传到「技术标智能编制平台 → ③ 图纸分析」即可像
PDF 图纸一样生成图纸目录、设计参数与 AI 图纸会审要点，无需人工转 PDF。

用法：
    python cad_text_agent.py "D:\\标"
    python cad_text_agent.py "D:\\标" -o "D:\\标\\金融学院_图纸文本包.zip"
    python cad_text_agent.py "D:\\标" --accore "D:\\cad\\AutoCAD 2022\\accoreconsole.exe"
    python cad_text_agent.py "D:\\标" --workers 2

输出 zip 结构：
    manifest.json                          # 提取清单（文件、行数、状态、耗时）
    CAD_215、216/建筑/xxx.txt              # 每张图纸一个 UTF-8 文本，行格式：类型\t图层\t文字
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

VERSION = 1

LISP_SRC = r'''(defun dumptext (outfile / f e d typ lay txt)
  (setq f (open outfile "w"))
  (setq e (entnext))
  (while e
    (setq d (entget e))
    (setq typ (cdr (assoc 0 d)))
    (if (member typ '("TEXT" "MTEXT" "ATTRIB" "ATTDEF"))
      (progn
        (setq txt (cdr (assoc 1 d)))
        (setq lay (cdr (assoc 8 d)))
        (if (null txt) (setq txt ""))
        (setq txt (vl-string-translate "\r\n" "  " txt))
        (write-line (strcat typ "\t" (if lay lay "") "\t" txt) f)
      )
    )
    (setq e (entnext e))
  )
  (close f)
  (princ "\nCADTEXT_DONE\n")
  (princ)
)'''

SCR_TEMPLATE = '''(setvar "SECURELOAD" 0)
(load "{lsp}")
(dumptext "{out}")
_.QUIT
_Y
'''


def find_accoreconsole(explicit=None):
    """定位 accoreconsole.exe：参数 > 常见安装位置 > PATH。"""
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        raise SystemExit(f"指定的 accoreconsole.exe 不存在：{explicit}")
    cands = []
    w = shutil.which("accoreconsole")
    if w:
        cands.insert(0, w)
    for drv in ("C", "D", "E", "F"):
        for root in (f"{drv}:\\cad", f"{drv}:\\Program Files\\Autodesk", f"{drv}:\\Program Files (x86)\\Autodesk"):
            if not os.path.isdir(root):
                continue
            try:
                for name in os.listdir(root):
                    low = name.lower()
                    if low.startswith("autocad") or low.startswith("accore"):
                        cands.append(os.path.join(root, name, "accoreconsole.exe"))
            except OSError:
                pass
        cands.append(f"{drv}:\\cad\\AutoCAD 2022\\accoreconsole.exe")
    for c in cands:
        if os.path.isfile(c):
            return c
    raise SystemExit("未找到 accoreconsole.exe（AutoCAD 核心控制台）。请确认本机已安装 AutoCAD（2016 及以上），"
                     "或用 --accore 指定 accoreconsole.exe 的完整路径。")


def collect_dwgs(root):
    out = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            if fn.lower().endswith(".dwg") and not fn.startswith("~$"):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


def strip_lines(raw_text):
    """解析 AutoCAD 导出的 ‘类型\\t图层\\t文字’，清洗后返回文字行列表。"""
    lines = []
    for ln in raw_text.splitlines():
        if not ln.strip():
            continue
        parts = ln.split("\t", 2)
        if len(parts) == 3:
            typ, lay, txt = parts
        elif len(parts) == 2:
            typ, lay, txt = parts[0], parts[1], ""
        else:
            typ, lay, txt = "", "", parts[0]
        txt = txt.replace("\x00", "").strip()
        if not txt:
            continue
        lines.append((typ.strip(), lay.strip(), txt))
    return lines


def run_one(accore, dwg_path, rel_path, lsp_path, work_root, idx):
    """调用 accoreconsole 提取单张 DWG 的文字；返回 (rel, lines|None, err, secs)。"""
    t0 = time.time()
    tag = f"{idx:03d}_{os.getpid()}_{threading.get_ident() % 100000}"
    out_txt = os.path.join(work_root, f"{tag}.txt")
    if os.path.exists(out_txt):
        os.remove(out_txt)
    scr_path = os.path.join(work_root, f"{tag}.scr")
    with open(scr_path, "w", encoding="ascii", errors="ignore") as f:
        f.write(SCR_TEMPLATE.format(lsp=lsp_path.replace("\\", "/"), out=out_txt.replace("\\", "/")))
    err = ""
    try:
        subprocess.run([accore, "/i", dwg_path, "/s", scr_path], cwd=work_root,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        err = "超时(300s)"
    except Exception as e:  # noqa
        err = f"调用失败：{e}"
    lines = None
    if os.path.exists(out_txt):
        try:
            raw = open(out_txt, "r", encoding="gbk", errors="replace").read()
            lines = strip_lines(raw)
        except Exception as e:  # noqa
            err = err or f"读取失败：{e}"
    else:
        err = err or "未生成文本（可能图纸损坏或加密）"
    for p in (out_txt, scr_path):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    return rel_path, lines, err, time.time() - t0


def main(argv=None):
    ap = argparse.ArgumentParser(description="CAD 图纸文字提取小助手：批量把 DWG 变成技术标平台可读的图纸文本包")
    ap.add_argument("input", nargs="?", help="图纸文件夹（递归扫描其中所有 .dwg）")
    ap.add_argument("-o", "--output", help="输出 zip 路径（默认：图纸文件夹同级目录下 <文件夹名>_图纸文本包.zip）")
    ap.add_argument("--accore", help="accoreconsole.exe 完整路径（默认自动查找）")
    ap.add_argument("--workers", type=int, default=1, help="并行提取的图纸数（默认 1，稳妥；内存大可设 2）")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 张（调试用）")
    ap.add_argument("--reuse", action="store_true", help="复用输出目录内已提取的文本（断点续跑）")
    args = ap.parse_args(argv)

    if not args.input:
        try:
            args.input = input("请输入图纸文件夹路径：").strip().strip('"')
        except EOFError:
            raise SystemExit("未提供图纸文件夹")
    root = os.path.abspath(args.input)
    if not os.path.isdir(root):
        raise SystemExit(f"文件夹不存在：{root}")

    accore = find_accoreconsole(args.accore)
    dwgs = collect_dwgs(root)
    if args.limit:
        dwgs = dwgs[: args.limit]
    if not dwgs:
        raise SystemExit(f"在 {root} 下没有找到 .dwg 文件")
    base = root
    print(f"CAD 图纸文字提取小助手 v{VERSION}")
    print(f"图纸文件夹：{root}")
    print(f"提取引擎  ：{accore}")
    print(f"发现 DWG  ：{len(dwgs)} 个，并行数 {max(1, args.workers)}")

    work_root = tempfile.mkdtemp(prefix="cadtext_")
    lsp_path = os.path.join(work_root, "cadtext_extract.lsp")
    with open(lsp_path, "w", encoding="ascii", errors="ignore") as f:
        f.write(LISP_SRC)
    texts_dir = os.path.join(work_root, "texts")
    os.makedirs(texts_dir, exist_ok=True)

    if not args.output:
        parent = os.path.dirname(root.rstrip("\\/"))
        args.output = os.path.join(parent, os.path.basename(root.rstrip("\\/")) + "_图纸文本包.zip")
    out_zip = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_zip), exist_ok=True)

    rels = [os.path.relpath(p, base).replace("\\", "/") for p in dwgs]
    manifest_files = [None] * len(dwgs)
    done = 0
    t_all = time.time()

    def work(i_p):
        i, p, rel = i_p
        txt_path = os.path.join(texts_dir, rel[:-4] + ".txt")
        if args.reuse and os.path.isfile(txt_path):
            n = sum(1 for _ in open(txt_path, "r", encoding="utf-8", errors="ignore"))
            return i, rel, n, "", 0.0, True
        rel_o, lines, err, secs = run_one(accore, p, rel, lsp_path, work_root, i + 1)
        n = 0
        os.makedirs(os.path.dirname(txt_path), exist_ok=True)
        if lines is not None:
            with open(txt_path, "w", encoding="utf-8") as f:
                for typ, lay, txt in lines:
                    f.write(f"{typ}\t{lay}\t{txt}\n")
            n = len(lines)
            err = "" if n > 0 else (err or "未提取到文字")
        else:
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write("")
        return i, rel, n, err, secs, False

    jobs = [(i, p, r) for i, (p, r) in enumerate(zip(dwgs, rels))]
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = [ex.submit(work, j) for j in jobs]
        for fut in as_completed(futs):
            i, rel, n, err, secs, reused = fut.result()
            done += 1
            status = "OK  " if not err else "FAIL"
            tail = "（复用）" if reused else f"（{secs:.1f}s）"
            print(f"[{done}/{len(dwgs)}] {status} {rel}  文字 {n} 行 {tail}" + (f"  {err}" if err else ""), flush=True)
            manifest_files[i] = {"dwg": rel, "txt": rel[:-4] + ".txt", "lines": n,
                                 "status": "ok" if not err else "failed", "error": err,
                                 "seconds": round(secs, 1)}

    ok_n = sum(1 for m in manifest_files if m and m["status"] == "ok")
    bad_n = len(manifest_files) - ok_n
    manifest = {
        "tool": "cad_text_agent", "version": VERSION,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source_root": root, "accoreconsole": accore,
        "dwg_count": len(dwgs), "ok_count": ok_n, "failed_count": bad_n,
        "description": "AutoCAD accoreconsole 批量提取的 DWG 全文文本包；行格式：类型\\t图层\\t文字。"
                       "上传到技术标智能编制平台「③ 图纸分析」即可生成图纸目录、设计参数与 AI 图纸要点。",
        "files": manifest_files,
    }
    tmp_zip = out_zip + ".tmp"
    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        for dirpath, _dirs, files in os.walk(texts_dir):
            for fn in sorted(files):
                full = os.path.join(dirpath, fn)
                arc = os.path.relpath(full, texts_dir).replace("\\", "/")
                zf.write(full, arc)
    if os.path.exists(out_zip):
        os.remove(out_zip)
    os.replace(tmp_zip, out_zip)
    shutil.rmtree(work_root, ignore_errors=True)

    print("-" * 60)
    print(f"完成：成功 {ok_n} 张，失败 {bad_n} 张，耗时 {(time.time() - t_all) / 60:.1f} 分钟")
    print(f"输出文本包：{out_zip}（{os.path.getsize(out_zip) / 1024:.0f} KB）")
    print("下一步：打开技术标平台 →「③ 图纸分析」→ 上传该 zip（支持与其他文件一起上传）→ 查看图纸目录/设计参数 → 点“AI 提炼图纸要点”。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
