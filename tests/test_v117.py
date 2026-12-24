# -*- coding: utf-8 -*-
"""v1.17 回归测试：行业方向与侧栏、行业规范目录、正文自动核验修正、资源表图片/文本批量加行去重。"""
import copy, json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_UD = tempfile.mkdtemp(prefix="techbid_v117_")
os.environ["TECHBID_USER_DATA"] = TMP_UD

from core import kb, standards, writer, llm, storage, tables, table_import
storage.USER_DIR = TMP_UD

print("[1] 行业方向识别 / 行业规范目录 / 写作提示词联动")
cat = standards.load_catalog()
assert len(cat["standards"]) >= 65 and len(cat["laws"]) >= 23, (len(cat["standards"]), len(cat["laws"]))
assert all("industries" in s for s in cat["standards"])
inds_water = standards.detect_industries("水利工程")
assert "水利" in inds_water, inds_water
water_codes = {s["code"] for s in standards.standards_for_direction("水利工程")}
assert "SL/T 631.1-2025" in water_codes and "SL 677-2014" in water_codes and "SL/T 223-2025" in water_codes, water_codes
assert "GB 50210-2018" not in water_codes, water_codes
water_laws = standards.laws_for_direction("水利工程")
assert "中华人民共和国水法" in water_laws and "中华人民共和国防洪法" in water_laws
build_laws = standards.laws_for_direction("房屋建筑工程")
assert "中华人民共和国水法" not in build_laws
cb_w = standards.catalog_block(direction="水利工程")
assert "当前行业方向：水利工程" in cb_w and "SL 677-2014" in cb_w and "GB 50210-2018" not in cb_w
cb_f = standards.catalog_block(direction="房屋建筑工程")
assert "GB 50210-2018" in cb_f and "SL 677-2014" not in cb_f
# 真实预置项目 + 行业方向：系统提示词和用户提示词都要带入
p = copy.deepcopy(kb.get_project("jrxy"))
p["industry_direction"] = "水利工程"
plan = kb.build_plan(p, 150)
chap = plan["chapters"][0]
u_basis = next(u for u in chap["units"] if "编制依据" in u["title"])
msgs = writer.build_messages(p, chap, u_basis, 1200)
assert "水利工程" in msgs[0]["content"] and "行业方向" in msgs[0]["content"]
assert "【技术标行业方向（必须贯穿全文）】" in msgs[1]["content"] and "SL/T 631.1-2025" in msgs[1]["content"]
assert "水利工程" in writer.overview_text(p)
print("  OK")

print("[2] 规范编号/中文名称核验 + 自动修正（编号、名称、补编号、暗标紧凑格式）")
sample = ("依据《水利水电工程单元工程施工质量验收评定标准 第1部分：土石方工程》SL631.1-2025、"
          "《给水排水管道工程施工及验收规范》GB50242-2002以及《危险性较大分部分项工程安全管理规定》，"
          "参照《工程测量标准》GB 50026-2020和《高标准农田建设通则》GB/T 30600-2022。")
res = standards.auto_correct_text(sample, direction="水利工程", online=False, use_ai=False)
fixed_txt = res["text"]
assert "《水利水电工程单元工程施工质量验收标准 第1部分：土石方工程》SL/T 631.1-2025" in fixed_txt
assert "《给水排水管道工程施工及验收规范》GB 50268-2008" in fixed_txt
assert "《危险性较大的分部分项工程安全管理规定》" in fixed_txt
assert "《工程测量标准》GB 50026-2020" in fixed_txt
assert not res["pending"], res["pending"]
# 暗标紧凑模式：建议写法不带空格
dark_txt = "依据《给水排水管道工程施工及验收规范》GB50242-2002施工。"
res_dark = standards.auto_correct_text(dark_txt, online=False, use_ai=False, compact=True)
assert "GB50268-2008" in res_dark["text"] and " " not in res_dark["text"], res_dark["text"]
# 名称出现但没有编号 -> 自动补齐编号
res_num = standards.auto_correct_text("本项目执行《工程测量标准》开展测量控制。", online=False, use_ai=False)
assert "《工程测量标准》GB 50026-2020" in res_num["text"], res_num["text"]
# 未收录 -> 在线工标网核验（mock 返回现行标准）
orig_lookup = standards.lookup_csres
try:
    standards.lookup_csres = lambda code, timeout=8: [{
        "编号": "GB 99999-2024", "名称": "测试专用施工标准", "发布部门": "测试部", "实施日期": "2024-01-01", "状态": "现行"}]
    r_online = standards.auto_correct_text("执行《测试专用施工标准》GB 99999-2024。", online=True, use_ai=False)
    assert "已通过工标网在线核验" in " ".join(f.get("说明", "") for f in r_online["fixed"]) or not r_online["pending"], r_online
