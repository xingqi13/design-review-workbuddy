"""Find scope statements that disagree with corroborated equipment records."""
from collections import defaultdict
import re
from unicodedata import normalize

FAMILIES = {
    '蓄电池': r'蓄电池|锂电池|电池组|铅酸电池|磷酸铁锂|锂离子电池',
    '开关电源': r'开关电源|整流模块|整流器|整流机架',
    '变压器': r'变压器|箱式变电站|箱变',
    'ATS': r'(?<![A-Z])ATS(?![A-Z])|自动转换开关|双电源切换|双电源自动转换',
    '空调': r'空调|制冷机组|冷水机组',
    'UPS': r'(?<![A-Z])UPS(?![A-Z])|不间断电源',
    '油机': r'柴油发电机|发电机组|油机',
    '配电': r'配电柜|配电箱|输出柜|输入柜|低压柜|高压柜|配电屏',
    '监控': r'动环监控|动力环境监控|监控系统',
    '机柜': r'服务器机柜|网络机柜|数据机柜|综合机柜',
    '铁塔': r'通信塔|铁塔|单管塔|角钢塔|景观塔',
    '交换机': r'交换机|交换设备',
    '传输': r'传输设备|OTN|波分设备',
    '直流电源': r'HVDC|高压直流电源',
}
FAMILIES = {k:re.compile(v) for k,v in FAMILIES.items()}
OMIT = re.compile('附录|示例|举例|规范|标准|依据|详参|按照|参照|招标|采购|预算|合同|定额|设计费|取费|'
                  '责任|施工安全|维护|管理办法|操作规程|不可|不得|无需|无须|取消|不再|不应|不含|未纳入|'
                  '未计|不涉及|不考虑|不新建|不安装|不更换|不改造|不增加|不新增|不列|不包括|非本|未新增|不在本|'
                  '预留|远期|规划|可选|暂不|前期|上期|原项目|原工程|原设计|事例|另册|另项|另行|'
                  '若|假设|建议|历史|现状|曾经|已完成|已建|已实施|利旧|委托书|批复|《|》|如需|可能|应当|要求|条件')
SCOPE = re.compile(r'^(?:(?:\(?[0-9一二三四五六七八九十]+[.、)])+)?'
                    r'(?:本(?:期|次)?(?:工程|设计|项目)|本期|本次|主要建设(?:的)?内容|建设内容|建设范围|建设方案|设计范围|方案概述)')
ACTION = re.compile('更新改造|改造|扩容|更换|替换|新建|新增|新装|增设|安装|扩建|建设|新配')
DIRECT = re.compile(r'^(?:[（(]?\d+[.、)]?)?(?:新增|新建|新装|更换|替换|增设|安装|新配)'
                    r'(?=.{0,24}[1-9一二三四五六七八九十][\d.]*[台套组只架面个座])')
MANY = re.compile(r'多个(?:机房|站点|局站)|(?:共|涉及|包含|覆盖|共计|本期)(?:[2-9]|[1-9]\d+|[两二三四五六七八九十百]+)个?(?:站点|机房|局站|局房)|'
                  r'分站实施|多站点|多局站|分标段|多个单项|各站点|各机房')
SITE = re.compile(r'([\u4e00-\u9fffA-Z0-9]{2,32})(?:机房|局房|基站|局站|数据中心)')

def compact(text):
    return re.sub(r'\s+', '',normalize('NFKC',text)).upper()

def devices(text):
    return {k for k,rx in FAMILIES.items() if rx.search(text)}

def site_of(t):
    candidates=SITE.findall(t)
    if len(candidates)!=1:return ''
    v=re.split(r'分公司|公司|主要建设(?:的)?内容为|工程为|项目为|本次|涉及|地点为|位于|本期|分别对|改造|替换|更换|新增|设计为|对|在|为|年',candidates[0])[-1]
    v=re.sub(r'(?:核心|汇聚|接入|中心|通信|动力|综合|设备|传输|电源|主)+$','',v)
    if len(v)<2 or len(v)>16 or devices(v) or re.search('提高|提升|确保|保障|满足|覆盖|用于|原有|老旧|现有|本工程|项目|工程|建设|部分|所有|上述|多个|各个|一层|二层|设施|以及|实施|站点|设备|该局',v):
        return ''
    return v

def inventory(rows):
    heads={}
    records=defaultdict(dict)
    for r in rows:
        if r.get('hidden') or r.get('role') not in ('预算','清单','估算') or not r.get('cells'):continue
        key=(r['file'],r['section'])
        cells={k:compact(v) for k,v in r['cells']}
        name=next((k for k,v in cells.items() if re.fullmatch('名称|设备|设备名称|材料名称|设备材料名称|设备或材料名称|项目名称|器材名称|设备名称及规格',v)),None)
        quantity=next((k for k,v in cells.items() if re.fullmatch('数量|工程量|本期数量|本期新增|新增数量|设计数量|设备数量',v)),None)
        if name and quantity:
            heads[key]=name,quantity
            continue
        if key not in heads:continue
        nc,qc=heads[key]
        value=cells.get(qc,'').replace(',','')
        if not re.fullmatch(r'\+?\d{1,12}(?:\.\d{1,12})?',value) or float(value)<=0:continue
        label=cells.get(nc,'')
        if re.search('其他费|检测费|设计费|监理费|运费|搬运|调试费|不计|不含',label):continue
        for kind in devices(label):
            if re.search('需安设备|设备清单',r['section']):
                records[r['file']][kind]=r
            else:records[r['file']].setdefault(kind,r)
    return records

