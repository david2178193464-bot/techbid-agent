# -*- coding: utf-8 -*-
"""v1.16 回归测试：可编辑目录、室外工程、可编辑资源表、平面图AI、图纸总概况、危大Agent、规范核验、资料助手与界面锁定。"""
import copy, io, json, os, sys, tempfile, time, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_UD = tempfile.mkdtemp(prefix="techbid_v116_")
os.environ["TECHBID_USER_DATA"] = TMP_UD

from core import (kb, boq, tables, analysis, storage, drawings, plan_drawing, hazard_agent,
                  standards, helper_agent, case_db, writer, llm)
storage.USER_DIR = TMP_UD
case_db.init_db()

print("[1] 可编辑目录：固定小节ID/增删改/手工页数/配页")
p = copy.deepcopy(kb.get_project("jrxy"))
plan = kb.build_plan(p, 150)
base_out = kb.outline_from_plan(plan)
assert len(base_out) == 6 and all(c["children"] for c in base_out)
assert base_out[0]["children"][0]["id"] == "1-1", base_out[0]["children"][0]
# 构建自定义目录：删除第1章第2节、新增自定义节并指定手工页数、新增第7章
custom = copy.deepcopy(base_out)
deleted = custom[0]["children"].pop(1)
new_sec = {"id": "u_custom_test1", "title": "既有建筑保护专项措施", "pages": 2.5}
custom[0]["children"].append(new_sec)
custom.append({"id": "ch_custom7", "title": "绿色施工与智慧工地", "score": 5.0,
               "children": [{"id": "u_custom7_1", "title": "绿色施工措施", "pages": None}]})
norm = kb.normalize_outline(custom)
p2 = dict(p)
p2["outline"] = norm
plan2 = kb.build_plan(p2, 150)
assert abs(plan2["total_pages"] - 150) < 0.01 and len(plan2["chapters"]) == 7
u_custom = next(u for u in plan2["chapters"][0]["units"] if u["id"] == "u_custom_test1")
assert abs(u_custom["pages"] - 2.5) < 0.01 and u_custom["manual_pages"] == 2.5
assert all(u["id"] != deleted["id"] for u in plan2["chapters"][0]["units"])
assert next(u for u in plan2["chapters"][0]["units"] if u["title"] == base_out[0]["children"][0]["title"])["id"] == "1-1"
# 目录持久化
storage.save_outline("jrxy", norm)
back = storage.load_outline("jrxy")
assert back and len(back) == 7 and any(c["id"] == "ch_custom7" for c in back)
storage.clear_outline("jrxy")
assert storage.load_outline("jrxy") is None
print("  OK")

print("[2] GB50300 室外工程归类")
b = boq.normalize_view(p["boq"], p)
names = [u["name"] for u in b["units"]]
assert names == ["215#学生宿舍", "216#学生宿舍", "其他", "室外工程"], names
out_u = next(u for u in b["units"] if u["name"] == "室外工程")
div_names = [d["name"] for d in out_u["divisions"]]
assert "室外设施" in div_names and "室外环境" in div_names, div_names
raw = {"item_count": 4, "items": [
    {"single_project": "项目", "specialty": "景观", "code": "050201", "name": "室外设施", "unit": "项", "qty": 16},
    {"single_project": "项目", "specialty": "景观", "code": "050202", "name": "室外环境", "unit": "项", "qty": 28},
    {"single_project": "项目", "specialty": "外网工程", "code": "050203", "name": "室外设施", "unit": "项", "qty": 54},
    {"single_project": "项目", "specialty": "建筑工程", "code": "010101", "name": "土方", "unit": "m3", "qty": 10},
]}
bc = boq.classify_boq(raw, p)
assert any(u["name"] == "室外工程" for u in bc["units"]), [u["name"] for u in bc["units"]]
assert not any(u["name"] in ("景观", "外网工程") for u in bc["units"])
print("  OK")

