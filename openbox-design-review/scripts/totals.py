"""Bounded, static checks of visible, named vertical totals in XLSX sheets."""
import re
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation

LABEL = re.compile(r'(?:^|[一二三四五六七八九十\d)）.、:：]|[\u4e00-\u9fff]{1,8})(?:小计|合计|总计|累计|汇总)(?:$|[（(【:：/，,。元数量费用金额])')
SPECIAL = re.compile(r'其中|折扣|折后|折前|折减|税前|税后|不计|另计|不含|利旧|备选|暂不|不纳入|暂列|扣除|减去|上浮|下浮|调整|暂估|已含|另列|历史|废弃|示例|模板|备查|仅供|不打印|重复|分项|分部|单独|优惠|折让|附注')
REF = re.compile(r'([A-Z]{1,3})([1-9]\d{0,6})(?::([A-Z]{1,3})([1-9]\d{0,6}))?')
INDEX = re.compile(r'!([A-Z]{1,3})(\d{1,7})(?::[A-Z]{1,3}\d{1,7})?$')
SUB = re.compile(r'^[（(]\d+[）)]\.?$')

def parse(expr, col, index):
    """A list of same-column bounds, retaining duplicates. Never expand arbitrary ranges."""
    if not expr or len(expr)>750 or '!' in expr:
        return []
    t=expr.strip().lstrip('=').replace('$','').upper()
    if re.search(r'[\dA-Z]\s+[\dA-Z]', t):
        return []
    t=re.sub(r'\s','',t)
    m=re.fullmatch(r'ROUND(?:UP|DOWN)?\((.*),-?\d{1,2}\)',t)
    if m:t=m[1]
    blocks=[]
    for term in t.split('+'):
        match=re.fullmatch(r'SUM\(([^()]+)\)',term)
        if not match and (':' in term or ',' in term):return []
        for part in match[1].split(',') if match else [term]:
            r=REF.fullmatch(part)
            if not r or r[1]!=col or (r[3] and r[3]!=col):return []
            a,b=sorted((int(r[2]),int(r[4] or r[2])))
            if b>=index or len(blocks)>=64:return []
            blocks.append((a,b))
    return blocks if len(blocks)>1 or 'SUM(' in t else []

def number(value):
    s=str(value)
    if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d{1,3})?',s) or len(s)>50:return None
    try:
        v=Decimal(s)
        return v if v.is_finite() and -70<=v.adjusted()<=70 else None
    except InvalidOperation:return None

def fmt(v):
    if v is None:return '无可用数值缓存'
    if not v:return '0'
    return format(v,'.14g').rstrip('0').rstrip('.') if '.' in format(v,'.14g') and 'e' not in format(v,'.14g').lower() else format(v,'.14g')

def label(row):
    return any(LABEL.search(re.sub(r'\s+','',str(v))) for _,v in row['cells'] if len(str(v))<=48)

def excluded(row):
    if SPECIAL.search(row['text'][:240]):return True
    return any(SUB.fullmatch(t.strip()) for _,t in row['cells'][:1])

def rownumber(row):
    t=dict(row['cells']).get('A','').strip()
    return int(t) if re.fullmatch(r'[1-9]\d{0,5}',t) else None

def compare(sheet, col, n, blocks, total, vals, detail, titles):
    """Return only non-zero numeric evidence with a clear neighbour in the same band."""
    left=min(a for a,b in blocks);right=max(b for a,b in blocks)
    start=max(1,left-1)
    if n-start>5000:return [],'跨越超过 5000 行'
    counts={i:sum(a<=i<=b for a,b in blocks) for i in vals if start<=i<n}
    repeated=[i for i,cnt in counts.items() if cnt>1 and vals[i]]
    hits=[]
    if repeated:
        hits.append(('重复引用',sorted(repeated),False))
    if any(left<=i<n for i in titles):
        return hits,'范围跨小计或分段'
    if excluded(total) or SPECIAL.search(total['section']):
        return hits,'存在折扣、分项或排除口径'
    active=[i for i in sorted(counts) if vals[i] and i in detail and i not in titles]
    included=[i for i in active if counts[i]]
    if not included:return hits,'缺少可比明细'
    # Parent and component entries can legitimately appear in one group of rows.
    if any(excluded(detail[i]) for i in active if i>=left) or any(
            i>=left and excluded(r) for i,r in sheet.items() if start<=i<n and not counts.get(i)):
        return hits,'明细含分项、折扣或特殊口径'
    missing=[]
    for i in active:
        if counts[i] or excluded(detail[i]):continue
        ref=min(included,key=lambda j:abs(i-j))
        if abs(i-ref)>12:continue
        if i<left and (i!=left-1 or ref!=left):continue
        if i>right and (i>right+8 or ref<right-4):continue
        r,t=detail[i],detail[ref]
        a,b=rownumber(r),rownumber(t)
        if a and b and (a-b)*(i-ref)<=0:continue
        if a and b and abs(a-b)>abs(i-ref)+1:continue
        if i<left and not (a and b and b-a==1):continue
        # Require adjacent content in a comparable schema; isolated amounts are ambiguous.
        keys={k for k,v in r['cells'] if k!=col}
        if not keys.intersection(k for k,v in t['cells'] if k!=col):continue
        if any(j in titles or excluded(sheet[j]) for j in range(min(i,ref)+1,max(i,ref)) if j in sheet):continue
        if abs(i-ref)>1 and not (a and b) and not (left<i<right):continue
        missing.append(i)
    if missing:
        hits.append(('可能漏行',missing,True))
    return hits,None

