"""Targeted fee cross-checks. Read only cached precedents, never evaluate workbook code."""
from decimal import Decimal as D, ROUND_UP, ROUND_HALF_UP, DecimalException
from collections import defaultdict
import re
import unicodedata

KIND = {'审计费': '审计费', '安全生产费': '安全生产费', '建设期利息': '建设期利息',
        '建设期贷款利息': '建设期利息'}
REF = r"(?:(?:'[^'\[\]]{1,90}'|[\w（）()]{1,80})!)?[A-Za-z]{1,3}[0-9]{1,7}"
NUM = r'[0-9]{1,12}(?:\.[0-9]{1,15})?'
TERM = re.compile(rf'({REF})\*({NUM}|{REF})(%?)')
ADDR = re.compile(r'!([A-Z]+)(\d+)(?::[A-Z]+\d+)?$')


def fmt(x):
    s = format(x, 'f')
    return s.rstrip('0').rstrip('.') if '.' in s else s


def numeric(x):
    if not re.fullmatch(r'-?\d{1,19}(?:\.\d{1,22})?(?:[Ee][-+]?\d{1,2})?', x or ''):
        raise ValueError
    return D(x)


def split_outer(text, sep):
    """Split only outside sheet name quotes and balanced parentheses."""
    parts=[]
    depth=start=0
    quoted=False
    for i,c in enumerate(text):
        if c=="'":quoted=not quoted
        elif not quoted:
            if c=='(':depth+=1
            elif c==')':depth-=1
            elif not depth and c==sep:
                parts.append(text[start:i])
                start=i+1
            if not 0<=depth<=10:raise ValueError
    if quoted or depth:raise ValueError
    return parts+[text[start:]]


def fraction(term,get):
    """Only positive scalar divisors and parenthesized products, never calls."""
    groups=[]
    for _ in range(10):
        parts=split_outer(term,'/')
        term=parts[0]
        groups=parts[1:]+groups
        if not (term.startswith('(') and term.endswith(')')):break
        term=term[1:-1]
    if len(groups)>8:raise ValueError
    values=[]
    for g in groups:
        atoms=split_outer(g[1:-1],'*') if g.startswith('(') and g.endswith(')') else [g]
        for a in atoms:
            if len(values)>=8:raise ValueError
            if re.fullmatch(NUM,a):v=D(a)
            elif get is not None and re.fullmatch(REF,a):v=get(a)
            else:raise ValueError
            if not isinstance(v,D) or not v.is_finite() or v<=0:raise ValueError
            values.append(v)
    return term,values


def _sum_base(term):
    # Restrict SUM to an explicit list of cells or one local vertical interval.
    # Expanding a short range is safe only if every reference has numeric data.
    if not term.upper().startswith('SUM('):
        return term
    m=re.fullmatch(rf'SUM\(([^()]+)\)\*({NUM}|{REF})(%?)',term,re.I)
    if not m:raise ValueError
    coords=m[1].split(',')
    if len(coords)==1:
        span=re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6}):\1([1-9][0-9]{0,6})',coords[0],re.I)
        if not span or not 0<int(span[3])-int(span[2])<12:raise ValueError
        coords=[span[1]+str(i) for i in range(int(span[2]),int(span[3])+1)]
    if not 2<=len(coords)<=12 or not all(re.fullmatch(REF,c) for c in coords):
        raise ValueError
    return '('+'+'.join(coords)+')*'+m[2]+m[3]