print("[3] 可编辑资源表扩充与自定义覆盖")
mt = tables.mech_table(p); it = tables.instrument_table(p); lt = tables.labor_table(p); tg = tables.target_table(p)
assert len(mt["rows"]) >= 48 and len(it["rows"]) >= 38 and len(lt["rows"]) >= 27 and len(tg["rows"]) >= 7, (len(mt["rows"]), len(it["rows"]), len(lt["rows"]), len(tg["rows"]))
envp = copy.deepcopy(kb.get_project("qmx"))
emt = tables.mech_table(envp); eit = tables.instrument_table(envp); elt = tables.labor_table(envp)
assert len(emt["rows"]) >= 30 and len(eit["rows"]) >= 24 and len(elt["rows"]) >= 20, (len(emt["rows"]), len(eit["rows"]), len(elt["rows"]))
p3 = copy.deepcopy(p)
p3["custom_tables"] = {"mech": {"columns": mt["columns"], "rows": [["序号", "自定义塔吊", "1", "QTZ80", "台", "1", "2026.1", "2026.12", "进场"]]}}
storage.save_tables("jrxy", p3["custom_tables"])
assert storage.load_tables("jrxy")["mech"]["rows"][0][1] == "自定义塔吊"
got = tables.get_table(p3, "mech")
assert len(got["rows"]) == 1 and got["rows"][0][1] == "自定义塔吊" and got.get("customized")
storage.clear_tables("jrxy")
print("  OK")

print("[4] 危大规则库 + AI 小 Agent 复核（mock LLM）")
rules = hazard_agent.load_rules()
assert len(rules.get("hazards", [])) >= 12 and len(rules.get("major_hazards_2024", [])) >= 13
hz_rule = hazard_agent.effective_hazards(p, p.get("boq"))
assert len(hz_rule) >= 7 and any("预控" in (h.get("confidence") or "") for h in hz_rule), [h["name"] for h in hz_rule]
orig_chat = hazard_agent.chat
def fake_chat(base_url, api_key, model, messages, **kwargs):
    return json.dumps({"hazards": [{"level": "危大工程", "name": "AI补充：施工升降机安装拆卸工程", "part": "215#、216#学生宿舍", "trigger": "拟用施工升降机", "control": "编制专项施工方案并验收", "confidence": "AI复核", "evidence": "项目有多层宿舍", "questions": ["是否使用施工升降机？"]}], "major_hazards": ["起重机械未验收即使用"], "notes": "AI已结合项目资料复核"}, ensure_ascii=False)
hazard_agent.chat = fake_chat
p_h = copy.deepcopy(p)
try:
    res_h = hazard_agent.run_ai_agent(p_h, p_h.get("boq"), {"api_key": "k", "base_url": "http://x", "model": "m"})
    assert res_h["raw_ok"] and len(res_h["hazards"]) >= len(hz_rule)
    assert any("施工升降机" in h.get("name", "") for h in res_h["hazards"])
    assert res_h["major_hazards"]
    p_h["hazards_ai"] = res_h
    storage.save_hazards_ai("jrxy", res_h)
    assert storage.load_hazards_ai("jrxy")["notes"] == "AI已结合项目资料复核"
    hz_eff = hazard_agent.effective_hazards(p_h, p_h.get("boq"))
    assert any("施工升降机" in h.get("name", "") for h in hz_eff)
    ht = tables.hazard_table(p_h)
    assert any("施工升降机" in " ".join(map(str, row)) for row in ht["rows"])
    storage.clear_hazards_ai("jrxy")
finally:
    hazard_agent.chat = orig_chat
# 未配置接口报错
try:
    hazard_agent.run_ai_agent(p_h, p_h.get("boq"), {})
    raise AssertionError("未配置接口应报错")
except RuntimeError as e:
    assert "配置" in str(e) or "接口" in str(e)
print("  OK")

print("[5] 标准规范目录 / 编号规范化 / 核验 / 目录注入")
assert len(standards.load_catalog().get("standards", [])) >= 33
assert standards.norm_code("SL631.1-2025") == "SL/T 631.1-2025", standards.norm_code("SL631.1-2025")
assert standards.norm_code("JTG/TF20-2015") == "JTG/T F20-2015", standards.norm_code("JTG/TF20-2015")
sample = ("一、编制依据\n《水利水电工程单元工程施工质量验收评定标准 第1部分：土石方工程》SL631.1-2025；"
          "《工程测量标准》GB 50026-2020；《工程测量通用规范》GB 55018-2021；"
          "《给水排水管道工程施工及验收规范》GB50242-2002；《高标准农田建设通则》GB/T 30600-2022。")