def review_totals(rows,put,warn,note):
    groups=defaultdict(dict)
    for r in rows:
        if r.get('hidden') or not r.get('cells') or 'raw' not in r:continue
        m=INDEX.search(r['loc'])
        if not m:continue
        groups[r['file'],r['section']][int(m[2])]=r
    stats=defaultdict(Counter)
    for (file,section),sheet in groups.items():
        titles={i for i,r in sheet.items() if label(r)}
        if not titles:continue
        columns={}
        for n in sorted(titles):
            total=sheet[n]
            for col,(v,expr) in total['raw'].items():
                if not expr or not re.search(r'SUM\s*\(|[A-Z]\$?\d+\s*\+',expr,re.I):continue
                stat=stats[file]
                blocks=parse(expr,col,n)
                if not blocks:
                    stat['其他公式']+=1
                    continue
                stat['可解析']+=1
                if stat['可解析']>1800 or len(columns)>=96 and col not in columns:
                    stat['超限']+=1
                    continue
                if col not in columns:
                    vals={j:number(r['raw'][col][0]) for j,r in sheet.items() if col in r['raw']}
                    vals={j:x for j,x in vals.items() if x is not None}
                    detail={j:r for j,r in sheet.items() if j in vals and len(r['cells'])>1}
                    columns[col]=(vals,detail)
                vals,detail=columns[col]
                hits,reason=compare(sheet,col,n,blocks,total,vals,detail,titles)
                if reason:stat[reason]+=1
                for kind,ids,possible in hits:
                    where=f'{section}!{col}{n}'
                    positions=[f'{col}{j}' for j in ids]
                    short='、'.join(positions[:6])+(' 等 '+str(len(ids))+' 处' if len(ids)>6 else '')
                    focus=detail.get(ids[0],sheet[ids[0]])
                    shown='；'.join(f'{col}{j}={fmt(vals[j])}' for j in ids[:6])
                    evidence='；'.join(str(v) for k,v in focus['cells'][:4] if k!=col)[:100]
                    a=dict(total,loc=where,text=f'{col}{n}={expr}，缓存 {fmt(number(v))}。'+total['text'][:90])
                    b=dict(focus,loc=f'{section}!'+short,text=shown+'。首行明细 '+evidence)
                    put(a,'汇总范围',expr,expr,'同表同列按引用检查')
                    put(b,'范围外明细' if possible else '重复计入明细',shown,short,'可见非零缓存')
                    action=('对照小计口径、分段、排除项及下游取费后确认是否纳入，不直接调整总额。' if possible
                            else '同一单元格被多次加总，核实是否有意加权，再核对后续汇总。')
                    warn('汇总范围',f'{col}{n} {kind}，{short}（首项 {fmt(vals[ids[0]])}）',a,b,action)
    for f,c in stats.items():
        n=c['可解析']-c['超限']
        skip='、'.join(f'{k} {v}' for k,v in c.items() if k!='可解析' and v)
        note(f,f'同表同列解析 {n} 个具名合计公式。仅查可见非零缓存、近邻同类明细和直接重复引用。隐藏或缺缓存项、跨表、混合口径和复杂表达式需人工复核。'+('未完整检查类别和数量：'+skip+'。' if skip else ''),'汇总范围')
