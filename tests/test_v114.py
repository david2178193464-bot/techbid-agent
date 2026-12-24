# -*- coding: utf-8 -*-
import copy, io, os, sys, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core import kb, boq, analysis, writer, tables, parser, storage, pdf_check, profiles

# 1 清单层级
p = kb.get_project('jrxy')
b = boq.normalize_view(p['boq'], p)
assert b['project_type'] == 'building'
names = [u['name'] for u in b['units']]
# v1.16：景观/外网工程按 GB50300 归入“室外工程”单位工程，不再作为独立单位工程；非单体项归入“其他”
assert names == ['215#学生宿舍', '216#学生宿舍', '其他', '室外工程'], names
assert b['units'][0]['items'] == 723 and b['units'][1]['items'] == 723
_outdoor = next(u for u in b['units'] if u['name'] == '室外工程')
assert set(d['name'] for d in _outdoor['divisions']) >= {'室外设施', '室外环境'}, _outdoor['divisions']
divs = [d['name'] for d in b['units'][0]['divisions']]
assert divs[:4] == ['地基与基础', '主体结构', '建筑装饰装修', '建筑屋面'], divs
assert '建筑给水排水及供暖' in divs and '建筑电气' in divs and '通风与空调' in divs
# 组内按数量降序、单位不交叉
seen_units = []
for row in b['grouped_top_items']:
    if not seen_units or seen_units[-1] != row['unit_project']:
        assert row['unit_project'] not in seen_units, ('unit rows interleaved', row)
        seen_units.append(row['unit_project'])
# 非建筑类型
munc = {'id':'m','name':'正达路道路排水工程','category':'市政工程','page_limit':80,'outline':[],'rubric':[]}
mb = boq.classify_boq({'item_count':4,'items':[
    {'single_project':'正达路','specialty':'道路工程','code':'040101','name':'沥青混凝土','unit':'m2','qty':100},
    {'single_project':'正达路','specialty':'排水工程','code':'040501','name':'雨水管道','unit':'m','qty':300},
    {'single_project':'正达路','specialty':'照明工程','code':'040701','name':'路灯','unit':'套','qty':20},
]}, munc)
assert mb['units'][0]['name'] == '正达路' and [d['name'] for d in mb['units'][0]['divisions']] == ['道路工程','排水与管网工程','照明与电力工程']
farm = {'id':'f','name':'花园镇高标准农田建设项目','category':'农田','outline':[],'rubric':[]}
fb = boq.classify_boq({'item_count':3,'items':[{'name':'土地平整','unit':'m2','qty':1},{'name':'灌溉渠道','unit':'m','qty':2},{'name':'田间道路','unit':'m2','qty':3}]}, farm)
assert [d['name'] for d in fb['units'][0]['divisions']] == ['土地平整工程','灌溉与排水工程','田间道路工程']
# 旧格式兼容
old = boq.classify_boq({'item_count':10,'unit_projects':[{'name':'建筑工程','items':5},{'name':'给排水工程','items':5}]}, p)
assert old['units'] and old['units'][0]['divisions'][0]['name'] in ('地基与基础','主体结构','建筑装饰装修','建筑给水排水及供暖')
print('[1] BOQ classification OK')

# 2 危大/特殊/工程概况
hz = analysis.detect_hazards(p, b)
hnames = [h['name'] for h in hz]
assert any('基坑' in x for x in hnames)
assert not any(('幕墙' in x or '拆除' in x or '人工挖孔桩' in x) for x in hnames), hnames
sp = [s['name'] for s in analysis.detect_special_processes(p, b)]
assert any('阻尼器' in x for x in sp) and any('地暖' in x for x in sp) and not any(x == '建筑幕墙安装' for x in sp), sp
ov = analysis.build_overview(p, b)
assert '一、工程基本信息' in ov['text'] and '二、总概况' in ov['text'] and '三、具体工程概况' in ov['text']
assert '215#学生宿舍' in ov['text'] and '216#学生宿舍' in ov['text']
assert '防水材料：防水层' not in ov['text'] and '容积：4吨' not in ov['text']
assert '抗震设防：7度（图纸另有' in ov['text'] and '招标文件建设规模为23.75m' in ov['text']
# 图纸概况不重复罗列全部设计参数
assert ov['text'].count('抗震设防：') == 1
# synthetic 超危大
deep = {'id':'x','name':'深基坑顶管工程','scale':'开挖深度6.5m，建筑高度60m，层高9m，跨度20m','outline':[],'rubric':[],'boq':{'item_count':2,'items':[{'name':'人工挖孔桩','unit':'根','qty':10},{'name':'玻璃幕墙','unit':'m2','qty':100}]}}
hx = [x['name'] for x in analysis.detect_hazards(deep)]
assert any('深基坑' in x or '基坑' in x for x in hx)
assert any('模板支撑' in x for x in hx)
assert any('暗挖' in x or '顶管' in x for x in hx)
assert any('人工挖孔桩' in x for x in hx)
assert any('幕墙' in x for x in hx)
print('[2] overview / hazards / special processes OK')

