"""Read selected drawing title-block fields locally. Never use OCR as final evidence."""
import re
import unicodedata
from functools import lru_cache

UNIT = r'[\u4e00-\u9fffA-Za-z0-9（）()·]{3,38}?(?:有限责任公司|有限公司|设计研究院|设计院)(?:[\u4e00-\u9fff]{2,8}分公司)?'
TITLE = re.compile(r'(?:工程名称|图纸名称|项目名称|设计阶段|设计单位|图号|项目负责人|出图日期|图名|审核|制图|校核|比例)')
def norm(s):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',s))

@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=3,inter_op_num_threads=1)

def fields(words):
    result={}
    for i,(word,q) in enumerate(words):
        if q<.86: continue
        pair=words[i+1] if i+1<len(words) else ('',0)
        w=re.sub(r'^(?:设计单位|编制单位|设计院名称)[:|]?','',word)
        if re.fullmatch(UNIT,w) and not re.search('建设单位|业主|施工单位|委托',word):
            result.setdefault('图签单位',(w,q))
        if re.match(r'^(?:项目名称|工程名称|图签工程名称)',word) or re.fullmatch(r'20\d{2}年.{5,72}(?:工程|项目)',word):
            val=re.sub(r'^(?:图签)?(?:项目名称|工程名称)[:|]?','',word)
            if not val: val,q=pair
            if q>=.86 and re.fullmatch(r'.{5,85}(?:工程|项目|改造|整治|建设|扩建|搬迁|改建|建设项目)(?:一阶段设计|施工图设计)?',val):
                result.setdefault('工程名称',(val,q))
        if word.startswith('图号'):
            v=word[2:].lstrip(':')
            if not v:v,q=pair
            if q>=.89 and re.fullmatch(r'[A-Za-z0-9./_-]{4,40}',v) and re.search(r'\d',v):
                result.setdefault('图号',(v,q))
        if re.fullmatch(r'.{3,55}(?:示意图|平面图|系统图|布置图|路由图|接线图|安装图|施工图)',word):
            result.setdefault('图名',(re.sub('^图名:?','',word),q))
    return result

def attempt(page,angle):
    import numpy as np
    import pymupdf as pdf
    w,h=page.rect.width,page.rect.height
    clips={0:(.47*w,.748*h,w,h),-90:(0,.47*h,.252*w,h),90:(.748*w,0,w,.53*h),180:(0,0,.53*w,.252*h)}
    zone=pdf.Rect(*clips[angle])
    scale=min(5.,1650/max(zone.width,zone.height),950/min(zone.width,zone.height))
    pix=page.get_pixmap(matrix=pdf.Matrix(scale,scale).prerotate(angle),clip=zone,colorspace=pdf.csRGB,alpha=False,annots=False)
    image=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,3)
    out,_=engine()(image)
    words=[(norm(t),float(q)) for box,t,q in (out or []) if q>=.70]
    keys=set(TITLE.findall(' '.join(t for t,_ in words)))
    data=fields(words)
    if len(keys)<2 and not ('图签单位' in data and '工程名称' in data and keys):
        return {}
    return data

def read(path,rows,notices,limit=40):
    def note(loc,text):
        notices.append(dict(kind='覆盖',loc=loc,text=text,hidden=False))
    try:
        import pymupdf as pdf
        import numpy
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        note('图签 OCR','缺少 pymupdf、numpy 或 rapidocr_onnxruntime，未识别图签。请手工复查。')
        return
    text={}
    for r in rows:
        text[r['section']]=min(10000,text.get(r['section'],0)+len(norm(r['text'])))
    tried=hits=skip=0
    prev=None
    with pdf.open(str(path)) as doc:
        for idx in range(min(len(doc),1500)):
            section=f'物理页{idx+1}'
            if text.get(section,0)>=60:continue
            if tried>=limit:
                skip+=1
                continue
            tried+=1
            try:
                page=doc[idx]
                angles=[-90,0,90,180] if page.rect.height>page.rect.width else [0,180,-90,90]
                if prev is not None:angles=[prev]+[a for a in angles if a!=prev]
                best={};angle=None
                for a in angles:
                    data=attempt(page,a)
                    if len(data)>len(best) or ('图签单位' in data and '图签单位' not in best):
                        best=data;angle=a
                    if '图签单位' in best and len(best)>1:break
                if not best:
                    note(section,'图签 OCR 未取得可采信字段，回看整页、左侧或非标准图框。')
                    continue
                hits+=1;prev=angle
                where={-90:'左下·逆转90°',90:'右上·顺转90°',0:'右下',180:'左上·转180°'}[angle]
                for k,(val,q) in best.items():
                    loc=f'{section}·{where}·OCR {q:.2f}'
                    rows.append(dict(section=section,loc=loc,text=k+'：'+val,cells=[],hidden=False,ocr=k,reading=val))
                note(section,'图签 OCR 提取 '+ '、'.join(best)+'。回看该页确认，未识别字段和图形仍需人工复核。')
            except Exception as e:
                note(section,'图签 OCR 处理失败（'+type(e).__name__+'），请人工读取。')
    note('图签 OCR',f'仅试读前1500页内文本不足60字的图纸页，逐页尝试常用方向的图签区域。尝试 {tried} 页，取得候选字段 {hits} 页，超出限额 {skip} 页。OCR 分数只反映识别器输出，须核对原图。')

def compare_signatures(rows,put,warn,note):
    firms={};drawings={}
    for r in rows:
        if r['hidden']:continue
        t=norm(r['text'])
        if r.get('ocr'):
            k=r['ocr'];v=r['reading']
            if k!='工程名称':put(r,k,v,v,'图签 OCR，待回看原图')
            if k=='图签单位':drawings.setdefault(v,[]).append(r)
            continue
        if r['role'] not in ('图纸','说明') or len(t)>320:continue
        m=re.search(r'(?:^|[|,。;])(?:本(?:工程|项目))?(?:设计单位(?:名称)?|编制单位|设计单位为|设计编制单位)[:|为]*?('+UNIT+r')(?=$|[|,。;])',t)
        if not m and r['role']=='说明':
            m=re.search(r'^(?:由)?('+UNIT+r')负责.{0,26}设计.{0,15}编制',t)
        if not m:continue
        v=re.sub('^为','',m.group(1))
        if r['role']=='说明':
            firms.setdefault(v,r);put(r,'编制单位',v,v,'说明明示')
        else:
            drawings.setdefault(v,[]).append(r);put(r,'图签单位',v,v,'图纸文字')
    if len(firms)>1:
        note('全套','说明中出现不同编制单位，须按专业、分工及联合体核对，未自动判为冲突。','图签单位')
    elif len(firms)==1:
        ref=next(iter(firms))
        for v,items in drawings.items():
            if v==ref:continue
            locs=list(dict.fromkeys(i['file']+' '+i['section'] for i in items))
            locations='、'.join(locs[:10])+('等' if len(locs)>10 else '')
            warn('图签单位','图纸单位名称与说明编制单位不同（'+str(len(locs))+' 处）',firms[ref],
                 dict(items[0],text=v+'，见 '+locations),'回看图签，核对历史更名、专业分工、委托与出图日期。名称差异不能单独认定错签。')
