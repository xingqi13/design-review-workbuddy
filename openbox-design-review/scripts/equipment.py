"""Compare equipment labels with project documents without treating OCR as ground truth."""
import re
from collections import defaultdict
from decimal import Decimal
from unicodedata import normalize

_BAT = r'(?:蓄电池|电池组|锂电池|铅酸电池|电池)'
_UPS = r'(?:UPS|不间断电源)'
_AIR = r'(?:空调|制冷机组)'
_VAL = r'(?<![\d.])([1-9]\d{0,5}(?:\.\d{1,3})?)'
_OLD = re.compile(r'原有|原装|原设|利旧|现状|已建|旧有|现有|既有|拆除|移除|退网|搬迁|远期|原配置|上期|示例|参考|可选|暂估|预留|规划|上限|下限|(?:以[上下])|[<>=≈~≥≤]|至\d|不小于|不少于|不大于')
_NEW = re.compile(r'本期|新建|新增|新装|新购|本次|新配|扩建|增设')
_ID = re.compile(r'(?=.{4,55}$)(?=.*\d)(?=.*[A-Z-])[A-Z0-9]+(?:[-./_][A-Z0-9]+)+$')

def _clean(v):
    return re.sub(r'\s+', '', normalize('NFKC',v)).upper().replace('－','-').replace('—','-').replace('–','-')

def _num(s):
    return format(Decimal(s).normalize(),'f')

def _numbers(text, unit):
    return [_num(m[1]) for m in re.finditer(_VAL+unit+r'(?![A-Z])',text)]

def _readings(s):
    """Only unambiguous nameplate fields in one clause. Never infer total capacity."""
    if re.search(_BAT,s) and not re.search('电池架|电池柜|电池开关|充电电流|总容量|合计容量|电池容量计算|后备时间|放电电流|并联后',s):
        ah=_numbers(s,r'(?:A[·.]?H|安时)')
        volts=_numbers(s,r'(?:V|伏)')
        if len(ah)==1 and len(volts)<=1 and not re.search(r'\d[-/]\d',s):
            yield '蓄电池',volts[0] if volts else '',ah[0]
    if re.search(_UPS,s) and not re.search(_BAT+'|模块|变压器|发电机|负载|输入柜|输出柜|并机总|系统总|合计容量|[0-9][/-][0-9]|本期实装|机框|满配',s):
        power=_numbers(s,r'(?:KVA|千伏安)')
        if len(power)==1:
            yield 'UPS','',power[0]
    if re.search(_AIR,s) and not re.search('输入|用电|耗电|功耗|功率|电源|总冷量|[0-9][/-][0-9]|负荷|[0-9]匹',s):
        power=_numbers(s,r'(?:KW|千瓦)')
        if len(power)==1:
            yield '空调','',power[0]

def _label(kind,v,x):
    if kind=='蓄电池':return (v+'V/' if v else '')+x+'Ah'
    return x+('kVA' if kind=='UPS' else 'kW')

def _drawing_ids(rows,put,warn,note):
    # A label often precedes the value by one or more lines in plotted drawings.
    pages=defaultdict(list)
    for r in rows:
        if r['role']=='图纸' and not r['hidden'] and re.fullmatch(r'物理页\d+',r['section']):
            pages[(r['file'],r['section'])].append(r)
    groups=defaultdict(dict)
    for (f,pg),items in pages.items():
        candidates={}
        for native in (True,False):
            layer=[r for r in items if (not (r.get('drawing_ocr') or r.get('ocr')))==native]
            for i,r in enumerate(layer):
                t=_clean(r['text'])
                m=re.fullmatch(r'(?:设计)?图(?:纸编?|编)?号[:|]?(.*)',t)
                if not m:continue
                if m[1]:
                    pairs=[(m[1],r)]
                else:
                    pairs=[(_clean(x['text']),x) for x in layer[i+1:i+5]]
                match=[(v,x) for v,x in pairs if _ID.fullmatch(v)]
                if len(match)==1:candidates.setdefault(*match[0])
            if candidates:break
        if len(candidates)>1:
            note(f,'同页候选图号不唯一，可能是目录或多图框，未跨页比较。',pg)
            continue
        for value,r in candidates.items():
            groups[(f,value)][pg]=r
            if r.get('ocr')!='图号':put(r,'图纸图号',value,value,'按同一文件的物理页核查')
    for (f,value),idx in groups.items():
        if len(idx)<2:continue
        a,b=list(idx.values())[:2]
        refs='、'.join(x[3:] for x in list(idx)[:12])+(' 等' if len(idx)>12 else '')
        b=dict(b,text=b['text']+'；同号物理页 '+refs)
        warn('图号复用',f'图号 {value} 在同册 {len(idx)} 个物理页重复',a,b,
             '核对图纸目录、分张编号和同号多页约定；回看图签原图，不按页数重复计错。')