# 3 配页、建议节数、提示词
plan = kb.build_plan({**p,'project_type':'building','boq':b}, 150)
assert abs(plan['total_pages'] - 150) < 0.01
assert len(set(round(c['pages'] / c['score'], 1) for c in plan['chapters'])) <= 2
ch1 = plan['chapters'][0]
weights = [u['weight'] for u in ch1['units']]
assert len(set(weights)) > 1
assert all(c.get('recommended_sections') for c in plan['chapters'])
u_ov = [u for u in ch1['units'] if '工程概况' in u['title']][0]
dirs = {'ch_1': '必须结合215#、216#两栋宿舍分别写', 'u_' + u_ov['id']: '补充抗震8度与剪力墙结构'}
msgs = writer.build_messages({**p,'project_type':'building','boq':b,'wr_directions':dirs}, ch1, u_ov, u_ov['chars'])
content = msgs[1]['content']
assert '必须结合215#、216#两栋宿舍分别写' in content and '补充抗震8度与剪力墙结构' in content
assert '工程概况必须按以下结构编写' in content and '工程基本信息' in content and '总概况' in content and '具体工程概况' in content
ch4 = plan['chapters'][3]
u_hz = [u for u in ch4['units'] if '危大' in u['title']][0]
mh = writer.build_messages({**p,'project_type':'building','boq':b}, ch4, u_hz, u_hz['chars'])[1]['content']
assert '危大/超危大工程识别结果' in mh and '专家论证' in mh and '危大与超危大必须分开' in mh
# 特殊工艺节提示
ch2 = plan['chapters'][1]
u_tech = ch2['units'][0]
mt = writer.build_messages({**p,'project_type':'building','boq':b}, ch2, u_tech, u_tech['chars'])[1]['content']
assert '非常规工艺/特殊做法' in mt
# 暗标清洗
assert writer.clean_text('1, 测试。 a b; c:d', dark=True) == '1，测试。ab；c：d'
assert writer.clean_text('Hello, world. test', dark=False) == 'Hello， world。 test'
# 未配置接口必须报错
try:
    writer.generate_section(p, ch1, u_ov, {'api_key':'','base_url':'','model':''})
    raise AssertionError('should raise')
except RuntimeError as e:
    assert '未配置大模型接口' in str(e)
print('[3] plan / prompts / no-api guard OK')

# 4 写作方向持久化
storage.clear_directions('wtest__jrxy')
assert storage.save_directions('wtest__jrxy', {'ch_1':'测试方向'})
assert storage.load_directions('wtest__jrxy') == {'ch_1':'测试方向'}
assert storage.save_directions('wother__jrxy', {'ch_2':'别人方向'})
assert storage.load_directions('wtest__jrxy') == {'ch_1':'测试方向'}
storage.clear_directions('wtest__jrxy'); storage.clear_directions('wother__jrxy')
print('[4] directions storage OK')

# 5 资源表类型
for pt in ('municipal','farmland','power'):
    mt = tables.mech_table({**p,'project_type':pt})
    assert not any('塔式起重机' in str(r[1]) for r in mt['rows'])
    lt = tables.labor_table({**p,'project_type':pt})
    assert len(lt['columns']) == len(lt['rows'][0]) + 1 or len(lt['columns']) == len(lt['rows'][0])
print('[5] resource tables type adaptation OK')

# 6 PDF conversion & page check
from docx import Document
def _simple_docx(text):
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO(); doc.save(buf); return buf.getvalue()
data = _simple_docx('这是用于页数校验测试的中文正文。' * 40)
pdf, err = pdf_check.convert_docx_to_pdf(data)
assert pdf and not err, err
pages = pdf_check.count_pdf_pages(pdf)
assert pages >= 1
print('[6a] LibreOffice convert OK, pages=', pages)

