"""Title-block year checks. Ignore citations, prior revisions and undated drawing notes."""
from collections import defaultdict
from datetime import date
import re
import unicodedata

_Y=r'(?:19|20)\d\d'
_DATE=re.compile(r'('+_Y+r')(?:年(\d{1,2})月(?:(\d{1,2})[日号]?)?|[./-](\d{1,2})(?:[./-](\d{1,2}))?|(\d{2})(\d{2})?)')
_LABEL=re.compile(r'^(出图日期|出图时间|制图日期|绘图日期|设计日期|日期)[:|]?(.*)$')
_TITLE=re.compile(r'^(?:(?:工程|项目|建设项目|单项工程)名称[:|]?)?('+_Y+r')年(?:度)?[^，,。:;；《》|]{3,90}?(?:项目|工程|设计|建设|整治|改造|扩容|搬迁|新建)')
_IGNORE=re.compile('历史|既有|旧图|原图|竣工时间|原设计|原出图|改版记录|参考图|底图日期|规范|标准图|验收日期|投产')
_STAMP=re.compile('图号|出图日期|图名|设计阶段|工程名称|绘图|项目负责人|设计单位|校核|审核')
_CN=str.maketrans('〇○零一二三四五六七八九','000123456789')

def clean(t):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',t))

def month_of(t):
    s=clean(t).translate(_CN)
    s=re.sub(r'(?<=[年月])([1-3]?)十([1-9]?)(?=[月日号]|$)',lambda m:(m[1] or '1')+(m[2] or '0'),s)
    m=_DATE.fullmatch(s)
    if not m:return
    y,a,b,c,d,e,f=m.groups()
    try:v=date(int(y),int(a or c or e),int(b or d or f or 1))
    except ValueError:return
    return v.year,v.month

def stamp(t):
    m=month_of(t)
    return m[0] if m else None

def point(r):
    if 'center' not in r:return None
    x,y=r['center']
    return {0:(x,y),90:(1-y,x),180:(1-x,1-y),270:(y,1-x)}[int(r.get('turn',0))%360]

def near(label,value):
    a,b=point(label),point(value)
    if a is None or b is None:return False
    dx,dy=b[0]-a[0],abs(b[1]-a[1])
    return .003<dx<.145 and dy<=.019

def title(t):
    if len(t)>155 or _IGNORE.search(t):return
    m=_TITLE.match(t)
    if m and not re.search(_Y+r'年',t[m.end(1):]):return int(m[1])

def _dates(lines,stamp_count):
    for i,(r,t) in enumerate(lines):
        m=_LABEL.fullmatch(t)
        if not m or (m[1]=='日期' and stamp_count<3):continue
        if m[2]:
            y=stamp(m[2])
            if y:yield r,y,m[2]
            continue
        if point(r):
            choices=[(b,s) for b,s in lines if point(b) and near(r,b) and stamp(s)]
        else:
            if not stamp_count>=2:continue
            choices=[(b,s) for b,s in lines[i+1:i+2] if stamp(s) and not b.get('drawing_ocr')]
        if len(choices)!=1:continue
        b,s=choices[0]
        yield dict(b,text=t+' '+s+'（标签见 '+r['loc']+'）'),stamp(s),s

def review_dates(rows,put,warn,note):
    """Match explicit issue dates to project years without taking dates in body text as anchors."""
    drawings=defaultdict(list)
    front=defaultdict(list)
    headers={}
    for r in rows:
        if r['hidden'] or r['role'] not in ('图纸','说明','其他','封面'):continue
        if r.get('drawing_ocr') and r.get('score',1)<.85:continue
        t=clean(r['text'])
        if not t or len(t)>220:continue
        key=r['file'],r.get('section','')
        if r['role']=='图纸':
            drawings[key].append((r,t))
            continue
        if re.fullmatch(r'物理页[12]|封面|正文|页眉\d*',key[1]) or r['role']=='封面':
            if len(front[key])<70:front[key].append((r,t))
    covers={};months=defaultdict(dict);cover_files=set()
    for key,lines in front.items():
        context=''.join(t for _,t in lines)
        is_cover='设计单位' in context and ('建设单位' in context or '设计编号' in context)
        if is_cover:cover_files.add(key[0])
        elif key[0] in cover_files and key[1]=='物理页2':
            is_cover=bool(re.search('一阶段设计|初步设计|施工图设计|设计负责人|设计单位',context) and '目录' not in context)
        for i,(r,t) in enumerate(lines):
            y=title(t)
            if y and (i<8 or is_cover):headers.setdefault(y,r)
            if not is_cover:continue
            value=re.sub('^(?:设计日期|出图日期|编制日期|出版日期)[:|]?','',t)
            yr=stamp(value)
            if not yr:continue
            put(r,'封面年月',value,yr,'封面候选')
            covers.setdefault(yr,r)
            months[r['file']].setdefault(month_of(value),(r,value))
    for file,entries in months.items():
        if len(entries)<2:continue
        pages={r['section'] for r,v in entries.values()}
        if len(pages)<2:continue
        links='；'.join(r['loc']+' '+v for r,v in list(entries.values())[:6])
        note(file,'同一文件的封面及签署页出现不同年月（'+links+'）。请区分设计、签署和印发时间，按定稿版核实。','封面年月')
    for (file,section),lines in drawings.items():
        # Do not match unrelated CAD layouts or adjacent PDF pages by sequence.
        count=len(set(_STAMP.findall(' '.join(t for _,t in lines))))
        names={}
        for r,t in lines:
            yr=title(t)
            if yr and (count>=2 or r.get('ocr')=='工程名称' or t.startswith(('工程名称','项目名称'))):
                names.setdefault(yr,r)
        dates={}
        for r,yr,value in _dates(lines,count):
            if not re.fullmatch(r'物理页\d+',section) and not _LABEL.match(clean(r['text'])):continue
            dates.setdefault(yr,(r,value))
        if not dates:continue
        for yr,(r,v) in dates.items():put(r,'图签出图日期',v,yr,'图签日期候选，回看原图')
        if len(dates)>1 or len(names)>1:
            note(file,'同页图签或工程年份不唯一，请按每个图框分别核实，未自动跨框比较。',section)
            continue
        yr,(r,v)=next(iter(dates.items()))
        # Require a local title or mutually consistent front-matter anchors.
        if len(names)==1:
            ref,source=next(iter(names.items()))
            basis='本页工程名'
        elif count>=2 and len(set(headers)|set(covers))==1:
            ref,source=next(iter((covers or headers).items()))
            basis='封面或标题'
        else:
            note(file,'图签已读日期，但无法确定唯一的工程年份，请核对签发版。',r['loc'])
            continue
        if len(covers)==1 and ref in covers:
            cover=covers[ref]
            source=dict(source,text=source['text']+'；封面 '+cover['file']+' '+cover['loc']+' '+cover['text'])
            basis='工程名及封面' if names else '封面'
        if abs(ref-yr)<2:continue
        if any(abs(c-yr)<2 for c in covers):
            note(file,'出图日期接近封面，但与项目名年份相差较大。先核项目期次和实际签发时间。',r['loc'])
            continue
        warn('图签年代',f'图签出图日期 {v} 与{basis} {ref} 年相差 {abs(ref-yr)} 年',r,source,
             '回看日期原字及同页图框，核对立项年度、修订批次、历史底图和签发日期，避免把旧图引用或跨年度实施判为错签。',
             group=('图签年代',file,yr,ref))
