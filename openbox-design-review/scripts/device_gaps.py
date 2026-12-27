"""Escalate supported equipment gaps, never infer missing cost from an unmatched name."""
from collections import defaultdict, namedtuple
import re
from scope import compact, devices, MANY

_NAME = re.compile(r'项目|项目名称|名称|工作内容|设备(?:名称|材料名称|名称及规格|或材料名称)?|材料名称|器材名称|工程名称')
_QTY = re.compile(r'数量|工程量|本期数量|本期新增|新增数量|设计数量|设备数量')
_INDEX = re.compile(r'序号|项号|编号')
_NEW = re.compile(r'新建|新增|新装|新购|新配|增设|增配|添置')
_IGNORE = re.compile(r'利旧|移[装机位]|迁移|拆除|拆旧|拆卸|回收|原有|现有|已有|保留|改造原|返还|库存|暂列|'
                     r'取消|不新|无需|无须|不含|不计|未计|不再|远期|预留|可选|备选|规划|暂不|非本|示例|样表|'
                     r'甲供|甲方|自备|自购|业主供|无偿|另[计列购供册项行包]|分册|其他项目|随附|配套提供|'
                     r'包含|已含|含在|合并|综合计价|打包|计入|并入|包干|统供|统购|其他专业|其他工程|不在本')
_PARTS = re.compile(r'配件|附件|辅材|支架|底座|电缆|电线|接线|网线|管道|保护|维护|维修|保养|检测|调试|运输|'
                    r'基础|接口|模块安装费|人工|运费|测试|费用|台班|利旧|搬迁|接地')
_DEVUNIT = re.compile(r'台|套|架|组|只|座|面|块|个|柜')
# Some common aliases are useful for ruling out a gap, not for proving one.
_ALIAS = {
    '空调': r'恒温恒湿|制冷设备|风冷机|冷却机组|冷源|空调机组|A/C|空冷机|室外机|室内机|(?<![A-Z])KT(?![A-Z])',
    '蓄电池':r'电池|电瓶|储能柜', '开关电源':r'组合电源|直流供电|整流',
    'UPS':r'不间断供电|后备电源', '配电':r'配电|电源分配', '机柜':r'机柜|机架',
    '油机':r'发电机', 'ATS':r'双电源|切换开关', '监控':r'动环|监控',
}
_ITEM = namedtuple('_ITEM','row number name unit q fresh')
def _tags(s):
    return devices(s)|{k for k,pattern in _ALIAS.items() if re.search(pattern,s)}

def _budget_kinds(text,aliases):
    out=_tags(text)
    for a,b,ka,kb in aliases:
        if a in text or b in text:out.update(ka|kb)
    return out

def _tables(rows):
    """A break in a visible table or an intervening unread row breaks alignment."""
    heads={}
    by=defaultdict(list)
    for r in rows:
        if r.get('role') not in ('预算','清单','说明') or not r.get('cells'):continue
        key=r['file'],r['section']
        if r.get('hidden') or r.get('ocr') or r.get('drawing_ocr'):
            if key in heads:by[heads[key][0]].append(None)
            continue
        vals={k:compact(str(v)) for k,v in r['cells']}
        name=[k for k,v in vals.items() if _NAME.fullmatch(v)]
        qty=[k for k,v in vals.items() if _QTY.fullmatch(v)]
        if name and qty:
            heads.pop(key,None)
            unit=[k for k,v in vals.items() if v in ('单位','计量单位')]
            index=[k for k,v in vals.items() if _INDEX.fullmatch(v)]
            if len(name)==len(qty)==len(unit)==1 and len(index)<=1:
                heads[key]=((*key,r['loc']),name[0],qty[0],unit[0],index[0] if index else None,
                            bool(_NEW.search(vals[qty[0]])))
            continue
        if key not in heads:continue
        table,n,q,u,i,fresh=heads[key]
        seq=vals.get(i,'');amount=vals.get(q,'')
        if re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?',amount):amount=amount.replace(',','')
        if not vals.get(n) or not vals.get(u) or not re.fullmatch(r'\d{1,12}(?:\.\d{1,16})?',amount) or float(amount)<=0:
            by[table].append(None)
            continue
        by[table].append(_ITEM(r,int(seq) if re.fullmatch(r'\d{1,6}',seq) else None,
                                vals[n],vals[u],amount,fresh or bool(_NEW.search(compact(r['text'])))))
    return by

def _adjacent(a,b):
    # A physically missing row can be an unread quantity, not a real gap.
    def row(x):
        m=re.search(r'(?:![A-Z]+|行)(\d+)(?::[A-Z]+\d+)?$',x.row['loc'])
        return int(m[1]) if m else None
    n,m=row(a),row(b)
    return n is None or m is None or m==n+1

def _same_phase(a,b):
    def phases(x):
        return set(re.findall(r'方案[一二三四五六七八九十\dA-Z]+|[一二三四五六七八九十\d]+期',compact(x.row['section'])))
    sa,sb=phases(a),phases(b)
    return not sa or not sb or sa==sb

def _pair(a,b):
    if not a or not b or a.name==b.name:return None
    return (a.name,a.unit,b.name,b.unit)