def review_equipment(rows,put,warn,note):
    _drawing_ids(rows,put,warn,note)
    data=defaultdict(lambda:defaultdict(lambda:defaultdict(list)))
    for r in rows:
        if r['hidden'] or r['role'] not in ('图纸','说明','预算','清单') or r.get('ocr') and not r.get('drawing_ocr'):continue
        text=_clean(r['text'])
        if len(text)>900 or not re.search(_BAT+'|'+_UPS+'|'+_AIR,text):continue
        if r['role'] in ('预算','清单') and r.get('cells'):
            # Exclude unpriced template rows with no positive equipment count.
            cells=[_clean(v) for _,v in r['cells']]
            units=[i for i,v in enumerate(cells) if v in ('台','套','架','只','块','组','个','面')]
            if units:
                from openpyxl.utils import column_index_from_string
                col=column_index_from_string(r['cells'][units[0]][0])
                if not any(column_index_from_string(k)==col+1 and re.fullmatch(r'\d+(?:\.\d+)?',v) and Decimal(v)>0 for k,v in r['cells']):continue
        for seg in re.split(r'[。，,;；、\n]',text):
            if not seg or _OLD.search(seg) or len(seg)>220:continue
            for kind,v,x in _readings(seg):
                label=_label(kind,v,x)
                scope='图面 OCR 候选' if r.get('drawing_ocr') else r['role']+'文字'
                put(r,kind+'设备规格',label,label,scope)
                side='drawing' if r['role']=='图纸' else 'ref'
                data[kind][side][(v,x)].append((r,seg))
    for kind,sets in data.items():
        refs,draw=sets['ref'],sets['drawing']
        if not refs or not draw:continue
        def same(a,b):
            return a[1]==b[1] and (not a[0] or not b[0] or a[0]==b[0])
        new_in_scope=any(_NEW.search(seg) for li in draw.values() for _,seg in li)
        for pair,entries in draw.items():
            if any(same(pair,key) for key in refs):continue
            explicit=[r for r,seg in entries if _NEW.search(seg)]
            item=explicit[0] if explicit else entries[0][0]
            if not explicit and new_in_scope:continue
            if len(refs)!=1 or not explicit and len(draw)>1:
                note(item['file'],kind+'存在多规格或多分组。请按站点、现状与新建分别核实图纸和清单。',item['loc'])
                continue
            key=next(iter(refs))
            evidence=refs[key]
            sources={r['role'] for r,_ in evidence}
            if not explicit and len(sources)<2:
                note(item['file'],kind+'规格候选与单份参考不一致，新旧范围尚不清楚。',item['loc'])
                continue
            other=min((r for r,_ in evidence),key=lambda r:('清单','预算','说明').index(r['role']))
            refs_label='、'.join(dict.fromkeys(r['file']+' '+r['loc'] for r,_ in evidence))[:190]
            other=dict(other,text=other['text']+'；同规格位置 '+refs_label)
            warning='核实新旧、单体电压与容量、分组及变更批次。' if kind=='蓄电池' else ('区分机架额定容量与实际安装容量。' if kind=='UPS' else '区分制冷量和输入功率，不能将匹数直接作为千瓦数。')
            warn('图内设备规格',kind+'图面 '+_label(kind,*pair)+' 与其他册 '+_label(kind,*key),item,other,
                 '回看图面引线和原始文字，排除 OCR 误读。'+warning,
                 level='优先核对' if explicit and len(sources)>=2 else '一般核对')