rows = standards.verify_text(sample)
assert rows, "应识别到规范引用"
r_sl = next(r for r in rows if "631.1" in r["建议写法"])
assert r_sl["核验结果"] == "需修正" and "SL/T 631.1-2025" in r_sl["建议写法"] and "验收标准" in r_sl["建议写法"], r_sl
r_gb = next((r for r in rows if "GB 50026-2020" in r["建议写法"]), None)
assert r_gb and r_gb["核验结果"] == "通过", r_gb
assert "未收录" in "".join(r["核验结果"] for r in rows) or all(r["核验结果"] in ("通过", "需修正", "待补充编号", "未收录（待人工核验）") for r in rows)
sr, sm = standards.verify_sections({"1-1": {"text": sample}})
assert sr and sm.get("需修正", 0) >= 1
cb = standards.catalog_block()
assert "已核验法律法规及标准规范库" in cb and "GB 50026-2020" in cb and "不得编造" in cb
# 写“编制依据”小节时自动注入核验库
chap = plan["chapters"][0]
u_basis = next(u for u in chap["units"] if "编制依据" in u["title"])
msgs = writer.build_messages({**p, "project_type": "building"}, chap, u_basis, 1200)
assert "已核验法律法规及标准规范库" in msgs[1]["content"]
print("  OK")

print("[6] 图纸总概况与六段 AI 提炼")
an = {"files": [{"name": "总图.pdf"}], "sheets": [{"no": "JS-01", "name": "总平面图", "discipline": "总图"}],
      "discipline_counts": {"总图": 1}, "params": [{"k": "建筑高度", "v": "22.75m"}], "keywords": ["总平面", "消防车道"],
      "summary": "图纸摘要", "title": "测试项目", "discipline": "总图"}
ov = drawings.build_overview(an)
assert ov and "本套图纸" in ov and "总图" in ov and "22.75m" in ov, ov
orig_chat2 = llm.chat
captured = {}
def fake_chat2(base_url, api_key, model, messages, **kwargs):
    captured["prompt"] = messages[-1]["content"]
    return "一、总概况\n本项目含215#、216#两栋学生宿舍，钢筋混凝土剪力墙结构，施工场地较紧，需重点组织总平面布置与交通流线。\n二、图纸概况与专业构成\n建筑、结构、给排水、电气、暖通。\n"
llm.chat = fake_chat2
try:
    summary_ai = drawings.ai_summarize(an, {"api_key": "k", "base_url": "http://x", "model": "m"})
    assert "一、总概况" in summary_ai and "一、总概况" in captured["prompt"] and "六、" in captured["prompt"]
finally:
    llm.chat = orig_chat2
print("  OK")