finally:
    standards.lookup_csres = orig_lookup
# 仍存疑 -> AI 复核（mock），只采纳目录内可核验的修正
orig_chat = llm.chat
try:
    def fake_chat(base_url, api_key, model, messages, **kwargs):
        return json.dumps({"corrections": [{"original": "《超高层施工安全指南》GB 99998-2024",
                                             "correct": "《工程测量标准》GB 50026-2020", "reason": "测试修正"}]}, ensure_ascii=False)
    llm.chat = fake_chat
    r_ai = standards.auto_correct_text("依据《超高层施工安全指南》GB 99998-2024。", online=False, use_ai=True,
                                       cfg={"api_key": "k", "base_url": "http://x", "model": "m"})
    assert "《工程测量标准》GB 50026-2020" in r_ai["text"] and any(f.get("结果") == "AI复核" for f in r_ai["fixed"]), r_ai
finally:
    llm.chat = orig_chat
print("  OK")

print("[3] 资源表文本解析 / 图片 OCR / 去重合并 / AI 整理")
cols_m = tables.mech_table(p)["columns"]
txt_m = """序号 设备名称 型号规格 数量 国别产地 制造年份 额定功率 生产能力 用于施工部位 备注
1 插入式混凝土振捣器 ZN-50 12 中国 2024 1.5 振捣半径300mm 混凝土浇筑振捣
2 潜水泵 QY-25 6 中国 2024 2.2 流量25m3/h 基坑排水
3 插入式混凝土振捣器 ZN-50 12 中国 2024 1.5 振捣半径300mm 混凝土浇筑振捣
"""
parsed = table_import.parse_rows(txt_m, "mech", cols_m)
assert len(parsed["rows"]) == 3 and parsed["source"] == "规则解析", parsed
merged, added, dups = table_import.merge_rows([], parsed["rows"], "mech", cols_m)
assert len(added) == 2 and len(dups) == 1 and "插入式混凝土振捣器" in dups[0]["name"], (added, dups)
assert [r[0] for r in merged] == [1, 2]
# 已有表再导入同型号 -> 全部判重
merged2, added2, dups2 = table_import.merge_rows(merged, [["", "潜水泵", "QY-25", 1, "中国", 2024, "", "", "", ""]], "mech", cols_m)
assert not added2 and len(dups2) == 1 and len(merged2) == 2

cols_i = tables.instrument_table(p)["columns"]
txt_i = """| 仪器设备名称 | 型号规格 | 数量 | 国别产地 | 制造年份 | 已使用台时数 | 用途 |
| 混凝土回弹仪 | ZC3-A | 2 | 中国 | 2025 | 100 | 混凝土强度检测 |
| 全站仪 | TZ-10 | 1 | 中国 | 2025 | 300 | 测量放线 |
"""
pi = table_import.parse_rows(txt_i, "instruments", cols_i)
assert len(pi["rows"]) == 2 and pi["rows"][0][1] == "混凝土回弹仪" and pi["rows"][1][1] == "全站仪", pi