def calculate(expr, get, trace=None):
    """A narrow grammar for literal rates, IF thresholds and rounded products."""
    if len(expr)>800 or re.search(r"'[^']*\$[^']*'",expr):
        raise ValueError
    s = expr.lstrip('=').replace('$', '').strip()
    if "'" not in s:
        s = re.sub(r'\s*([()+*/<>,%-])\s*',r'\1',s)
    if len(s) > 800 or any(c in s for c in '[]"'):
        raise ValueError
    rounding = re.fullmatch(r'ROUND(UP)?\((.*),([0-9])\)', s, re.I)
    if rounding:
        s = rounding[2]
    # Follow only an observed IF branch. Missing references never imply zero.
    for _ in range(8):
        if not s.upper().startswith('IF('):
            break
        m = re.fullmatch(rf'IF\(({REF})(?:/({NUM}))?(<=|<|>=|>)({NUM}),([^,()]+)(?:,(.+))?\)', s, re.I)
        if not m or D(m[2] or 1)<=0:
            raise ValueError
        a, b = get(m[1]) / D(m[2] or 1), D(m[4])
        hit = {'<':a<b, '<=':a<=b, '>':a>b, '>=':a>=b}[m[3]]
        if trace is not None:
            trace.append('条件 '+m[1]+('/'+m[2] if m[2] else '')+m[3]+m[4]+'（左值 '+fmt(a)+'，'+('成立' if hit else '不成立')+'）')
        s = m[5] if hit else m[6]
        if not s:
            raise ValueError
    if len(s)>240:
        raise ValueError
    base, rates = D(0), set()
    pieces=[fraction(t,get) for t in split_outer(s,'+')]
    group = re.fullmatch(rf'\((.+)\)\*({NUM}|{REF})(%?)', _sum_base(pieces[0][0])) if len(pieces)==1 else None
    if group:
        # Only a sum/difference of scalar cell references and constants is allowed.
        addend = re.compile(rf'([+-]?)({REF}|{NUM})(?=[+-]|$)')
        pos=0
        source=group[1]
        references=0
        breakdown=[]
        while pos<len(source):
            m=addend.match(source,pos)
            if not m or (pos and not m[1]):
                raise ValueError
            pos=m.end()
            scalar=bool(re.fullmatch(NUM,m[2]))
            references+=int(not scalar)
            amount=D(m[2]) if scalar else get(m[2])
            if not isinstance(amount,D) or not amount.is_finite():raise ValueError
            base+=(-amount if m[1]=='-' else amount)
            if trace is not None:
                breakdown.append(m[1]+m[2]+('' if scalar else '（'+fmt(amount)+'）'))
            if trace is not None and (scalar or m[1]=='-'):
                typ='扣减' if m[1]=='-' else '增加'
                trace.append('基数'+typ+('常数 '+m[2] if scalar else '引用 '+m[2]+'（缓存 '+fmt(amount)+'）'))
        if not references:
            raise ValueError
        if trace is not None and references>1:
            trace.append('复合基数明细 '+''.join(breakdown))
    for term,factors in pieces:
        m = group or TERM.fullmatch(term)
        if not m:
            raise ValueError
        val = D(m[2]) if re.fullmatch(NUM, m[2]) else get(m[2])
        rate = val / (100 if m[3] else 1)
        divisor=D(1)
        if not m[3] and factors and factors[0] in (100,1000,10000):
            rate=rate/factors.pop(0)
        for factor in factors:divisor*=factor
        if trace is not None and factors:
            msg='费率后除数 '+' × '.join(fmt(v) for v in factors)+'，合计除以 '+fmt(divisor)
            if msg not in trace:trace.append(msg)
        if divisor<=0 or not 0<rate<1 or rate>=divisor:
            raise ValueError
        rates.add((rate*100, divisor))
        if not group:base += get(m[1])
    if len(rates) != 1:
        raise ValueError
    rate, divisor = rates.pop()
    actual = rate / divisor
    result = base * actual / 100
    if rounding:
        result = result.quantize(D(1).scaleb(-int(rounding[3])), rounding=ROUND_UP if rounding[1] else ROUND_HALF_UP)
    return rate, actual, base, result


