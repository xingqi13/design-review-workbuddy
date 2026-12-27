"""Extract explicit values. Never infer an unstated engineering unit."""
import re
import unicodedata
from decimal import Decimal,InvalidOperation
from collections import Counter, defaultdict

def clean(value):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',str(value))).replace('，',',')
def number(x):
    x=clean(x)
    if not re.fullmatch(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',x) or len(x)>38:return None
    try:return Decimal(x.replace(',',''))
    except InvalidOperation:return None
def pretty(x):
    if abs(x)<Decimal('1e-10') and x!=0:return str(x)
    s=format(x,'.8f').rstrip('0').rstrip('.')
    return s if s!='-0' else '0'
UNITS={k:(k,1) for k in '台 架 套 组 个 根 条 处 站 座 点 块 面 只 扇 樘 箱 芯 对 辆 基 项 间 层 段 路 孔 端 线 幅 单元 站点 米 平方米 立方米 工日 千克 元 %'.split()}
UNITS.update({'万元':('元',10000),'km':('米',1000),'千米':('米',1000),'公里':('米',1000),
              'm':('米',1),'m2':('平方米',1),'m3':('立方米',1),'kg':('千克',1),
              '吨':('千克',1000),'t':('千克',1000),'台站':('台站',1)})
UNIT_RE='|'.join(re.escape(k) for k in sorted(UNITS,key=len,reverse=True))
NUM=r'\d+(?:,\d{3})*(?:\.\d+)?'
def unit(u):
    u=clean(u).lower().strip('()')
    m=re.fullmatch(r'(10|100|1000)('+UNIT_RE+r')',u)
    if m:
        target,n=UNITS[m[2]]
        return target,n*int(m[1])
    return UNITS.get(u)
def label(x,aliases):
    x=clean(x).strip(':|。()')
    if x in aliases:return aliases[x]
    x=re.sub(r'^(?:本期|合计|总计|共计|其中|全工程|本项目|本工程)','',x)
    x=re.sub(r'^(?:新建|本次新增|新增|安装)(?=.{2,})','',x)
    m=re.fullmatch(r'(.{2,10})(搬迁|拆除|利旧|迁移)',x)
    if m and not re.match('原有|拆除|利旧',x):x=m[2]+m[1]
    return aliases.get(x,x)

def values(r,headers,aliases,put,warn):
    # One state per file, table and visibility. Never combine hidden rows with published totals.
    t=clean(r['text'])
    cells=[(k,clean(v)) for k,v in r['cells'] if clean(v)]
    c=dict(cells)
    h=headers[(r['file'],r['section'],r['hidden'])]
    def amount(k,q,u,scope='明细',col=None,source=None):
        val=number(q);conv=unit(u)
        if val is None or not conv or val<0:return
        if not k or len(k)>65 or re.search(r'^(?:[0-9、.()]+|数量|项目名称|单位|合计|总计|小计|其中.*|名称|子项|备注)$',k):return
        ev=dict(r)
        if col:
            if '!' in r['loc'] and (m:=re.search(r'!([A-Z]+)(\d+)',r['loc'])):
                ev['loc']=r['loc'].split('!')[0]+'!'+col+m[2]
            else:ev['loc']+=f'·{col}列'
        if source:ev['text']=source
        dim,scale=conv
        # Preserve trailing zeros of an explicit approximation: 1.20万元 differs in precision from 1.2万元.
        display=format(val,'f') if scope=='正文约数' else pretty(val)
        put(ev,k,display+u,pretty(val*scale)+dim,scope)
    if cells:
        if any(re.search('工程(?:概|预)算总表|总[概预]算表|工程投资汇总表',v) for _,v in cells):h['total']=True
        if h.get('total'):
            for k,v in cells:
                if v in ('(元)','单位:元','金额单位:元','单位:万元','(万元)'):h['money']='万元' if '万' in v else '元'
                if v in ('除税价','不含税价','含税价','不含税金额','含税金额'):
                    h.setdefault('tax',{})[k]='含税' if v.startswith('含') else '不含税'
            if h.get('money') and any(v.strip(':') in ('总计','工程总投资','投资总计','总投资') for _,v in cells):
                for col,tax in h.get('tax',{}).items():
                    if col in c:amount('投资总额·'+tax,c[col],h['money'],'总表',col)
        for k,v in cells:
            if re.fullmatch(r'合计值?\(工日\)',v):h['lab']=k
        if 'lab' in h:
            for k,v in cells:
                if v in ('技工','普工') and k>=h['lab']:h.setdefault('jobs',{})[k]=v+'工日'
            if any(re.fullmatch(r'(?:\(\d+\))?(?:合计|总计):?',v) for _,v in cells):
                for k,v in h.get('jobs',{}).items():
                    if k in c:amount(v,c[k],'工日','合计',k)
        matchcol=lambda pat:next((k for k,v in cells if re.fullmatch(pat,v)),None)
        name=matchcol(r'(?:项目名称|工作内容|子项|分项名称|设备名称|材料名称|名称|设备材料名称|项目|工程项目|工程内容|材料及设备名称|主要工程量名称)')
        quant=matchcol(r'(?:工程数量|数量|总数量|工程量|本期数量|长度\((?:米|m|km)\)|设计数量|合计数量|用量|数量\(合计\))')
        ucol=matchcol(r'(?:计量单位|单位|计量)')
        if name and quant and ucol:
            h['cols']=(name,quant,ucol,matchcol(r'单价(?:\(元\))?'),matchcol(r'(?:合价|金额|总价)(?:\(元\))?'),r)
            h['spec']=matchcol(r'(?:型号|规格(?:\(mm\))?|规格型号|型号规格|规格程式)')
            return
        if not r['hidden'] and len(cells)>=3 and all(number(v) is None for k,v in cells) and sum(len(v)<=18 for k,v in cells)>=3:
            h['wide']=(c,r)
        if (wide:=h.get('wide')) and any(v in ('合计','总计','总计:') for k,v in cells[:2]):
            names,head=wide
            for k,v in cells:
                if k not in names or number(v) is None or list(names.values()).count(names[k])!=1:continue
                m=re.fullmatch(r'(.{2,23}?)\(('+UNIT_RE+r')\)',names[k],re.I)
                if m:
                    amount(label(m[1],aliases),v,m[2],'横向合计',k,f"{head['loc']} {k}列 {names[k]} / 本行合计 {v}")
                elif 2<=len(names[k])<=16 and re.search(r'搬迁|拆除|新增|设备|整治|变压器|光缆|电缆|机柜|电源|布放|开通|空调|改造|蓄电池|走线架',names[k]):
                    put(dict(r,loc=r['loc']+'·'+k+'列',text=f"{head['loc']} {k}列 {names[k]} / 本行合计 {v}（表头未见单位）"),
                        label(names[k],aliases),v,pretty(number(v))+'未标单位','合计缺单位')
        if 'cols' in h:
            nc,qc,uc,pc,ac,head=h['cols']
            if nc in c and qc in c and uc in c:
                item=label(c[nc],aliases);q=c[qc];u=c[uc]
                if unit(q) and number(u)!=None:
                    warn('列位异常',f"数量列 {qc} 出现单位，单位列 {uc} 出现数字",head,r,'对照该表表头检查列位，整表排查后再汇总。',group=('swap',r['file'],r['section']))
                    q,u=u,q
                    amount(item,q,u,'列位待核',None)
                else:
                    spec=clean(c.get(h.get('spec'),''))
                    scope='表列' if not spec else '规格 '+spec[:42]
                    amount(item,q,u,scope,qc)
                    if pc and ac and pc in c and ac in c:
                        a,b,z=number(q),number(c[pc]),number(c[ac])
                        if None not in (a,b,z) and a>=0 and b>=0 and abs(a*b-z)>Decimal('0.01'):
                            warn('价量复算',f'{item} 数量×单价为 {pretty(a*b)}，表列 {pretty(z)}',head,r,'核实计价单位、折扣、精度及公式引用，确认是否确有偏差。')
                return
        # Short row with explicit name, quantity and unit, in either column order.
        if 3<=len(cells)<=7 and 'cols' not in h:
            vals=[v for k,v in cells]
            for i in range(1,len(vals)-1):
                q,u=vals[i:i+2]
                if unit(q) and number(u) is not None:q,u=u,q
                if number(q) is not None and unit(u) and len(vals[i-1])>=2 and re.search('[一-龥]',vals[i-1]):
                    amount(label(vals[i-1],aliases),q,u,'邻列')
                    break
        if len(cells)>2:return
    for m in re.finditer(r'('+NUM+r')个?(技工|普工)工日|(技工|普工)工日(?:总计|合计|为|:)?('+NUM+r')',t):
        amount((m[2] or m[3])+'工日',m[1] or m[4],'工日','正文')
    for m in re.finditer(r'(?:总投资|工程投资总额|投资预算总金额|总预算|预算总金额|投资合计|投资总额)(?:为)?(?:\((不含税|除税价?|含税价?)\))?(?:为|:)?(?:约为|约计|约合|约)?(?:人民币)?('+NUM+r')(万元|元)',t):
        tax=m[1] or ''
        if not tax:
            pre=t[max(0,m.start()-5):m.start()]
            tax=next((v for v in ('不含税','除税','含税') if v in pre),'')
        tax='不含税' if tax.startswith(('不','除')) else ('含税' if tax else '税口径未明')
        amount('投资总额·'+tax,m[2],m[3],'正文约数' if '约' in m[0] else '正文')
    if len(t)>900 or re.search(r'每(?:个|站|台|处)|单[站台]|例如|示例|原有.*现有',t):return
    # Preserve the label of "项目项:数字单位" rather than treating the colon as a sentence boundary.
    t=re.sub(r'(?<=[一-龥A-Za-z])[:|](?=[0-9]+(?:[.][0-9]+)?(?:'+UNIT_RE+r')(?:$|[，,。；;｜|、]))','',t,flags=re.I)
    for part in re.split(r'[，,。；;：:｜|、\n]',t):
        part=re.sub(r'^(?:本期|本次|本工程|工程量|本项目|共计|总计|合计|建设规模|共|主要建设内容为)','',part)
        m=re.fullmatch(r'([a-zA-Z一-龥0-9/()\-]{2,28}?)(?:数量为|数量|全长|长度|总长|合计|共计|共|为|计|约)?('+NUM+r')('+UNIT_RE+r')(?:整|左右)?',part,re.I)
        if m and not re.search(r'(/|[.×*]|[0-9]$|日$|年$|利息|比例|面积为|金额|投资|费用|编号|坐标|图号)',m[1]) and m[3] not in ('元','万元','%','工日'):
            amount(label(m[1],aliases),m[2],m[3],'正文')
        else:
            m=re.fullmatch(r'(新增|新建|搬迁|拆除|安装|利旧|布放)('+NUM+r')('+UNIT_RE+r')([一-龥A-Za-z]{2,18})',part,re.I)
            if m:amount(label(m[1]+m[4],aliases),m[2],m[3],'正文')