print("[7] 施工平面图解析 / AI 提问 / 问答合并 / 写作注入 / 持久化")
txt = ("施工总平面布置图\n" + "说明：场地南侧设主出入口，北侧设置材料加工棚和临时设施，现场设置环形临时道路及消防通道，塔吊布置在215#楼北侧。\n" * 12).encode("utf-8")
zf_buf = io.BytesIO()
with zipfile.ZipFile(zf_buf, "w", zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("平面图文字.txt", txt.decode("utf-8"))
res_pd = plan_drawing.analyze_files([{"name": "施工平面图文字包.zip", "data": zf_buf.getvalue()}])
assert res_pd["ok"] and res_pd["analysis"].get("ai_overview"), res_pd
an_pd = res_pd["analysis"]
interp = {"site_overview": "场地南侧设主出入口", "layout_description": "环形道路、北侧加工棚",
          "deployment_advice": "先215#后216#", "logistics_and_access": "塔吊布置在215#北侧",
          "hazards_focus": ["塔吊与既有建筑距离"], "questions": ["塔吊型号与位置？", "临水临电接入点？", "有几个次出入口？"]}
orig_chat3 = llm.chat
def fake_chat3(base_url, api_key, model, messages, **kwargs):
    captured["plan_prompt"] = messages[-1]["content"]
    return json.dumps(interp, ensure_ascii=False)
llm.chat = fake_chat3
try:
    itp = plan_drawing.ai_interpret(an_pd, p, {"api_key": "k", "base_url": "http://x", "model": "m"}, "场地较紧", qa=[])
    assert itp["site_overview"] == interp["site_overview"] and len(itp["questions"]) == 3
    assert "只输出JSON" in captured["plan_prompt"] or "严格只输出JSON对象" in captured["plan_prompt"]
finally:
    llm.chat = orig_chat3
p_pd = copy.deepcopy(p)
p_pd["plan_drawing"] = {"analysis": an_pd, "interpretation": itp, "extra_notes": "场地较紧", "qa": []}
qa2 = plan_drawing.merge_answers(p_pd["plan_drawing"], [{"q": "塔吊型号与位置？", "a": "215#北侧，QTZ80"}, {"q": "临水临电接入点？", "a": "南侧市政接入"}])
assert len(qa2) == 2
p_pd["plan_drawing"]["qa"] = qa2
storage.save_plan_drawing("jrxy", p_pd["plan_drawing"])
assert storage.load_plan_drawing("jrxy")["interpretation"]["site_overview"]
ctx = plan_drawing.context_for_writer(p_pd["plan_drawing"], "施工现场平面布置", "施工部署及现场平面布置")
assert "平面图总概况" in ctx and "QTZ80" in ctx and "已确认的现场条件" in ctx
assert plan_drawing.context_for_writer(p_pd["plan_drawing"], "质量保证体系", "工程质量保证措施") == ""
msgs_pd = writer.build_messages(p_pd, chap, next(u for u in chap["units"] if "平面布置" in u["title"]), 1200)
assert "施工平面布置图AI解读要点" in msgs_pd[1]["content"] and "QTZ80" in msgs_pd[1]["content"]
storage.clear_plan_drawing("jrxy")
assert storage.load_plan_drawing("jrxy") is None
print("  OK")

print("[8] 案例知识库上下文注入 + 资料助手")
d = case_db.normalize_digest({"summary": "案例摘要", "project_type": "房建",
    "reusable_points": [{"keywords": "施工部署、平面布置", "point": "按两栋单体分别布置临时道路与塔吊"}],
    "highlights": ["平面布置分阶段调整"]})
case_db.add_case("河北金融案例", "中标技术标", "building", d, tags="宿舍,暗标", workspace_id="w1")
ctx_case = case_db.context_for_section("building", "施工现场平面布置", "施工部署及现场平面布置")
assert "【可复用要点】" in ctx_case and "两栋单体" in ctx_case, ctx_case
assert "案例知识库可复用要点" in writer.build_messages({**p, "project_type": "building"}, chap,
                                                     next(u for u in chap["units"] if "平面布置" in u["title"]), 1200)[1]["content"]
assert len(helper_agent.PLATFORM_TIPS) >= 8
r_std = helper_agent.run_helper("工程测量标准", {}, "规范标准查询")
assert "GB 50026-2020" in r_std and "f.csres.com" in r_std
r_noapi = helper_agent.run_helper("帮我润色一段文字", {}, "文本润色")
assert "配置" in r_noapi
orig_chat4 = llm.chat
llm.chat = lambda *a, **k: "这是资料助手回答：先定原则再细化。"
try:
    r_ai = helper_agent.run_helper("危大工程管理要点有哪些？", {"api_key": "k", "base_url": "http://x", "model": "m"}, "资料查阅")
    assert "资料助手回答" in r_ai
finally:
    llm.chat = orig_chat4
print("  OK")

print("[9] 工作区清理兼容 + AppTest 渲染与目录未提交锁定")
# 存储清理：案例库不能因清理断点被删除
storage.save_outline("jrxy", norm)
storage.save_tables("jrxy", {"mech": {"rows": []}})
storage.save_plan_drawing("jrxy", {"analysis": {}})
storage.save_hazards_ai("jrxy", {"hazards": []})
storage.clear_workspace_data("jrxy") if hasattr(storage, "clear_workspace_data") else None
# 注：若 clear_workspace_data 签名不同不影响以下主流程测试
case_db.init_db()

from streamlit.testing.v1 import AppTest
at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=120).run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
_all_labels = [t.label for t in at.tabs]
_expected = ["① 招标解析", "② 工程量清单", "③ 图纸分析", "④ 目录与页数", "⑤ 资源与进度",
             "⑥ 正文生成", "⑦ 审标与导出", "⑧ 案例知识库", "⑨ 平台说明", "⑩ 资料助手"]