proj = {'id':'t','name':'测试项目','is_dark':True,'page_limit':10,'page_limited':True,'outline':[{'no':'1','title':'测试章','score':10}],'rubric':[],'boq':{'item_count':1,'items':[]}}
pl = {'chapters':[{'no':'1','title':'测试章','score':10,'pages':2,'units':[{'id':'1-1','num':'1.1','title':'测试节','pages':2,'chars':1000}]}], 'page_limit':10,'page_limited':True}
secs = {'1-1':{'text':'测试正文。' * 2000}}
def build_fn(project, plan, ss, include_tables=True):
    total = sum(len((v or {}).get('text','')) for v in ss.values())
    return _simple_docx('测' * total)
def audit_fn(raw, project, is_dark=None, company_names=None, person_names=None, page_limit=None):
    return raw, {'after': [], 'fixed_count': 0}
res_ok = pdf_check.export_with_page_check(proj, pl, secs, {}, build_fn, audit_fn, max_attempts=3)
assert res_ok['ok'] and not res_ok['manual'] and res_ok['pdf'] and res_ok['attempts'][0]['pages'] <= 10, res_ok['message']
# 将页数上限设为1，无API时无法压缩 -> 三轮后交人工
pl2 = dict(pl); pl2['page_limit'] = 1
res_manual = pdf_check.export_with_page_check(proj, pl2, secs, {}, build_fn, audit_fn, max_attempts=3)
assert (not res_manual['ok']) and res_manual['manual'] and len(res_manual['attempts']) == 1, res_manual['message']
assert res_manual['docx'] and '未能自动压缩改写' in res_manual['message'] or '无法自动压缩' in res_manual['message']
# 模拟第2轮压缩后通过
orig_condense = pdf_check._condense_export_sections
calls = {'n':0}
def fake_condense(project, plan, ss, excess, cfg):
    calls['n'] += 1
    out = copy.deepcopy(ss); out['1-1']['text'] = '短正文。'; return out
pdf_check._condense_export_sections = fake_condense
res_fix = pdf_check.export_with_page_check(proj, pl2, secs, {}, build_fn, audit_fn, max_attempts=3)
pdf_check._condense_export_sections = orig_condense
assert res_fix['ok'] and len(res_fix['attempts']) == 2 and calls['n'] == 1, (res_fix['message'], res_fix['attempts'])
# 模拟每次压缩都有缩短但3轮仍超页 -> 必须最多3次后交人工
tiny_calls = {'n': 0}
def fake_tiny(project, plan, ss, excess, cfg):
    tiny_calls['n'] += 1
    out = copy.deepcopy(ss); out['1-1']['text'] = '短正文。' * (950 - 50 * tiny_calls['n']); return out
pdf_check._condense_export_sections = fake_tiny
res_max3 = pdf_check.export_with_page_check(proj, pl2, secs, {}, build_fn, audit_fn, max_attempts=3)
pdf_check._condense_export_sections = orig_condense
assert (not res_max3['ok']) and res_max3['manual'] and len(res_max3['attempts']) == 3, (res_max3['message'], res_max3['attempts'])
# 转换器不可用 -> 交人工且保留docx
orig_conv = pdf_check.convert_docx_to_pdf
pdf_check.convert_docx_to_pdf = lambda b: (None, '模拟缺少LibreOffice')
res_noconv = pdf_check.export_with_page_check(proj, pl, secs, {}, build_fn, audit_fn, max_attempts=3)
pdf_check.convert_docx_to_pdf = orig_conv
assert (not res_noconv['ok']) and res_noconv['manual'] and res_noconv['docx'] and 'LibreOffice' in res_noconv['message']
print('[6b] page-check loop OK')

# 7 自定义目录按类型
for pt in ('building','municipal','farmland','power','environmental'):
    out = profiles.default_outline(pt)
    assert len(out) == 6 and all(ch.get('children') for ch in out)
    assert any('危大' in x for x in out[1]['children']), (pt, out[1]['children'])
print('[7] profiles OK')

# 8 AppTest 页面渲染
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(os.path.join(ROOT, 'app.py'), default_timeout=90).run()
assert not at.exception, [str(e.value)[:300] for e in at.exception]
print('[8] AppTest render OK, dataframes=', len(at.dataframe))
print('ALL TESTS PASSED')
