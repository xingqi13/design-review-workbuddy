"""Trace printed table identifiers through unambiguous direct formula links."""
import re
from collections import defaultdict
from unicodedata import normalize

CODE = re.compile(r'[A-Z0-9]{1,18}(?:[-./_][A-Z0-9]{1,14}){1,5}')
CROSS = re.compile(r"(?:'((?:[^']|'')+)'|([\w\u4e00-\u9fff（）()·]+))!\$?[A-Z]{1,3}\$?[1-9]\d*",re.I)

def tidy(s):
    return re.sub(r'\s+','',normalize('NFKC',s)).upper().replace('—','-').replace('－','-')

def review_indexes(rows,put,warn,note):
    headers=defaultdict(dict)
    indexes=defaultdict(set)
    visible=[]
    grouped=defaultdict(list)
    for r in rows:
        if r['hidden'] or r['role'] not in ('预算','估算','清单') or not r.get('cells'):continue
        n=re.search(r'![A-Z]+([0-9]+)',r['loc'])
        if not n:continue
        num=int(n[1])
        key=(r['file'],r['section'])
        if num<=16:
            for col,txt in r['cells']:
                t=tidy(txt)
                if re.fullmatch('(?:引用)?表(?:格)?编号[:：]?',t):
                    indexes[key].add(col)
                    continue
                m=re.search(r'(?:表格编号|分表编号|表编号)[:：]('+CODE.pattern+r')',t)
                if m:
                    headers[key][m[1]]=dict(r,loc=f"{r['section']}!{col}{num}",text=txt)
        visible.append((r,num,key))
    for r,n,key in visible:
        if len(indexes.get(key,()))!=1:continue
        col=next(iter(indexes[key]))
        printed=tidy(dict(r['cells']).get(col,''))
        if not CODE.fullmatch(printed) or not re.search(r'\d',printed):continue
        links=set()
        for letter,(_,formula) in r.get('raw',{}).items():
            if letter==col or not formula or len(formula)>1200 or '[' in formula:continue
            expr=re.sub(r'"(?:[^"]|"")*"','',formula)
            for match in CROSS.finditer(expr):
                name=(match[1] or match[2]).replace("''","'")
                target=(key[0],name)
                if target!=key and len(headers.get(target,()))==1:links.add(target)
        if len(links)!=1:continue
        target=next(iter(links))
        actual,ref=next(iter(headers[target].items()))
        a=dict(r,loc=f"{key[1]}!{col}{n}",text=printed+'，同行公式引用 '+target[1])
        b=dict(ref,text=actual+'，取自该表表头')
        put(a,'索引表号',printed,printed,'引用 '+target[1])
        put(b,'分表表号',actual,actual,'分表标题栏')
        if printed==actual:continue
        # A section-level ID followed by one or two subtable digits can be intentional.
        if actual.startswith(printed) and re.fullmatch(r'[-.]?\d{1,2}',actual[len(printed):]):
            note(key[0],f'索引 {printed} 与 {target[1]} 表头 {actual} 可能为总分表关系，请核对编号层级。',a['loc'])
            continue
        grouped[key].append((a,b,printed,actual))
    for key,pairs in grouped.items():
        a,b,*_=pairs[0]
        left='；'.join(f"{x['loc']} {u}" for x,_,u,v in pairs[:8])
        right='；'.join(f"{y['loc']} {v}" for _,y,u,v in pairs[:8])
        warn('分表索引',f'{key[1]}所列编号与其公式引用的分表表头不一致（{len(pairs)} 处）',
             dict(a,text=left),dict(b,text=right),
             '按原表公式逐项回看，区分专业编号、分册层级与套用旧模板。全部位置见提取底稿。')
