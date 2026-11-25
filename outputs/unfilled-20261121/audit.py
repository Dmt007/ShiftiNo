import collections
import datetime as dt
import json
import pathlib
import re
import xml.etree.ElementTree as ET
import zipfile

ROOT = pathlib.Path('C:/ShiftiNo')
OUT = ROOT / 'outputs/unfilled-20261121'
NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}

def read(path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            shared = [''.join(s.itertext()) for s in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', NS)]
        sheets = []
        for name in ['xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml']:
            if name not in z.namelist():
                continue
            root = ET.fromstring(z.read(name))
            rows = []
            formulas = {}
            for row in root.findall('m:sheetData/m:row', NS):
                cells = {}
                for c in row:
                    ref = c.get('r')
                    if not ref:
                        continue
                    col = re.sub(r'\d', '', ref)
                    v = c.find('m:v', NS)
                    v = v.text if v is not None else None
                    if c.get('t') == 's':
                        v = shared[int(v)]
                    elif c.get('t') == 'inlineStr':
                        v = ''.join(c.find('m:is', NS).itertext())
                    elif v is not None and c.get('t') not in ['str', 'e', 'b']:
                        v = float(v)
                    if v is not None:
                        cells[col] = v
                    f = c.find('m:f', NS)
                    if f is not None:
                        formulas[ref] = f.text
                    assert c.get('t') != 'e', ref
                rows.append((int(row.get('r')), cells))
            sheets.append((root, rows, formulas))
        workbook = ET.fromstring(z.read('xl/workbook.xml'))
        return sheets, workbook

def normdigits(value):
    return value.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))

def jalali(value):
    stamp = dt.datetime.fromisoformat(value)
    day = 1 + (stamp.date() - dt.date(2026, 11, 22)).days
    assert 1 <= day <= 8
    return f'1405/09/{day:02} {stamp:%H:%M:%S}'

def center(title):
    return 'Zarand' if 'زرند' in title else 'Mehrabad'

source = json.loads((ROOT/'outputs/capacity-20261121/verified-source.json').read_text(encoding='utf-8'))
groups = collections.defaultdict(lambda: {'capacity': 0, 'booked': 0, 'ids': []})
for r in source['rows']:
    key = (r['task'], center(r['title']), jalali(r['start']), jalali(r['end']))
    groups[key]['capacity'] += r['capacity']
    groups[key]['booked'] += r['booked']
    groups[key]['ids'].append(r['id'])
expected = {k: v['capacity']-v['booked'] for k,v in groups.items() if v['capacity'] > v['booked']}

template, _ = read(ROOT/'shifts-template (3).xlsx')
saved, workbook = read(OUT/'unfilled-shifts-1405-09-01-to-07.xlsx')
export, _ = read(ROOT/'outputs/capacity-20261121/site-export')
prices = {}
for _, r in export[0][1][1:]:
    key = (r.get('A'), center(r.get('B','')), normdigits(r.get('C','')), normdigits(r.get('D','')))
    p = (r.get('I'), r.get('J'))
    if key in prices:
        assert prices[key] == p, key
    prices[key] = p

(OUT/'price-reference.json').write_text(json.dumps([{'task':k[0],'center':k[1],'start':k[2],'end':k[3],'base':v[0],'deposit':v[1]} for k,v in prices.items()],ensure_ascii=False),encoding='utf-8')

actual = {}
issues = []
by_task = collections.defaultdict(lambda: [0,0])
for rownum, r in saved[0][1][1:]:
    if not r.get('A'):
        assert not r, (rownum, r)
        continue
    key = (r['A'], center(r['B']), r['D'], r['E'])
    assert key not in actual, ('duplicate', key)
    actual[key] = r['H']
    assert r['H'] == expected[key] and r['H'] > 0, (rownum, 'capacity')
    assert r['G'] == dict((v['B'],v['C']) for _,v in template[1][1][1:] if 'B' in v)[r['F']], (rownum,'address')
    assert f'G{rownum}' in saved[0][2], (rownum,'address formula')
    assert r['C'] == ('همه' if r['A']=='Fulfillment Center (FC)' else 'ویژه آقایان'), (rownum,'gender')
    assert r['L'] == ('NewJoiner|FCNewJoiner|FCLowPerformer|FCHighPerformer' if r['A']!='Dispatch' else 'NewJoiner|DispatchNewJoiner|DispatchLowPerformer|DispatchHighPerformer'), (rownum,'groups')
    if r['A']=='HUB':
        assert r['B']=='هاب' and r['D'].endswith('08:00:00') and r['E'].endswith('20:00:00')
    else:
        assert ('شب' in r['B']) == r['D'].endswith('19:00:00'), (rownum,'title')
    expected_price = prices[key]
    if (r['I'],r['J']) != expected_price:
        issues.append({'row': rownum, 'type':'prices', 'actual':[r['I'],r['J']], 'correct':list(expected_price)})
    by_task[(r['A'],key[1])][0] += 1
    by_task[(r['A'],key[1])][1] += r['H']

assert actual == expected, ('missing or extra', expected.keys()-actual.keys(), actual.keys()-expected.keys())
assert sum(actual.values()) == 568 and len(actual)==39
assert saved[1][1] == template[1][1], 'reference values changed'
assert workbook.findall('m:sheets/m:sheet',NS)[1].get('state')=='hidden'
assert len(saved[0][0].findall('m:dataValidations/m:dataValidation',NS))==1
result = {'source_snapshot': source['observed_at'], 'rows':len(actual),'seats':sum(actual.values()),'coverage':'all 39 matching groups; no missing, extra, duplicate or full shifts','verified':['capacity','Jalali start/end dates','overnight dates','task','center','address formulas and cached addresses','gender','titles','template access groups','hidden reference sheet','gender validation','no Excel error cells'],'price_issues':issues,'by_task':[{'task':k[0],'center':k[1],'rows':v[0],'seats':v[1]} for k,v in by_task.items()]}
(OUT/'audit-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in result.items() if k!='price_issues'},ensure_ascii=False,indent=2))
print('PRICE ISSUES',len(issues),'EXAMPLES',issues[:2])