def clean(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC',s[:1500])).replace('÷','/')


INTEREST='建设期利息'
_SHORT=re.compile(r'(?:银行)?(?:贷款|借款)利息(?:费)?')
_LABEL=re.compile(r'(?:(?:[0-9一二三四五六七八九十]+[、.:]|[(][0-9一二三四五六七八九十]+[)]))?'
                  r'((?:本期|本项目|工程)?(?:银行)?(?:贷款|借款)利息(?:费)?)(?:[(](?:元|万元|含税|不含税)[)])?')
_EXCLUDED=re.compile(r'非建设期|存量|存款|原有|既有|历史|往年|上年|上期|以前年度|运营期|运营阶段|生产期|经营期|'
                     r'流动资金|逾期|偿还|还本|还款|利息收入|利息收益|应收利息|收入|贴息|罚息|利息税|'
                     r'举例|示例|算例|例如|不得计取|不计取|不计列|不再计|未计取|不含利息')


def _short_label(r,t):
    """Use exact budget cells, never a substring in notes or in another schedule."""
    if r.get('role') not in (None,'预算','估算') or _EXCLUDED.search(t) or _EXCLUDED.search(r['section']):
        return None
    if '建设期' in t or any(k in t for k in KIND):
        return None
    cells=[clean(x) for _,x in r.get('cells',[]) if x] or t.split('|')
    labels=[m[1] for c in cells[:4] if (m:=_LABEL.fullmatch(c))]
    if len(labels)!=1 or len(_SHORT.findall(t))!=1:
        return None
    # Before the label permit only an optional sequence/section number.
    for c in cells:
        if _LABEL.fullmatch(c):return labels[0]
        if not re.fullmatch(r'[\d一二三四五六七八九十().、-]+',c):break
    return None


def _term_unresolved(t):
    # A nominal annual rate with a verbal term alone is not an effective rate.
    return (re.search(r'半年|季度|个月|月计|年利率|年化|按年',t)
            and not re.search(r'[%‰]\)?/',t))


def _interest_text(t):
    if _EXCLUDED.search(t) or _term_unresolved(t):return ''
    t=t.replace('建设期借款利息','建设期贷款利息')
    if INTEREST in t or '建设期贷款利息' in t:return t
    # Keep shorthand in explanatory text local to the same unambiguous clause.
    if len(_SHORT.findall(t))!=1:return ''
    m=re.search(r'(?:^|[|:。;、)]|(?:本工程|本项目|建设期间|本期)(?:的)?)'
                r'(?P<name>(?:银行)?(?:贷款|借款)利息(?:费)?)'
                r'(?=[=:|（(]|按|取|计|为|以|采用|等于|费率|[\d])',t)
    if not m:return ''
    tail=t[m.end():]
    if not re.match(r'[^;。]{0,65}[%‰]',tail) or re.search(r'费率表|增值税|年利率为|利息收入|利率上限|其他费用',tail):
        return ''
    return INTEREST+tail


def rate_text(t, key):
    if key==INTEREST:
        t=_interest_text(t)
    for label, k in KIND.items():
        if key != k or label not in t:
            continue
        tail = t.split(label,1)[1][:70]
        if re.search(r'\$|!|增值税|销项税|税率|例如|举例|如总投资|通信工程是|不计取|不计列|未计取|不得计取',tail):
            continue
        m = re.search(rf'(?<![\d.])({NUM})([%‰])\)?',tail)
        if m and not re.search(r'[%‰]',tail[m.end():]):
            if re.search('以上|以下|超过|分档|分层|累进|不高于|不低于|至|区间',tail[:m.start()]):continue
            remaining=tail[m.end():].replace('×','*')
            # Text supports literal divisors only. Reject incomplete fractions.
            suffix=re.match(r'(?:/(?:\([0-9.*]+\)|[0-9.]+))*',remaining)[0]
            if remaining[len(suffix):].startswith(('/', '*','+','-')):continue
            try:
                _,factors=fraction('x'+suffix,None)
            except ValueError:continue
            divisor=D(10 if m[2]=='‰' else 1)
            for v in factors:divisor*=v
            return D(m[1])/divisor


MUL={'元':D(1),'万元':D(10000),'万':D(10000),'亿元':D(100000000),'亿':D(100000000)}
UNIT=r'(?:万元?|亿元?|元)'
BAND=re.compile(rf'(?<![\d.])(?:(?:({NUM})({UNIT})?(?:至|到|~|～|—|-))?({NUM})({UNIT})(以下|以内|以上|及以下|及以上)?|(?:不超过|低于|小于|超过|大于)({NUM})({UNIT}))(?:的部分|部分|的)?(?:[:|,]|按|取|为|计取|费率|执行|是){{0,10}}({NUM})([%‰])')


def bands(t):
    for m in BAND.finditer(t):
        if not (m[1] or m[5] or m[6]):continue
        low=D(0)
        high=D(m[3] or m[6])*MUL[m[4] or m[7]]
        if m[1]:low=D(m[1])*MUL[m[2] or m[4]]
        elif m[5] in ('以上','及以上') or m[0].startswith(('超过','大于')):
            low,high=high,D('Infinity')
        if high>low:
            yield (low,high,D(m[8])/(10 if m[9]=='‰' else 1),m[0])


def gather(rows,i,t):
    r=rows[i];end=r
    if ('审计费' in t and re.search('分档|累进|分层|审计费$|工程审计费包括',t)) or (
        '安全生产费' in t and re.search('通信工程|建筑工程|电力工程',t)):
        for item in rows[i+1:i+9]:
            if item['file']!=r['file'] or item['section']!=r['section'] or item['hidden'] or len(t)>1300:break
            part=clean(item['text'])
            if not part or re.search('举例|备注|算例|例如|示例|如总投资|^第.{1,3}条',part) or t.endswith('。'):break
            if '审计费' in t and not re.search('审计费|费率|投资|[万亿‰%]|分层|分档|累进',part):break
            if '安全生产费' in t and not re.search('通信工程|建筑工程|电力工程',part):break
            t+=part
            end=item
    return t,(r if end is r else dict(r,text=t,loc=r['loc']+' 至 '+end['loc']))


def review_fees(rows,put,warn,note):
    grids=defaultdict(dict)
    amounts=defaultdict(set)
    professions={}

    cache, docs, included = {}, defaultdict(list), []
    sheets, totals = [], defaultdict(list)
    for i,r in enumerate(rows):
        addr = ADDR.search(r['loc'])
        if addr:
            if not r['hidden']:
                for u in re.findall(r'(?:(?:金额|单位|费用|造价)[:(])(元|万元|亿元)(?=[)|,。]|$)', clean(r['text'])):
                    amounts[r['file'],r['section']].add(u)
            for col,(v,_) in r.get('raw',{}).items():
                if v:
                    cache[r['file'],r['section'],col+addr[2]] = (v,r['hidden'])
            if not r['hidden'] and re.search(r'合\s*计|小\s*计|总\s*计',r['text'][:70]):
                totals[r['file'],r['section']].append((addr[2],r))
            if not r['hidden']:
                t=clean(r['text'])
                short=_short_label(r,t) if _SHORT.search(t) else None
                if short or any(k in t for k in KIND) or '建设期借款利息' in t:
                    sheets.append((addr[2],r,short))
            continue
        if r['hidden'] or r.get('role')=='图纸':
            continue
        t = clean(r['text'])
        if not (any(k in t for k in KIND) or _SHORT.search(t)) or re.search(r'例如|例如下|举例|举例如|费率示例|举个例子|如总投资|算例', t):
            continue
        if re.search(r'如[^,，。;]{0,12}审计费.{0,12}为\d+万元|审计费计算方法.{0,90}估算如下', t):
            continue
        ct,context=gather(rows,i,t)
        if '安全生产费' in ct and re.search('通信工程|建筑工程|电力工程',ct):
            values={D(x)/(10 if unit=='‰' else 1) for x,unit in re.findall(rf'({NUM})([%‰])',ct)}
            if len(values)>1:
                hint='、'.join(fmt(x)+'%' for x in sorted(values))
                if hint not in professions:
                    professions[hint]=context
                    put(context,'安全生产费分专业费率',hint,hint,'未选定专业')
                    note(r['file'],'安全生产费按专业列有 '+hint+'，需按本期施工对象和费用归属核对，不自动选用。',context['loc'])
                continue
        if '元' in ct or '万' in ct or '亿' in ct:
            listed=list(bands(ct))
            if listed:
                for key in sorted(set(KIND.values())):
                    if not any(k==key and label in ct for label,k in KIND.items()):continue
                    for low,high,val,text in listed:
                        k=low,high,val,text
                        if k not in grids[key]:
                            grids[key][k]=(context,bool(re.search('差额|分层|累进|分段',ct)))
                            put(context,key+'分档依据',text,fmt(val)+'%','说明分档，适用范围待核')
                continue
        follow = rows[i+1] if i+1<len(rows) else None
        if (follow and follow['file']==r['file'] and follow['section']==r['section'] and not follow['hidden']
            and not t.endswith(('。',';','!')) and t.endswith(('安全生产费','审计费','利息','建筑安装工程','建安费','×','*','的','按'))):
            t += clean(follow['text'])[:80]
            r = dict(r,text=t,loc=r['loc']+' 至 '+follow['loc'])
        if (re.search(r'安全生产费用?(?:已|均|含税价已|由厂家)?(?:包含在|含在|计入|包含于|不再[另单]|不另)',t)
            or re.search(r'(?:设备费|包安装|设备报价|合同价).{0,20}(?:已含|已包括|已包含).{0,8}安全生产费',t)):
            included.append(r)
            put(r,'安全生产费包含说明','已含或不另计','包含关系','说明原文')
        if (INTEREST in t or _SHORT.search(t)) and not _EXCLUDED.search(t) and _term_unresolved(t) and '%' in t:
            note(r['file'],'利息说明有计息期间或年化费率，未找到明确折算除数。请核对期限、贷款比例和公式，未自动按全年计息。',r['loc'])
        for key in sorted(set(KIND.values())):
            rate = rate_text(t,key)
            if rate is not None:
                docs[key].append((rate,r))
                put(r,key+'文本费率',fmt(rate)+'%',fmt(rate),'说明折算')
    for rn,r,short in sheets:
        t = clean(r['text']).replace('建设期借款利息','建设期贷款利息')
        if short:t=t.replace(short,INTEREST,1)
        names = {k for label,k in KIND.items() if label in t}
        if INTEREST in names and (_EXCLUDED.search(t) or _EXCLUDED.search(r['section'])):continue
        if len(names)!=1 or re.search(r'增值税率|税率表|总计\||合计\|',t):
            continue
        key = names.pop()
        caption = rate_text('|'.join(t.split('|')[:3]),key)
        if caption is None:
            first = t.split('%',1)
            if len(first)==2 and not re.search(r'税率|增值税',first[0]):
                caption = rate_text(first[0]+'%',key)
        formulas, skipped = [], []
        for col,(v,f) in r.get('raw',{}).items():
            if not f or '*' not in f or '"' in f:
                continue
            if not v:
                skipped.append(col+rn)
                continue
            refs,trace = [],[]
            def get(ref):
                sh,_,cell = ref.rpartition('!')
                sh = sh.strip("'") or r['section']
                if sh == r['section'] and cell.upper() == col+rn:
                    raise ValueError
                value,hidden = cache[r['file'],sh,cell.upper()]
                refs.append(ref+('（隐藏）' if hidden else ''))
                return numeric(value)
            try:
                nominal,actual,base,result = calculate(f,get,trace)
                stored = numeric(v)
            except (KeyError,ValueError,DecimalException):
                skipped.append(col+rn)
                continue
            # Do not treat a tax-on-fee column calculated on the same row as the fee.
            if any(re.fullmatch(r'[A-Za-z]{1,3}'+rn+r'(?:（隐藏）)?',a) for a in refs) and len(r['cells'])>4 and len(refs)==1 and caption not in (nominal,actual):
                skipped.append(col+rn)
                continue
            formulas.append((col,f,refs,nominal,actual,base,result,stored,trace))
        if short and (len(formulas)!=1 or skipped or formulas[0][5]<=0):
            note(r['file'],short+'未找到唯一可复算的正基数公式。请检查空缓存、计息口径和多列费用。',r['loc'])
            continue
        if len(formulas)!=1:
            if skipped or formulas:
                note(r['file'],key+'未能唯一定位受支持的主计费公式，跳过算术复算。请人工核验引用、税额和计费区间。',r['loc'])
            if key=='安全生产费' and included and (skipped or formulas):
                note(r['file'],'说明称安全生产费已含，主公式未能定位。人工核实是否另列正额及其汇总去向。',r['loc'])
            if caption is not None:
                put(r,key+'标注费率',fmt(caption)+'%',fmt(caption),'预算标注')
                if len({v for v,_ in docs[key]})==1 and docs[key][0][0]!=caption:
                    warn('计费表达式',key+'说明与标注费率不同，主公式未核实',docs[key][0][1],r,'核对标注、分档依据与实际计费公式。')
            continue
        col,f,refs,nominal,actual,base,result,stored,trace = formulas[0]
        addr = col+rn
        detail = f'{key} {addr}={f}。基数 {fmt(base)}，折算 {fmt(actual)}%，复算 {fmt(result)}，缓存 {fmt(stored)}'
        if short:
            detail=detail.replace(key,short+'（按建设期利息核对）',1)
        if any('（隐藏）' in a for a in refs):
            detail += '。部分基数或分档引用来自隐藏单元格'
        if caption is not None:
            detail += '。行内标注 '+fmt(caption)+'%'
        # Trace one downstream addition, without claiming the amount reaches the grand total.
        for tr,tot in totals[r['file'],r['section']][:50]:
            if int(tr) <= int(rn):
                continue
            expr = (tot.get('raw',{}).get(col,('',None))[1] or '').replace('$','').upper()
            parts = re.fullmatch(r'(?:(?:ROUND(?:UP)?|SUM)\()?([A-Z0-9+]+)(?:,\d)?\)?',expr)
            if parts and addr in parts[1].split('+'):
                detail += f'。{col}{tr} 合计直接引用 {addr}'
                break
        if trace:detail+='。'+'。'.join(trace)
        ev = dict(r,loc=r['section']+'!'+addr,text=detail)
        put(ev,key+'实际费率',fmt(actual)+'%',fmt(actual),'引用缓存复算')
        put(ev,key+'金额复算',fmt(result),fmt(result),'原表单位')
        # Allow the final digit noise of binary double caches, not a fixed currency rounding.
        if abs(stored-result)>max(D('1e-12'),abs(stored)*D('1e-14')):
            warn('计费复算',key+'复算与公式缓存有差异',ev,r,'核对源表有效精度及缓存更新时间，在原软件副本中重算，勿直接改值。')
        rates = {v for v,_ in docs[key]}
        action = '核对计费范围、取费档次、含税口径与引用基数。仅按表内前置缓存复算，不代表适用费率已确认。'
        if short:
            action='先确认“'+short+'”与说明指同一期间和贷款范围。'+action
        if any(t.startswith('费率后除数') for t in trace):
            action='核对分母对应的计息期限、分摊或换算依据，不据此直接改价。'+action
        tiers=grids[key]
        if tiers:
            units=amounts[r['file'],r['section']]
            choices=[]
            unit=next(iter(units)) if len(units)==1 else None
            if unit is not None:
                amount=base*MUL[unit]
                for (lo,hi,val,raw),(at,progressive) in tiers.items():
                    if lo<amount<hi and not (lo and progressive):
                        choices.append((val,raw,at))
            if len({v for v,_,_ in choices})==1 and not any(amount in (lo,hi) for lo,hi,_,_ in tiers):
                val,raw,at=choices[0]
                put(ev,key+'说明档次试配',raw,fmt(val)+'%','按公式基数 '+fmt(base)+unit+' 试配，需核实口径')
                if abs(val-actual)>D('1e-12') and val not in rates:
                    warn('分档费率', key+'按公式基数试配说明档 '+raw+'（折算 '+fmt(val)+'%），公式 '+fmt(actual)+'%',at,ev,
                         '按表中金额单位和公式基数试配。确认分档年度、基数、全额或差额累进，再判断是否需调整。')
            else:
                note(r['file'],key+'说明有档次。金额单位不唯一、基数处于边界或区间不明、累进分段等情况不自动套档。',ev['loc'])
        changes=[v for v in trace if v.startswith('基数')]
        if changes:
            put(ev,key+'基数调整','；'.join(changes),fmt(base),'原表单位，需核调整依据')
            if not (key=='安全生产费' and included and result>0 and stored>0):
                warn('计费基数',key+'公式存在基数调整，核查扣减及追加明细',ev,None,action)
        if len(rates)==1 and abs(docs[key][0][0]-actual)>D('1e-12'):
            x,source = docs[key][0]
            message=key+'说明折算 '+fmt(x)+'%，公式 '+fmt(actual)+'%，相差 '+fmt(abs(x-actual))+' 个百分点'
            if (key==INTEREST or any(t.startswith('费率后除数') for t in trace)) and max(abs(base),abs(stored),abs(x))<D('1e12'):
                alt=base*x/D(100)
                proof='同基数按说明费率试算 '+fmt(alt.quantize(D('0.01'),rounding=ROUND_HALF_UP))+'，与缓存相差约 '+fmt(abs(alt-stored).quantize(D('0.01'),rounding=ROUND_HALF_UP))+'（原表单位）'
                ev=dict(ev,text=ev['text']+'。'+proof)
                put(ev,key+'同基数试算',proof,fmt(alt),'保持基数不变，仅供复核')
            warn('计费表达式',message,source,ev,action)
        elif len(rates)>1:
            note(r['file'],key+'说明中有多种费率，未自动选定适用档次。',r['loc'])
        multi=any(t.startswith('费率后除数') and ' × ' in t for t in trace)
        disagrees=len(rates)==1 and abs(docs[key][0][0]-actual)>D('1e-12')
        if caption is not None and abs(caption-actual)>D('1e-12') and not disagrees and (multi or caption!=nominal):
            warn('计费表达式',key+'行内标注 '+fmt(caption)+'%，公式折算 '+fmt(actual)+'%',r,ev,action)
        if key=='安全生产费' and included and result>0 and stored>0:
            caption='说明称安全生产费已含或不另计，预算仍有独立正额'
            if changes:caption+='，'+ '、'.join(changes)[:75]
            warn('费用包含关系',caption,included[0],ev,
                 '核查包安装设备合同、单列费用的计费对象及汇总去向。不同施工范围可以单列，现有证据不能认定重复计费。')