def _mark_evidence(rows,kind,quantity):
    """Count literal vector text only on a uniquely titled before/after pair."""
    if kind!='空调':return None
    labels=defaultdict(list);titles=defaultdict(dict)
    for r in rows:
        if (r.get('role')!='图纸' or r.get('hidden') or r.get('drawing_ocr') or r.get('ocr')
            or not re.fullmatch(r'物理页\d+',r['section'])):continue
        key=r['file'],r['section']
        s=compact(r['text'])
        if s=='KT':labels[key].append(r)
        m=re.fullmatch(r'(.{1,48}?)(现状|改造前|改造后|改造|新建后)(?:平面布置|平面|示意|布置)?图',s)
        if m:titles[key][m[1]]='前' if m[2] in ('现状','改造前') else '后'
    if len(titles)!=2 or any(len(v)!=1 for v in titles.values()):return None
    before,after=sorted(titles,key=lambda k:0 if '前' in titles[k].values() else 1)
    if before[0]!=after[0] or set(titles[before])!=set(titles[after]) or '后' not in titles[after].values() or '前' not in titles[before].values():return None
    a,b=labels[before],labels[after]
    if not a or len(b)-len(a)!=quantity:return None
    return (a[0],b[0],len(a),len(b))

def review_device_gaps(all_rows,put,warn,note,aliases=None):
    """Check single equipment lines only when the neighboring lines agree."""
    budgets={r['file'] for r in all_rows if r.get('role')=='预算' and not r.get('hidden')}
    if len(budgets)!=1:return
    synonyms=[(a,b,_tags(a),_tags(b)) for a,b in
              ((compact(k),compact(v)) for k,v in (aliases or {}).items()) if a and b]
    covered=set()
    for r in all_rows:
        if r.get('hidden') or r.get('role') not in ('预算','清单','说明','图纸'):continue
        s=compact(r['text'])
        if r['role']=='预算':
            covered.update(_budget_kinds(s,synonyms))
        elif _IGNORE.search(s):
            covered.update(_tags(s))
        if r['role'] in ('说明','清单','预算') and (MANY.search(s) or
           re.search(r'(?:设备|主材)(?:统一|全部|均|由建设单位)?(?:甲供|自购|另册|另行采购|另列|另计|不在本|不含在)',s)):return
    tables=_tables(all_rows)
    aligns=defaultdict(list)
    candidates=defaultdict(list)
    description=defaultdict(list)
    for (file,section,_),items in tables.items():
        if file in budgets:
            for a,b in zip(items,items[1:]):
                key=_pair(a,b)
                if key and _adjacent(a,b):aligns[key].append((a,b))
            continue
        if _IGNORE.search(section):continue
        for a,b in zip(items,items[1:]):
            if _pair(a,b) and a.row['role']=='说明' and _adjacent(a,b):
                description[_pair(a,b)].append((a,b))
        for a,x,b in zip(items,items[1:],items[2:]):
            if not x or not x.fresh or not _pair(a,b) or not _DEVUNIT.fullmatch(x.unit):continue
            if not _adjacent(a,x) or not _adjacent(x,b):continue
            if not re.fullmatch(r'\d{1,7}(?:\.0+)?',x.q) or _PARTS.search(x.name) or _IGNORE.search(compact(x.row['text'])):continue
            kinds=devices(x.name)
            if len(kinds)!=1 or kinds&covered:continue
            kind=next(iter(kinds))
            if any((_tags(n)&{kind}) for n in (a.name,b.name)):continue
            candidates[kind].append((a,x,b))
    for kind,records in candidates.items():
        # Avoid mixing alternative quantities and separate site schedules.
        if len({(x.name,x.q,x.unit,_pair(a,b)) for a,x,b in records})!=1:continue
        a,x,b=max(records,key=lambda triple:triple[1].row['role']=='清单')
        hits=aligns.get(_pair(a,b),[])
        if len(hits)!=1:continue
        left,right=hits[0]
        if not _same_phase(x,left) or _IGNORE.search(left.row['section']):continue
        count=int(float(x.q))
        gap=(x.number is not None and a.number==left.number==x.number-1 and b.number==right.number==x.number+1)
        mark=_mark_evidence(all_rows,kind,count)
        if not gap and not mark:continue
        first,last=left.row,right.row
        anchor=dict(first,loc=first['loc']+' 至 '+last['loc'],
                    text='相邻两项：'+first['text'][:70]+'；'+last['text'][:70])
        detail=f'序号 {left.number} 跳至 {right.number}' if gap else '前后两项可对齐'
        title=f"{x.row['role']}列{x.name} {count}{x.unit}，可见预算{detail}，未见对应设备项"
        action='核对甲供、利旧、另册、合并计价及版本，不能仅凭单边记录认定漏计或补价。'
        if gap and x.row['role']=='清单':
            refs=[u.row['file']+' '+u.row['section'] for u,v in description.get(_pair(a,b),[])
                  if (u.number,v.number)==(a.number,b.number) and _same_phase(x,u)]
            if refs:action='说明中也有相同跳号（'+'、'.join(dict.fromkeys(refs[:2]))+'）。'+action
        if mark:
            before,after,old,new=mark
            action=(f"{before['file']} {before['section']}→{after['section']}，独立 KT 文字 {old}→{new} 处，"
                    '仅供核对图例，不按符号计量。'+action)
            for row,n in ((before,old),(after,new)):
                put(row,'图面 KT 文字',str(n)+'处',str(n),'同名图面文字，非设备数量')
        put(x.row,'设备列项待核',x.name+' '+str(count)+x.unit,kind,'单边列项')
        warn('设备列项',title,x.row,anchor,action)