def statements(rows):
    for i,r in enumerate(rows):
        if r.get('role')!='说明' or r.get('hidden') or r.get('cells'):continue
        t=compact(r['text'])
        # Join a PDF line ending mid-sentence, never across a page or into a heading.
        if i+1<len(rows) and re.fullmatch('物理页[0-9]+',r['section']) and len(t)>=14 and not re.search(r'[。;!?：:]$',t):
            nxt=rows[i+1]
            if not nxt.get('hidden') and not nxt.get('cells') and (nxt['file'],nxt['section'])==(r['file'],r['section']):
                more=compact(nxt['text']).split('。')[0]
                if more and len(more)<=95 and not re.match(r'[0-9]+[.)]|表\d|本[工程期项次]|新增|第.{1,5}章',more):
                    t+=more
                    r=dict(r,text=r['text']+nxt['text'].split('。')[0],loc=r['loc']+' 至 '+nxt['loc'])
        for sentence in re.split('[。;!?]',t[:800]):
            if 4<=len(sentence)<=220 and not OMIT.search(sentence) and ACTION.search(sentence) and (SCOPE.search(sentence) or DIRECT.search(sentence)):
                kinds=devices(sentence)
                if kinds:yield r,sentence,kinds,site_of(sentence)

def review_scope(rows,put,warn,note):
    books=inventory(rows)
    if not books:return
    active=set().union(*books.values())
    confirmed={k for k in active if sum(k in b for b in books.values())>=2}
    titles=set();several_sites=False
    for r in rows:
        if r.get('hidden') or r.get('drawing_ocr') or r.get('cells') and len(r['cells'])>3:continue
        text=compact(r['text'])
        if r.get('role')=='说明' and SCOPE.search(text) and MANY.search(text) and not OMIT.search(text):
            several_sites=True
        if len(text)<=165 and ('项目名称:' in text or '工程名称:' in text or
                               re.match(r'^(?:20\d\d年).{4,85}(?:工程|项目)(?:一阶段设计|初步设计|施工图设计|设计文件)?$',text)):
            titles.add(text.split('|')[0])
    title_kinds=set().union(*(devices(t) for t in titles))
    supported=confirmed|(active&title_kinds)
    if not supported:return
    claims=list(statements(rows))
    anchors=[(r,s,k,site) for r,s,k,site in claims if k&supported and not (k-active) and SCOPE.search(s)]
    if not anchors:return
    multi=several_sites or any(MANY.search(t) for t in titles) or any(MANY.search(s) or len(SITE.findall(s))>1 for _,s,_,_ in claims)
    locations={v for _,_,_,v in anchors if v}
    named={v for v in locations if any(v in title for title in titles)}
    if multi or len(locations)>2 or (len(locations)>1 and len(named)!=1):
        note('全套','本期存在多处站点或范围，未将各段施工对象直接视为旧模板。请分站核对。','建设范围')
        return
    anchor,_,common,place=max(anchors,key=lambda q:(bool(q[3]) and any(q[3] in t for t in titles),bool(q[3]),' 至 ' not in q[0]['loc'],'为' in q[1],len(q[2])))
    if not place and not title_kinds & common:return
    # Do not extrapolate from a partial inventory for larger multi-discipline projects.
    narrow=len(active)<=3 and len(supported)<=2 and len(books)>=2
    grouped=defaultdict(list)
    for r,s,k,site in claims:
        if r['file']!=anchor['file']:continue
        out=k-active-title_kinds
        different=place and site and place not in site and site not in place and any(place in t for t in titles) and not any(site in t for t in titles)
        if not out and not different:continue
        if DIRECT.search(s):different=False
        if different:
            if not out and not (narrow and SCOPE.search(s)):continue
            key='站点与对象',site
        else:
            if not narrow or not out or k&active:continue
            if not (DIRECT.search(s) or re.search('进行改造|新建|新增|更换|替换|更新改造|扩建|增设|新装|新配|扩容|实施改造',s)):continue
            if not re.fullmatch(r'物理页\d+',r['section']):
                key='建设对象',r['loc']
            else:key='建设对象',r['section']
        grouped[key].append((r,out))
    for (kind,token),items in grouped.items():
        categories='、'.join(sorted(set().union(*(k for _,k in items))))
        refs='；'.join(r['loc']+' '+r['text'][:105].rstrip('。;； ') for r,_ in items[:3])
        candidate=dict(items[0][0],text=refs)
        if kind=='站点与对象':
            title='方案站点“'+token+'”与本期“'+place+'”不同'+('，另述'+categories if categories else '')
        else:title='本期另述'+categories+'，在可见正数量清单中未找到同类项'
        references=[]
        for file,book in books.items():
            for k in sorted(common&book.keys()):
                references.append(file+' '+book[k]['loc']+' '+k)
        support=dict(anchor,text=anchor['text'][:150].rstrip('。;； ')+'。对应项见 '+'、'.join(references[:5]))
        put(anchor,'本期建设范围',anchor['text'][:150],anchor['text'][:150],'说明与设备清单相互印证')
        for r,ks in items:
            put(r,'范围待核',r['text'][:150],r['text'][:150],'复核站名与设备范围')
        warn('模板范围',title,candidate,support,'核查是否套用了其他站点或专业的方案。先确认分期、分册、另计、拆除或仅作配套的范围。未找到同类项不能直接判漏项。')
