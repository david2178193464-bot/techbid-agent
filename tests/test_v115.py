# -*- coding: utf-8 -*-
"""v1.15 回归测试：案例知识库、AI消化、云端合并、写作注入、界面工作台与写作风格。"""
import json, os, sys, tempfile, time, glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP_UD = tempfile.mkdtemp(prefix="techbid_v115_")
os.environ["TECHBID_USER_DATA"] = TMP_UD

from core import storage, case_db, gh_backup, llm, writer, kb, parser
storage.USER_DIR = TMP_UD
case_db.init_db()

# 1 规范化与解析容错
raw = {
    "summary": "测试案例摘要",
    "project_type": "房建",
    "tender_requirements": ["技术标不超过150页", "暗标不得出现企业名称"],
    "scoring": [{"item": "施工方法", "score": "15分", "criteria": "针对性强"}],
    "outline": [{"chapter": "第1章 施工部署", "children": ["工程概况", "平面布置"]}],
    "highlights": ["按两栋单体分别说明"],
    "reusable_points": [{"keywords": "施工方法、质量、保证措施", "point": "按GB50300分部逐项展开质量验收"}],
    "hazards_special": ["深基坑"],
    "optimization_suggestions": ["增加案例库要点"],
}
d = case_db.normalize_digest(raw)
assert d["project_type"] == "building"
assert d["outline"][0]["sections"] == ["工程概况", "平面布置"]
assert d["reusable_points"][0]["keywords"] == ["施工方法", "质量", "保证措施"]
obj, err = case_db.parse_digest_json("```json\n{\"summary\":\"x\",\"reusable_points\":[{\"keywords\":[\"质量\"],\"point\":\"做法\"}]}\n```")
assert obj and obj["summary"] == "x" and not err
obj_bad, err_bad = case_db.parse_digest_json("这不是JSON")
assert obj_bad == {} and err_bad
print("[1] case digest normalize/parse OK")

# 2 本地 CRUD、软删除、导出导入
c1 = case_db.add_case("测试案例A", "中标技术标", "building", d, source_files=["a.pdf"], raw_text="原文" * 100,
                      tags="宿舍,暗标", workspace_id="w1")
c2 = case_db.add_case("测试案例B", "招标文件", "municipal", d, tags="道路")
assert case_db.count_cases() == 2
assert [c["title"] for c in case_db.list_cases(keyword="宿舍")] == ["测试案例A"]
assert case_db.list_cases(project_type="municipal")[0]["title"] == "测试案例B"
up = case_db.update_case(c1["id"], title="测试案例A改", tags="宿舍,暗标,150页")
assert up["title"] == "测试案例A改" and "150页" in up["tags"]
exp = case_db.export_payload()
assert exp["version"] == 1 and len(exp["cases"]) == 2
case_db.soft_delete_case(c2["id"])
assert case_db.count_cases() == 1 and len(case_db.list_cases(include_deleted=True)) == 2
imp = case_db.import_payload({"version": 1, "updated": int(time.time()), "cases": exp["cases"]})
# 备份里的记录不比本地新：不覆盖本地已软删除状态
assert imp["imported"] == 0 and imp["total"] == 1, imp
assert case_db.count_cases() == 1
print("[2] case DB CRUD/soft-delete/export-import OK")

# 3 要点检索与写作提示词注入
pts = case_db.points_for_section("building", "主体结构施工", "施工方法及主要技术措施", limit=5)
assert any("GB50300" in p for p in pts), pts
pts_other = case_db.points_for_section("municipal", "道路工程", "施工方法及主要技术措施")
assert pts_other == [] or all("测试案例" in p for p in pts_other)
proj = dict(kb.get_project("jrxy"))
proj["project_type"] = "building"
plan = kb.build_plan(proj, 150)
ch = plan["chapters"][1]
unit = next(u for u in ch["units"] if "施工" in u["title"] or "主体" in u["title"])
msgs = writer.build_messages(proj, ch, unit, 1200)
assert "案例知识库可复用要点" in msgs[1]["content"] and "GB50300" in msgs[1]["content"]
print("[3] case points writer prompt injection OK")

