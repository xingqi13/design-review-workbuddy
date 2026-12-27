"""Secondary review for title blocks, power equipment and cable routes."""
import re
from collections import defaultdict
from decimal import Decimal
from metrics import number,pretty,clean

def extra(rows,by,put,warn,note):
    prefixes=defaultdict(lambda:defaultdict(list))
    pdu=defaultdict(lambda:defaultdict(list))
    headers={}
    routes=defaultdict(list); incomplete=set()
    for r in rows:
        if r['hidden']: continue
        t=clean(r['text'])
        if r['role']=='图纸' and len(t)<=165:
            # Require the same operator and following text inside one drawing set.
            m=re.match(r'^(?:20\d\d年)?([\u4e00-\u9fff]{2,4}?)(联通|移动|电信|铁塔|广电)([\u4e00-\u9fff]{3,5})',t)
            if m and m[1] not in ('中国','中国联合','股份','有限公司'):
                prefixes[r['file'],m[2]+m[3][:3]][m[1]].append(r)
        if 'PDU' in t.upper():
            for segment in re.split('PDU',t.upper())[1:]:
                # Stop before output circuits or other equipment. Avoid catalogue branch/plug ratings.
                m=re.match(r'(?:插座|电源插座|电源分配单元|输入电流|输入|额定电流|额定|单元|配电单元|[0-9]+(?:条|个|只)|[|=:,，()、]){0,8}(\d{1,3}(?:\.\d+)?)A(?![A-Z0-9])',segment)
                if m:
                    amp=m[1]+'A'
                    put(r,'PDU标注电流',amp,amp,'核对输入与支路')
                    pdu[r['role']][amp].append(r)
        cells={k:clean(v) for k,v in r['cells']}
        if len(cells)<3 or r['role'] not in ('清单','方案','预算','其他'):continue
        key=r['file'],r['section']
        def column(pat):return next((k for k,v in cells.items() if re.fullmatch(pat,v)),None)
        cols=(column(r'(?:电缆规格|线缆规格|电缆型号|规格型号|规格)'),column(r'(?:路由长度|路由长|单根长度)(?:\(米\)|\(m\))?'),column('根数|条数|电缆根数'),column(r'(?:总计|总长|合计|总长度)(?:\(米\)|\(m\))?'))
        if all(cols):headers[key]=(cols,column('电缆需求|线缆需求|需求规格|设计规格'),r);continue
        if key in headers:
            cols,demand,head=headers[key]
            spec,l,n,z=(cells.get(k,'') for k in cols)
            spec=spec.upper().replace('×','*')
            if not re.fullmatch(r'[1-9]\d?\*[1-9]\d{0,3}(?:\.\d+)?',spec):continue
            a,b,c=number(l),number(n),number(z)
            req=cells.get(demand,'').upper().replace('×','*')
            conflict=bool(re.fullmatch(r'[1-9]\d?\*[1-9]\d{0,3}(?:\.\d+)?',req)) and req!=spec
            missing=c is not None and c>0 and (a is None or b is None or a<=0 or b<=0)
            if conflict or missing:
                msg=(f'线缆需求 {req} 与规格 {spec} 不同。' if conflict else '')+(f'行总计 {pretty(c)}，未见完整的长度和根数。' if missing else '')
                warn('路由行核对',msg,head,r,'核对规格替代依据、计量单位和行总计公式。缺少分解依据的规格不参与整组倍数判断。')
                incomplete.add((key,spec))
            if missing and c is not None:
                routes[key,spec].append((None,c,r))
                put(r,'路由 · '+spec,pretty(c),pretty(c),'原表总计，分解缺项')
            if any(x is None or x<=0 for x in (a,b,c)):continue
            routes[key,spec].append((a*b,c,r))
            put(r,'路由 · '+spec,pretty(c),pretty(c),'原表总计，单位以表头为准')
    for (file,common),variants in prefixes.items():
        # Count pages, not text fragments, and do not pick a city as correct.
        if len(variants)<2:continue
        ordered=sorted(variants.items(),key=lambda kv:-len({x['section'] for x in kv[1]}))
        if not any(len(a)>1 for _,a in ordered):continue
        first,ref=ordered[0]
        for k,part in ordered[1:]:
            if first in k or k in first:continue
            for r in ref+part:put(r,'图名地名前缀',r['text'][:65],clean(r['text'])[:60],'同一图册')
            positions=list(dict.fromkeys(x['section'] for x in part))
            b=dict(part[0],loc='、'.join(positions[:12])+('等' if len(positions)>12 else ''))
            warn('图名混用',f'同一图册出现不同地名前缀 “{first}” 与 “{k}”',ref[0],b,
                 '逐页核对工程名称栏、图名及图内站址，明确是多地设计还是沿用旧图。','优先核对')
    design=pdu.get('图纸',{})
    for role in ('预算','说明','清单'):
        ref=pdu.get(role,{})
        if len(ref)!=1 or len(design)!=1 or set(ref)==set(design):continue
        aa=next(iter(ref));bb=next(iter(design))
        warn('配电规格',f'PDU 电流标注 {aa} 与 {bb}',ref[aa][0],design[bb][0],
             '确认是否同一机柜、同一供电方式，分清总输入、支路和插孔额定电流，并核对孔位数与详图适用性。','优先核对')
        break
    # A generic name cannot establish the scope of a system-specific name.
    for broad,detail in [('蓄电池',r'(?:HVDC|UPS|直流|高压直流)(?:系统)?(?:蓄)?电池(?:组)?'),('空调',r'(?:行间|行级|列间|机房)(?:精密)?空调')]:
        refs=[x for k,items in by.items() if re.fullmatch(detail,k,re.I) for x in items if not x['hidden'] and '列位' not in x['scope']]
        refs=sorted(refs,key=lambda x:'规格 ' not in x['scope'])
        gens=[x for x in by.get(broad,[]) if not x['hidden']]
        if len(set(x['norm'] for x in refs))!=1 or len(set(x['norm'] for x in gens))!=1:continue
        a,b=refs[0],gens[0]
        if a['norm']==b['norm'] or a['file']==b['file'] or re.sub(r'^[\d.]+','',a['norm'])!=re.sub(r'^[\d.]+','',b['norm']):continue
        warn('设备范围',f"{a['field']} {a['value']} 与 {b['field']} {b['value']}，对象待核",a,b,
             '核实各系统分组、单套配置与采购计量单位。名称有包含关系，不能按差值直接增减。')
    links=defaultdict(list)
    for (key,spec),items in routes.items():
        total=sum(it[1] for it in items)
        if (key,spec) in incomplete:
            note(key[0],spec+' 原表总计汇总为 '+pretty(total)+'，部分行缺分解或存在规格差异，未比倍数。',key[1])
            continue
        base=sum(it[0] for it in items)
        ratio=total/base
        regs=[x for a in by.values() for x in a if x['file']!=key[0] and x.get('scope','').startswith('规格 ') and ('电缆' in x['field'] or '电力线' in x['field']) and re.search(r'(?<![\d.])'+re.escape(spec)+r'(?![\d.])',x['scope'].replace('×','*')) and x['norm'].endswith('米')]
        if len(regs)!=1:continue
        dest=regs[0]
        dst=number(dest['norm'][:-1])
        if dst is None or dst<=0:continue
        near=dst/total
        cell=dict(items[0][2],loc=items[0][2]['loc']+' 等 '+str(len(items))+' 行',
                  text=spec+' 路由长度×根数之和 '+pretty(base)+'，表中总计之和 '+pretty(total)+'。原始分行详见提取底稿，附表单位须确认。')
        put(cell,'路由系数追溯 '+spec,pretty(total),pretty(total),'另见 '+dest['loc']+' 预算 '+pretty(dst)+' 米')
        if ratio>Decimal('1.001') and near>Decimal('1.001') and abs(near-ratio)<Decimal('.02'):
            links[key,dest['file'],ratio.quantize(Decimal('.001'))].append((spec,cell,dest,near))
    for (key,file,ratio),triples in links.items():
        if len(triples)<2:continue
        triples.sort(key=lambda x:abs(x[3]-ratio))
        spec,a,b,near=triples[0]
        warn('线缆计量',f'{len(triples)} 种线缆的路由总计与预算数量疑似连续放大',a,b,
             '路由总计与长度×根数之比约 '+pretty(ratio)+'，示例 '+spec+' 预算与路由总计之比约 '+pretty(near)+'。请核对单位、取整及两次系数的用途，不能直接认定重复计取。','一般核对')
        note(file,'路由与预算对应的规格为 '+ '、'.join(t[0] for t in triples[:30])+'。该比较仅按截面文字匹配，多芯、材质、路径或计量单位不一致时应排除。','线缆复核')
