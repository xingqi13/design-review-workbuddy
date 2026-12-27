"""Group evidence by definition before comparing. Quantities are review candidates."""
import re
from pathlib import Path
from collections import Counter,defaultdict
from decimal import Decimal,ROUND_HALF_UP,localcontext
from metrics import clean,values,number,pretty,label

PROJECT='项目名称'
def project(txt):
    t=clean(txt)
    t=re.sub(r'^(?:建设项目名称|工程项目名称及编号|工程项目名称|单项工程名称|工程名称|项目名称|项目全称|设计项目名称|建设项目|项目名|工程名)[:|]+','',t)
    t=re.split(r'(?:建设单位|编制单位|设计单位|工程编号|图号|设计编号|表格编号|第\d+页|[|;；，。,])',t)[0]
    t=re.sub(r'(?:一阶段设计(?:文件)?|初步设计|施工图设计|设计说明(?:书)?|项目建议书|设计文件|总说明|设计图纸|工程预算书|施工图|概预算书|概算书|预算书)$','',t)
    return t.strip('-_：:。 ')

def rounded_total(a,b,va,vb):
    """Only explicitly approximate totals can be rounded to their stated display precision."""
    if a['scope']=='正文约数':approx,other,exact=a,b,vb
    elif b['scope']=='正文约数':approx,other,exact=b,a,va
    else:return False
    if other['scope'] not in ('正文','总表'):return False
    m=re.fullmatch(r'(\d+)(?:\.(\d+))?(万元|元)',approx['value'])
    if not m:return False
    decimals=len(m[2] or '')
    if decimals>8:return False
    with localcontext() as ctx:
        ctx.prec=64
        converted=exact/(10000 if m[3]=='万元' else 1)
        target=Decimal(approx['value'][:-len(m[3])])
        return converted.quantize(Decimal(1).scaleb(-decimals),rounding=ROUND_HALF_UP)==target