# 4 AI 自动消化（mock llm.chat / parser.extract_text）
orig_chat = llm.chat
orig_extract = parser.extract_text
orig_writer_chat = writer._chat_with_usage
captured = {}
def fake_chat(base_url, api_key, model, messages, **kwargs):
    captured["digest_prompt"] = messages[-1]["content"] if isinstance(messages, list) else str(messages)
    return json.dumps({
        "summary": "AI消化摘要",
        "project_type": "building",
        "tender_requirements": ["150页"],
        "scoring": [{"item": "施工方法", "score": "15分", "criteria": "针对性强"}],
        "outline": [{"chapter": "第1章 编制说明", "sections": ["工程概况"]}],
        "highlights": ["按单体分开写"],
        "reusable_points": [{"keywords": ["质量", "验收"], "point": "质量验收按GB50300逐分部展开"}],
        "hazards_special": ["深基坑"],
        "optimization_suggestions": ["建议1"],
    }, ensure_ascii=False)
parser.extract_text = lambda name, data, max_pages=None: "招标文件正文：技术标不超过150页，暗标不得出现企业名称。" * 20
llm.chat = fake_chat
res = case_db.digest_case("AI消化案例", "招标文件", [("tender.txt", b"xx")], {"api_key": "k", "base_url": "http://x", "model": "m"})
assert res["digest"]["summary"] == "AI消化摘要" and res["raw_chars"] > 100 and not res["parse_error"]
assert res["digest"]["reusable_points"][0]["point"].startswith("质量验收")
c3 = case_db.add_case("AI消化案例", "招标文件", res["digest"]["project_type"], res["digest"],
                      source_files=res["source_files"], raw_text=res["raw_text"])
assert c3["tags"] == "" and c3["project_type"] == "building"
# 未配置 API 禁止消化
try:
    case_db.digest_case("x", "招标文件", [("a.txt", b"x")], {})
    raise AssertionError("未配置 API 应报错")
except Exception as e:
    assert "未配置" in str(e) or "接口" in str(e), e
# AI 章节方向注入案例
captured.clear()
def fake_writer_chat(model, msgs, cfg, usage, **kwargs):
    captured["dir_prompt"] = msgs[-1]["content"]
    captured["model"] = model
    return "1. 按单体分别说明施工部署。"
writer._chat_with_usage = fake_writer_chat
txt = writer.auto_chapter_directions(proj, ch, {"api_key": "k", "base_url": "http://x", "model": "m", "fast_model": "mini"})
assert "按单体" in txt and "案例知识库可借鉴写法" in captured["dir_prompt"]
llm.chat = orig_chat
parser.extract_text = orig_extract
writer._chat_with_usage = orig_writer_chat
print("[4] AI digest & chapter direction case injection OK")

# 5 云端同步（模拟 GitHub JSON 读写）：双向合并、删除同步、冲突重试
case_db.soft_delete_case(c1["id"])
case_db.soft_delete_case(c3["id"])
assert case_db.count_cases() == 0
remote = {"obj": None, "sha": None}
calls = []
def fake_fetch(cfg, path, timeout=20):
    calls.append(("fetch", path))
    return (json.loads(json.dumps(remote["obj"])) if remote["obj"] else None), remote["sha"]
def fake_push(cfg, path, payload, message="", sha=None, timeout=30):
    calls.append(("push", path, len(payload.get("cases", [])), sha))
    remote["obj"] = json.loads(json.dumps(payload))
    remote["sha"] = "sha" + str(time.time_ns())
    return {"content_sha": remote["sha"]}