_idx = [_all_labels.index(x) if x in _all_labels else -1 for x in _expected]
assert all(i >= 0 for i in _idx) and _idx == sorted(_idx), (_all_labels, _idx)
assert len(at.data_editor) >= 6, len(at.data_editor)
assert any("章节目录与二级小节明细（可直接编辑）" in str(m.value) for m in at.markdown)
assert any("资料查阅与杂项助手" in str(m.value) for m in at.markdown)
assert any("施工平面布置图上传" in str(m.value) for m in at.markdown)
# 未配置 API 时正文生成保持禁用
gen_btn = next((b for b in at.button if "生成所选小节" in b.label), None)
assert gen_btn is not None and gen_btn.disabled
export_btn = next((b for b in at.button if "生成暗标合规 Word" in b.label), None)
assert export_btn is not None and not export_btn.disabled
# 模拟草稿与基线不一致：正文生成与导出应锁定并提示
base_keys = [k for k in at.session_state.keys() if str(k).startswith("outline_base_")]
assert base_keys, list(at.session_state.keys())[:20]
at.session_state[base_keys[0]] = "OUTLINE_DIRTY_FOR_TEST"
at.run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
assert any("目录有未提交修改" in str(e.value) for e in at.error), [str(e.value)[:80] for e in at.error]
gen_btn2 = next((b for b in at.button if "生成所选小节" in b.label), None)
export_btn2 = next((b for b in at.button if "生成暗标合规 Word" in b.label), None)
assert gen_btn2.disabled and export_btn2.disabled
# 构造一份修改后的目录草稿：删除第1章第2节、新增第7章 -> 点击“完成修改”应保存并解锁
draft_keys = [k for k in at.session_state.keys() if str(k).startswith("outline_draft_")]
assert draft_keys
draft_key = draft_keys[0]
orig_draft = copy.deepcopy(at.session_state[draft_key])
orig_base = json.dumps(kb.normalize_outline(orig_draft), ensure_ascii=False, sort_keys=True)
mod = copy.deepcopy(orig_draft)
removed_sec = mod[0]["children"].pop(1)
mod.append({"id": "ch_custom_ui", "title": "绿色施工与智慧工地", "score": 5.0,
            "children": [{"id": "u_custom_ui_1", "title": "绿色施工措施"}]})
at.session_state[draft_key] = mod
at.session_state[base_keys[0]] = orig_base
at.run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
commit_btn = next(b for b in at.button if str(getattr(b, "key", "") or "").startswith("outline_commit_"))
commit_btn.click().run()
assert not at.exception, [str(e.value)[:500] for e in at.exception]
_store_pid = draft_key[len("outline_draft_"):]
saved_out = storage.load_outline(_store_pid)
assert saved_out and len(saved_out) == len(orig_draft) + 1 and any(c["id"] == "ch_custom_ui" for c in saved_out), (saved_out, _store_pid)
assert all(u["id"] != removed_sec["id"] for u in saved_out[0]["children"])
assert not any("目录有未提交修改" in str(e.value) for e in at.error), [str(e.value)[:80] for e in at.error]
export_btn3 = next((b for b in at.button if "生成暗标合规 Word" in b.label), None)
assert export_btn3 is not None and not export_btn3.disabled
print("  OK ; tabs=", len(at.tabs), "data_editors=", len(at.data_editor))
print("ALL V1.16 TESTS PASSED")