def compare(files,rows,notices,cfg):
    aliases={clean(k):clean(v) for k,v in cfg.get('aliases',{}).items()}
    heads=defaultdict(dict);facts=[];notes=[];issues=[];groups={};recorded=set()
    roles={m['id']:m['role'] for m in files}
    # Pixel inspections are evidence for field presence only, never a second
    # set of drawing labels, dates, project names or equipment quantities.
    original_rows=rows
    all_rows=[r for r in rows if not r.get('title_check')]
    rows=[r for r in all_rows if not r.get('drawing_ocr')]
    def put(r,field,val,norm,scope):
        key=(field,norm,r['file'],r['loc'],scope,r['hidden'])
        if key in recorded:return
        recorded.add(key)
        facts.append(dict(file=r['file'],loc=r['loc'],text=r['text'],hidden=bool(r['hidden']),
                         field=field,value=str(val),norm=str(norm),scope=scope))
    def warn(kind,title,a,b,action,level='一般核对',group=None):
        if a['hidden'] or (b and b['hidden']):level='底稿核对'
        if group is not None:
            if group in groups:
                groups[group]['n']+=1
                return
        item=dict(level=level,kind=kind,title=title,a=a,b=b,action=action)
        if group is not None:groups[group]=dict(item=item,n=1)
        issues.append(item)
    def note(file,text,loc='范围',hidden=False):
        notes.append(dict(file=file,loc=loc,text=text,hidden=hidden,kind='覆盖'))
    broken={(n['file'],n['loc'],n['hidden']) for n in notices if '公式含断引用' in n['text'] and '共 1 处' in n['text']}
    for n in notices:
        if (n['file'],n['loc'],n['hidden']) in broken and '公式缓存错误 #REF!' in n['text'] and '共 1 处' in n['text']:
            note(n['file'],'相同位置的缓存 #REF! 与断引用合并核查，不重复计数。',n['loc'],n['hidden'])
            continue
        if n['kind']!='风险':notes.append(n);continue
        iscad=roles[n['file']]=='图纸' and '图号' in n['text']
        warn('图号复用' if iscad else '工作簿检查',n['text'],n,None,
             '对照图纸目录、分册和站点核对图号。' if iscad else '核对源单元格、公式引用、打印范围及下游汇总。保存的错误值可能来自旧缓存。')
    if cfg.get('project'):
        put(dict(file='指定',loc='项目基准',text=cfg['project'],hidden=False),PROJECT,cfg['project'],project(cfg['project']),'用户指定')
    for m in files:
        if not m['count']:continue
        nm=clean(Path(m['name']).stem)
        nm=re.sub(r'^\d{1,2}[-._]?', '',nm) if not re.match(r'20\d\d年',nm) else nm
        nm=re.sub(r'^(?:(?:设计)?(?:文本|说明|图纸|概算|清单|预算|附表|设计说明|预算书)[-._]*)','',nm)
        nm=re.split(r'工程(?:[-_—]?(?:设计费测算表|设计费结算表|估算表|方案表|建议书|项目建议书|预算书|设计说明|图纸|工程量清单|设计文件|电缆布线表|一阶段设计|Model|V[0-9])|[-_—]|$)',nm,flags=re.I)
        if len(nm)>1 and 6<=len(nm[0])<=85 and re.match(r'(?:20\d{2}年|[\u4e00-\u9fff])',nm[0]):
            title=nm[0]+'工程'
            put(dict(file=m['id'],loc='文件名',text=m['name'],hidden=False),PROJECT,title,title,'文件名')
    # A split label in a text PDF can point to the next line on the same physical page.
    prev=None
    for row_index,r in enumerate(rows):
        if r.get('ocr'):
            if r['ocr']=='工程名称':
                put(r,'图签工程名称',r['reading'],project(r['reading']),'OCR 候选，待核原图')
            prev=None
            continue
        t=clean(r['text'])
        if not t:continue
        hidden=r['hidden']
        if len(t)>3500:
            note(r['file'],'本行过长，仅核对前 3500 个字符。',r['loc'],hidden);t=t[:3500]
            r=dict(r,text=t)
        def at(match):
            if len(t)<230:return r
            i=match.start()
            return dict(r,text='…'+t[max(0,i-42):match.end()+75]+'…')
        for phrase in cfg.get('watch',[]):
            if clean(phrase) in t:
                warn('指定旧词','检出指定字符串 “'+phrase+'”',r,None,'核对是否属于历史引用、引用图纸或模板残留。',group=(r['file'],phrase,hidden))
        placeholder=re.search(r'(?<![A-Za-z0-9])(?:[Xx×]{2,}(?:[年号月日市区县站路册页]|[kK]?[Ww]|[kK]?[Vv]|[Mm]{1,2})?|某某(?:市|区|县|公司)|待(?:填写|补充|确定|完善|补录)|此处填写|请填写(?:项目|内容|工程)|\{\{[^{}]{1,35}\}\})(?![a-zA-Z0-9])',t)
        if placeholder:
            warn('占位符','疑似未替换 “'+placeholder[0]+'”',at(placeholder),None,'核查是否为预留参数、正式代号或举例。',group=(r['file'],placeholder[0],hidden))
        explicit=re.match(r'^(?:建设项目名称|工程项目名称及编号|工程项目名称|单项工程名称|工程名称|项目名称|项目全称|设计项目名称|图签工程名称)(?:[:|]+)([^|]+)',t)
        if not explicit:
            explicit=re.search(r'(?:^|\|)(?:工程项目名称及编号|工程名称|建设项目名称|项目全称)(?:[:|]+)([^|]+)',t)
        if explicit and not re.search('^序号|^编号[|]|工程量|单位\\||数量\\||\\|单价',t):
            name=project(explicit[1])
            if 4<=len(name)<=100 and not re.search('^名称|^(?:[0-9]+|项目编号|工程编号|规格型号|主要内容|工作内容|建设单位|项目编码)$',name):
                put(r,PROJECT,name,name,'标题栏')
        elif re.fullmatch(r'20\d{2}年[^。|:；《》、,]{6,83}(?:工程|项目)(?:一阶段设计|项目建议书|施工图设计|初步设计)?',t):
            title_line=t
            # A wrapped sentence can read “...工程一阶段设计项目 / 投资预算总金额…”.
            # Only consume the connective if the very next line is in the same source section.
            if r['role']=='说明' and not r['cells'] and row_index+1<len(rows) and re.search(r'(?:工程|项目)(?:一阶段设计|初步设计|施工图设计)项目$',t):
                nxt=rows[row_index+1]
                if (not nxt['cells'] and all(r[k]==nxt[k] for k in ('file','section','hidden'))
                        and re.match(r'^(?:总投资|投资预算总金额|投资总额|总预算|预算总金额|投资合计)',clean(nxt['text']))):
                    title_line=t[:-2]
                    note(r['file'],f"与 {nxt['loc']} 连读为“项目投资”等表述，按设计阶段前的工程全称核对。原文保留在底稿。",r['loc'],hidden)
            name=project(title_line)
            put(r,PROJECT,name,name,'封面或页眉')
        if re.search('批复|项目批|批文|立项批',t):
            for m in re.finditer(r'([\u4e00-\u9fff]{2,18}(?:批|发|字|建|函))[\[〔(【](20\d\d)[\]〕)】](\d{1,8})号',t):
                subject=re.search(r'《(?:关于)?([^》]+)》',t)
                if subject:put(at(m),'批复文号',m[0],m[1]+'['+m[2]+']'+m[3]+'号',subject[1][:100])
        tagged=r
        if prev and prev['file']==r['file'] and prev['section']==r['section'] and prev['hidden']==hidden and re.fullmatch(r'(?:设计编号|工程编号|项目编码|项目编号|设计文件编号):?',clean(prev['text'])):
            t=clean(prev['text'])+'|'+t
            tagged=dict(r,loc=prev['loc']+' 至 '+r['loc'],text=prev['text']+' | '+r['text'])
        for m in re.finditer(r'(设计文件编号|设计编号|项目编码|工程编号|项目编号)(?:[:|为是]*)([A-Za-z0-9][A-Za-z0-9_./\-]{2,50})',t):
            code=m[2].strip('.-_')
            if len(code)>=3 and any(x.isdigit() for x in code):
                put(tagged,m[1].replace('设计文件编号','设计编号'),code,code.upper(),'标注')
        if '坐标' in t and (co:=re.search(r'(?:经纬度|坐标)[为:]?(?:东经)?(\d{2,3}\.\d{4,})(?:°?北纬|[,、/])(\d{1,3}\.\d{4,})',t)):
            addr=re.search(r'(?:站地址|站址|站点名称)[为:]([^。;；|]+)',t)
            if addr:
                frame=r['section'] if r['role']=='图纸' and '图框' in r['section'] else ''
                put(at(co),'经纬度',co[0],co[1]+','+co[2],frame+' '+addr[1])
        if not hidden:values(r,heads,aliases,put,warn)
        prev=r
    by=defaultdict(list)
    for x in facts:by[x['field']].append(x)
    def unique(li):
        seen=set()
        for x in li:
            if x['norm'] not in seen:
                seen.add(x['norm']);yield x
    def contrast(li,kind,field,action,priority=False):
        vs=list(unique(sorted(li,key=lambda x:(x['hidden'],x['scope']=='文件名'))))
        if len(vs)<2:return
        a=vs[0]
        for b in vs[1:9]:
            title=field+'出现不同写法' if field==PROJECT else f"{field}　{a['value']} 与 {b['value']}"
            warn(kind,title,a,b,action,'优先核对' if priority else '一般核对')
        if len(vs)>9:note('全套',field+' 候选较多，清单只列前八组差异，余项见提取底稿。')
    known=[x for x in by.get(PROJECT,[]) if not x['hidden']]
    if known:
        from difflib import SequenceMatcher
        for o in by.get('图签工程名称',[]):
            if any(o['norm']==x['norm'] for x in known):continue
            score,ref=max(((SequenceMatcher(None,o['norm'],x['norm'],autojunk=False).ratio(),x) for x in known),key=lambda z:z[0])
            if score>=.88:
                note(o['file'],'图签识别接近但未完全匹配（'+o['norm']+' / '+ref['norm']+'）。可能是漏识或地名一字之差，须回看原图。',o['loc'])
            else:
                warn('图签工程名','图签 OCR 候选与工程名不同',ref,o,'核对原图、图册分工和 OCR 识别，不据此直接判错。',group=('ocr-name',o['file'],o['norm']))
    ids={PROJECT,'设计编号','项目编码','项目编号','工程编号','批复文号','经纬度'}
    for k in sorted(ids):
        li=by.get(k,[])
        if k=='经纬度':
            seen={}
            for x in li:
                if x['hidden']:continue
                a=seen.setdefault(x['norm'],x)
                if x['scope']!=a['scope']:
                    warn('坐标复用','不同图框或站址出现相同坐标',a,x,'回查图签是否同站不同图。若站名不同，核对是否共址或沿用了原图地址。',group=('coord',x['norm']))
        elif k=='批复文号':
            for subject in sorted({x['scope'] for x in li}):
                contrast([x for x in li if x['scope']==subject],'依据核对',k,'同一引用题名下文号不同，请回查批复原件。',True)
        else:
            contrast(li,'项目身份',k,'逐项对照批复、委托书、封面及图签。分册、单项工程、旧底稿和文件简称需分开核实。',k!=PROJECT)
    # Match variant names embedded in the wording of the same design, excluding references.
    anchors=[x for x in by.get(PROJECT,[]) if not x['hidden'] and x['scope']!='文件名']
    if anchors:
        import difflib
        anchor=anchors[0]
        known={x['norm'] for x in by[PROJECT]}
        variants=set()
        for r in rows:
            if r['hidden'] or r['role']!='说明' or len(r['text'])>600:continue
            txt=clean(r['text'])
            if '《' in txt or '依据' in txt or '批复' in txt:continue
            for m in re.finditer(r'20\d\d年[一-龥a-zA-Z0-9/()\-]{6,74}?工程(?=一阶段|施工图|初步设计|项目投资|[。;|]|$)',txt):
                if m[0] in known or m[0] in variants:continue
                if len(variants)<5 and difflib.SequenceMatcher(None,m[0],anchor['norm']).ratio()>=.65:
                    variants.add(m[0])
                    put(r,PROJECT,m[0],m[0],'正文相似名称')
                    warn('模板残留','正文工程全称与基准写法不同',anchor,r,'比对区域、建设性质与批次，区分引用项目和模板沿用。')
    if not by.get(PROJECT):note('全套','未提取到完整的项目名称，请复核封面、图签及分行标题。')
    if not any(by.get(k) for k in ['设计编号','项目编码','项目编号','工程编号']):
        note('全套','未提取到带明确标签的设计或项目编号，请复查图签。')
    for field,li in list(by.items()):
        if field in ids:continue
        # A single drawing can contain many station tables. Preserve local values and compare only explicit sums.
        pieces=defaultdict(list);candidates=[]
        for x in li:
            if x['hidden']:continue
            if x['scope']=='正文' and re.search('本站|本站点|本基站|本机房|机房直流|机房原有|[各每]站|[各每]处|负荷为|蓄电池续航|[一-龥]{2,}机房新增',x['text']):
                x['scope']='分项描述，未比总量'
                continue
            if x['scope']=='合计缺单位' and any(y['norm']==x['norm'].removesuffix('未标单位')+re.sub(r'^[0-9.]+','',y['norm']) for y in li if y['scope']!='合计缺单位'):
                continue
            if roles[x['file']]=='图纸' and x['scope'] not in ('正文','正文约数'):
                pieces[x['file'],x['scope'],re.sub(r'^[0-9.]+','',x['norm'])].append(x)
            else:candidates.append(x)
        for (f,scope,dim),part in pieces.items():
            if len(part)<2:candidates.extend(part);continue
            if dim=='未标单位' or not dim:continue
            if len({x['loc'].split(' X=')[0] for x in part})!=len(part):continue
            vs=[number(x['norm'][:-len(dim)]) for x in part]
            if None in vs:continue
            val=pretty(sum(vs))+dim
            agg=dict(part[0],loc='、'.join(x['loc'].split(' X=')[0] for x in part[:6])+('等' if len(part)>6 else ''),
                     value=val,norm=val,scope='图表分项加总',text=f"图表提取 {len(part)} 行，"+' + '.join(x['value'] for x in part[:8])+(' …' if len(part)>8 else '')+' = '+val+'，逐条见底稿。')
            facts.append(agg);candidates.append(agg)
        # Multiple different rows under one name often denote separate models or stations.
        single=[];multi=defaultdict(set)
        for x in candidates:multi[x['file'],x['scope']].add(x['norm'])
        for x in candidates:
            if len(multi[x['file'],x['scope']])==1:single.append(x)
        if not single:continue
        chosen=[]
        for f in sorted(set(x['file'] for x in single)):
            xs=[x for x in single if x['file']==f]
            if len({x['scope'] for x in xs if x['scope'].startswith('规格 ')})>1:
                xs=[x for x in xs if not x['scope'].startswith('规格 ')]
            chosen.extend(xs)
        # Keep precise totals as anchors so two inconsistent precise amounts cannot be masked by a coarse estimate.
        distinct=list(unique(sorted(chosen,key=lambda x:(x['scope']=='正文约数',x['scope']=='合计缺单位',x['scope']=='列位待核',roles[x['file']]=='估算',x['scope'].startswith('规格 ')))))
        if len(distinct)<2:continue
        if len(distinct)>6:
            note('全套',field+' 明细有多种取值，未直接跨站比较，详见底稿。');continue
        a=distinct[0]
        for b in distinct[1:]:
            if a['file']==b['file'] and a['scope']==b['scope']:continue
            if a['scope'].startswith('规格 ') and b['scope'].startswith('规格 ') and a['scope']!=b['scope']:continue
            da,db=[re.sub(r'^[\d.]+','',e['norm']) for e in (a,b)]
            va,vb=[number(e['norm'][:-len(dim)]) for e,dim in [(a,da),(b,db)]]
            if None in (va,vb):continue
            if '未标单位' in (da,db) and va==vb:continue
            if da==db=='元' and field.startswith('投资总额·') and {a['scope'],b['scope']}=={'正文','总表'}:
                body,table,total=(a,b,vb) if a['scope']=='正文' else (b,a,va)
                # Require an explicit matching estimate from the same file and tax basis.
                corroborated=next((x for x in chosen if x['scope']=='正文约数' and x['file']==body['file']
                                  and x['value']==body['value'] and x['norm']==body['norm'] and not x['hidden']),None)
                if corroborated and rounded_total(corroborated,table,number(body['norm'][:-1]),total):
                    note(body['file'],f"{field}：正文另见 {corroborated['loc']} 同值约数 {body['value']}。{table['file']} {table['loc']} {table['value']} 按相同精度四舍五入一致，需精确到分时请另核。",body['loc'])
                    continue
            if da==db=='元' and field.startswith('投资总额·') and '正文约数' in (a['scope'],b['scope']):
                if rounded_total(a,b,va,vb):
                    note(b['file'],f"{field}：{a['file']} {a['loc']} {a['value']} 与 {b['value']} 按约数原单位及小数位四舍五入一致，未列为差异。",b['loc'])
                    continue
            elif da==db and abs(va-vb)<(Decimal('.005') if da=='元' else Decimal('.00000001')):continue
            kind=('单位待核' if da!=db else ('投资核对' if da=='元' else '工程量核对'))
            labeltxt=f"{field}　{a['value']} 与 {b['value']}"
            if da!=db:labeltxt+='（单位需确认）'
            elif da=='元':labeltxt+='，相差 '+pretty(abs(va-vb))+' 元'
            action='查明是否同一范围、规格和阶段。分站量与总量、图示量与含损耗量应分别核对。'
            if kind=='投资核对':action='核对定稿时间、税口径、精度及汇总范围，不自动选定基准金额。'
            if '图表分项加总' in (a['scope'],b['scope']):action='已按图示行试加总。请逐图检查漏读、重复详图及设计余量，再与清单对照。'
            if '列位待核' in (a['scope'],b['scope']):action='其中一项按疑似反置的数量和单位读取，先核表头。'+action
            warn(kind,labeltxt,a,b,action)
    # Flag one-sided records as a tracing list, not as established missing work.
    source_roles={'说明','图纸','清单'}
    stated=[x for x in facts if not x['hidden'] and x['field'] not in ids and x['scope'] in ('表列','列位待核') and not re.match(r'^0[^0-9.]',x['norm']) and x['field'] not in ('技工工日','普工工日')]
    left={x['field']:x for x in stated if roles[x['file']] in source_roles}
    right={x['field']:x for x in stated if roles[x['file']]=='预算'}
    available=defaultdict(set)
    for x in facts:
        if x['file'] in roles and not x['hidden']:available[x['field']].add(roles[x['file']])
    if left and right:
        for view,other,target in [(left,{'预算'},'预算'),(right,source_roles,'说明、图纸或清单')]:
            missing=[x for k,x in view.items() if not available[k]&other]
            if missing:
                message='以下项目在已提取的'+target+'中没找到完全同名的对应项。请核查别名、分解计价、合并列项及未读图表，不直接判为漏项。'
                note('全套',message+'共 '+str(len(missing))+' 项，最多列 20 个位置。','单边记录')
                for x in missing[:20]:
                    note(x['file'],x['field']+' '+x['value']+'。请在'+target+'中查找对应项。',x['loc'])
    from specialties import extra
    extra(rows,by,put,warn,note)
    from fees import review_fees
    from signatures import compare_signatures
    review_fees(rows,put,warn,note)
    compare_signatures(rows,put,warn,note)
    from equipment import review_equipment
    from totals import review_totals
    review_equipment(all_rows,put,warn,note)
    review_totals(rows,put,warn,note)
    from scope import review_scope
    from dates import review_dates
    from index_checks import review_indexes
    review_scope(all_rows,put,warn,note)
    review_dates(all_rows,put,warn,note)
    review_indexes(rows,put,warn,note)
    from title_fields import review_title_fields
    from device_gaps import review_device_gaps
    review_title_fields(original_rows,put,warn,note)
    review_device_gaps(all_rows,put,warn,note,cfg.get('aliases',{}))
    covered={x['file'] for x in facts}
    for m in files:
        if m['count'] and m['id'] not in covered:note(m['id'],'已读内容但没有提取到可比字段。请手工比对原始表头、特殊格式或图形。')
    for group in groups.values():
        if group['n']>1:group['item']['title']+=f"（同类 {group['n']} 处，列首例）"
    issues.sort(key=lambda i:({'优先核对':0,'一般核对':1,'底稿核对':2}[i['level']],i['kind']=='工作簿检查'))
    note('全套','仅比对可定位的文字与表格。覆盖提示不计入疑点。工程量未按图形自动算量，未明示的单位、损耗、计价依据及版本关系均须人工确认。')
    return issues,facts,notes