orig_fetch, orig_push = gh_backup.fetch_generic_json, gh_backup.push_generic_json
gh_backup.fetch_generic_json, gh_backup.push_generic_json = fake_fetch, fake_push
cfg = {"on": True, "repo": "u/r", "branch": "main", "token": "t"}
lc = case_db.add_case("本地新案例", "中标技术标", "building", d, tags="本地")
r1 = case_db.sync_cloud(cfg)
assert r1["ok"] and r1["pushed"] and case_db.count_cases() == 1
r2 = case_db.sync_cloud(cfg)
assert r2["ok"] and not r2["pushed"]
# 远端新增一条 -> 拉取合并，不覆盖本地
now = int(time.time())
remote["obj"]["cases"].append({
    "id": "cremote1", "title": "远端案例", "case_type": "招标文件", "project_type": "building",
    "tags": "远端", "source_files": "", "raw_chars": 20, "raw_excerpt": "",
    "digest": {"summary": "远端摘要", "reusable_points": [{"keywords": ["进度"], "point": "远端进度要点"}]},
    "summary": "远端摘要", "created_at": now, "updated_at": now, "deleted": 0, "workspace_id": "w", "origin": "cloud",
})
r3 = case_db.sync_cloud(cfg)
assert r3["ok"] and case_db.count_cases() == 2 and not r3["pushed"]
assert any("远端进度要点" in p for p in case_db.points_for_section("building", "施工进度计划", "施工进度计划及保证措施"))
# 本地修改后推送
time.sleep(1.1)
case_db.update_case(lc["id"], title="本地新案例改")
r4 = case_db.sync_cloud(cfg)
assert r4["ok"] and r4["pushed"] and any(c["title"] == "本地新案例改" for c in remote["obj"]["cases"])
# 本地删除 -> 云端标记 deleted=1
time.sleep(1.1)
case_db.soft_delete_case(lc["id"])
r5 = case_db.sync_cloud(cfg)
assert r5["ok"] and any(c["id"] == lc["id"] and int(c.get("deleted") or 0) == 1 for c in remote["obj"]["cases"])
# 未启用云备份不报错
r_off = case_db.sync_cloud({"on": False, "repo": "", "branch": "main", "token": ""})
assert not r_off["ok"]
gh_backup.fetch_generic_json, gh_backup.push_generic_json = orig_fetch, orig_push
print("[5] case cloud sync merge/push/delete OK")

# 6 写作风格通俗映射
assert llm.WRITING_STYLE_TEMPS["稳重严谨（推荐）"] == 0.05
assert llm.WRITING_STYLE_TEMPS["均衡自然"] == 0.35
assert llm.WRITING_STYLE_TEMPS["灵活发散"] == 0.75
assert llm.style_temperature("灵活发散") == 0.75
assert llm.style_temperature(None, 0.2) == 0.2
print("[6] writing style temperature mapping OK")

# 7 AppTest：页面渲染、工作台切换与保存、写作风格、案例库标签页
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
assert not at.exception, [str(e.value)[:400] for e in at.exception]
# v1.16 起资源表与目录表使用 data_editor（AppTest 计入 dataframe），按表格类控件总数校验体量
assert len(at.tabs) >= 10 and (len(at.dataframe) + len(at.data_editor)) >= 55
radios = {r.label: r for r in at.radio}
assert "选择章节" in radios and "写作风格" in radios
assert radios["写作风格"].options == ["稳重严谨（推荐）", "均衡自然", "灵活发散"]
radios["写作风格"].set_value("灵活发散").run()
assert not at.exception and at.session_state["writing_style"] == "灵活发散"
# 章节工作台切到第2章
r_sel = next(r for r in at.radio if r.label == "选择章节")
r_sel.set_value(r_sel.options[1]).run()
assert not at.exception
ta = next(t for t in at.text_area if str(getattr(t, "key", "")).startswith("dir_ch_"))
ta.set_value("测试方向：215#与216#两栋单体分别说明，质量按GB50300分部展开。").run()
assert not at.exception
files = glob.glob(os.path.join(TMP_UD, "directions_*jrxy.json"))
assert files and "两栋单体分别说明" in open(files[0], encoding="utf-8").read()
# 案例库界面出现（本地临时库里仍有远端案例）
assert any("案例知识库" in str(m.value) for m in at.markdown)
print("[7] AppTest render/workbench/writing-style/case-tab OK; tabs=", len(at.tabs), "dfs=", len(at.dataframe), "buttons=", len(at.button))
print("ALL TESTS PASSED")