cols_l = tables.labor_table(p)["columns"]
txt_l = """工种 施工准备 基础施工 主体结构 砌体及二次结构 装饰装修 机电安装 室外配套 收尾验收 高峰人数
电工 0 3 6 8 19 24 8 2 24
新工种测试 2 2 3 3 2 2 1 1
水暖工|0|3|4|6|14|21|10|2|21
"""
pl = table_import.parse_rows(txt_l, "labor", cols_l)
assert len(pl["rows"]) == 3, pl
assert pl["rows"][0][0] == "电工" and pl["rows"][0][1] == 0 and pl["rows"][0][-1] == 24, pl["rows"][0]
assert pl["rows"][1][0] == "新工种测试" and pl["rows"][1][-1] == 3, pl["rows"][1]
assert pl["rows"][2][0] == "水暖工" and pl["rows"][2][2] == 3, pl["rows"][2]
ml, al, dl = table_import.merge_rows([], pl["rows"], "labor", cols_l)
assert len(al) == 3 and not dl

# 图片 OCR：生成中文表格图片并识别（依赖系统 tesseract + chi_sim）
from PIL import Image, ImageDraw, ImageFont
img = Image.new("RGB", (1300, 280), "white")
draw = ImageDraw.Draw(img)
font_path = None
for fp in ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
    if os.path.exists(fp):
        font_path = fp
        break
font = ImageFont.truetype(font_path, 26) if font_path else ImageFont.load_default()
for i, ln in enumerate(["序号 设备名称 型号规格 数量 国别产地 制造年份",
                        "1 潜水泵 QY-25 6 中国 2024",
                        "2 交流电焊机 BX3-500 4 中国 2024"]):
    draw.text((18, 16 + i * 58), ln, fill="black", font=font)
buf = "/tmp/techbid_v117_ocr.png"
img.save(buf)
ocr_txt = table_import.ocr_image(open(buf, "rb").read())
assert "潜水泵" in ocr_txt and "QY-25" in ocr_txt, ocr_txt
ocr_rows = table_import.parse_rows(ocr_txt, "mech", cols_m)["rows"]
assert any(r[1] == "潜水泵" and str(r[2]) == "QY-25" for r in ocr_rows), ocr_rows

# AI 复杂格式整理（mock）
try:
    llm.chat = lambda *a, **k: json.dumps([[ "", "AI整理设备", "M-1", 2, "中国", 2025, 10, "能力", "部位", ""]], ensure_ascii=False)
    rai = table_import.parse_rows("某段复杂文字", "mech", cols_m, cfg={"api_key": "k", "base_url": "http://x", "model": "m"}, use_ai=True)
    assert rai["source"] == "AI整理" and rai["rows"][0][1] == "AI整理设备", rai
finally:
    llm.chat = orig_chat
print("  OK")

print("[4] 行业方向与规范核验结果持久化")
storage.save_direction("wtest__jrxy", "水利工程")
assert storage.load_direction("wtest__jrxy") == "水利工程"
# 保存正文附加规范核验元数据
assert storage.save_section("wtest__jrxy", "1-1", "正文内容", "llm", meta={"std_audit": {"fixed": 2, "pending": 0}})
sec = storage.load_sections("wtest__jrxy")["sections"]["1-1"]
assert sec["std_audit"]["fixed"] == 2 and sec["text"] == "正文内容"
storage.clear_workspace_data("wtest")
assert storage.load_direction("wtest__jrxy") == "", "工作区清理应清理行业方向"
print("  OK")

print("[5] AppTest 渲染：侧栏行业方向输入、规范自动核验按钮、资源表批量加行")
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=120).run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
dir_inputs = [x for x in at.text_input if str(x.label) == "技术标行业方向"]
assert dir_inputs, [x.label for x in at.text_input]
dir_key = next(k for k in at.session_state.keys() if str(k).startswith("industry_direction_input_"))
at.session_state[dir_key] = "水利工程"
at.run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
store_pid = str(dir_key).replace("industry_direction_input_", "")
assert storage.load_direction(store_pid) == "水利工程", storage.load_direction(store_pid)
assert any("行业方向：水利工程" in str(m.value) for m in at.markdown), "页头应展示行业方向标签"
assert any("批量加行" in str(e.label) for e in at.expander), "资源表应有批量加行入口"
# 审标页自动核验按钮存在
_std_btn = [b for b in at.button if "自动核验并修正全部正文" in b.label]
assert _std_btn, "审标页应有规范自动核验修正按钮"
print("  OK; text_inputs=", len(at.text_input), "expanders=", len(at.expander))

print("ALL V1.17 TESTS PASSED")
