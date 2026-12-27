"""Optional local OCR across complete drawing sheets, including hybrid PDFs."""
from collections import Counter
from functools import lru_cache
import re

def page_selection(spec):
    if spec is None:return None
    chosen=set()
    for token in spec.split(','):
        m=re.fullmatch(r'([1-9]\d{0,4})(?:-([1-9]\d{0,4}))?',token.strip())
        if not m:raise ValueError('物理页用 1,3-5 的形式指定')
        a,b=int(m[1]),int(m[2] or m[1])
        if not a<=b<=1500 or b-a>=40:raise ValueError('请选择 1–1500 内最多 40 页')
        chosen.update(range(a,b+1))
        if len(chosen)>40:raise ValueError('一次最多 40 页')
    return sorted(chosen)

@lru_cache(maxsize=1)
def reader():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=3,inter_op_num_threads=1,
                    max_side_len=2600,det_limit_side_len=2560,det_limit_type='max')

def orientation(page,known):
    if known is not None:return known
    vectors=Counter()
    # Native text direction is relative to the unrotated PDF, unlike the rendered pixel image.
    for block in page.get_text('dict',flags=0).get('blocks',()):
        for line in block.get('lines',()):
            direction=tuple(round(d) for d in line['dir'])
            vectors[direction]+=sum(len(s['text'].strip()) for s in line.get('spans',()))
    if vectors:
        direction=vectors.most_common(1)[0][0]
        raw={(0,1):-90,(0,-1):90,(-1,0):180,(1,0):0}.get(direction,0)
        return ((raw-page.rotation+90)%360)-90
    return -90 if page.rect.height>page.rect.width else 0

def detect(page,angle):
    import pymupdf as pdf
    import numpy as np
    factor=min(5.,2400/max(page.rect.width,page.rect.height))
    image=page.get_pixmap(matrix=pdf.Matrix(factor,factor).prerotate(angle),
                          colorspace=pdf.csGRAY,alpha=False,annots=True)
    mat=np.frombuffer(image.samples,dtype=np.uint8).reshape(image.height,image.width)
    results,_=reader()(mat)
    parsed=[]
    for points,value,q in results or []:
        value=re.sub(r'[\x00-\x1f]',' ',str(value)).strip()
        if not value or q<.50:continue
        x=sum(p[0] for p in points)/len(points)/image.width
        y=sum(p[1] for p in points)/len(points)/image.height
        # Map the center to the PDF viewer orientation with origin at upper left.
        x,y={0:(x,y),-90:(1-y,x),90:(y,1-x),180:(1-x,1-y)}[angle]
        parsed.append((x,y,value,float(q)))
    return parsed

def scan(path,rows,notes,selected=None):
    def notice(loc,msg):
        notes.append(dict(kind='覆盖',loc=loc,text=msg,hidden=False))
    try:
        import pymupdf as pdf
        import numpy
        reader()
    except Exception as exc:
        notice('全图 OCR','本机离线组件或模型不可用（'+type(exc).__name__+'），未做图面 OCR。')
        return
    angles={}
    for r in rows:
        if not r.get('ocr'):continue
        for key,a in [('逆转90',-90),('顺转90',90),('转180',180),('右下',0)]:
            if key in r['loc']:angles[r['section']]=a;break
    with pdf.open(str(path)) as doc:
        todo=[j for j in (selected if selected is not None else range(1,41)) if j<=len(doc)]
        ok=seen=0
        for index in todo:
            key=f'物理页{index}'
            try:
                page=doc[index-1]
                angle=orientation(page,angles.get(key))
                words=detect(page,angle)
                # A sparse or sideways scan without a title block may need the other orientation.
                if sum(1 for _,_,v,q in words if len(v)>=4 and q>=.8)<2 and key not in angles:
                    alt=0 if angle in (90,-90) else -90
                    more=detect(page,alt)
                    quality=lambda parts:sum(len(v) for _,_,v,q in parts if len(v)>1 and q>=.8)
                    if quality(more)>quality(words):words,angle=more,alt
                if not words:
                    notice(key,'全图 OCR 未取得文字，请人工查看图面。')
                    continue
                ok+=1
                seen+=len(words)
                for n,(x,y,v,q) in enumerate(words,1):
                    loc=f'{key}·块{n}·X{x:.0%} Y{y:.0%}·OCR {q:.2f}'
                    rows.append(dict(section=key,loc=loc,text=v,cells=[],hidden=False,drawing_ocr=True,
                                     score=q,center=(x,y),turn=angle))
                notice(key,f'全图 OCR 旋转 {angle}°，识别 {len(words)} 块。低分、叠字、裁切与混排请放大原图核实。')
            except Exception as exc:
                notice(key,'全图 OCR 未完成（'+type(exc).__name__+'），保留其他可读页。')
        msg=f'全图 OCR 共 {len(doc)} 页，尝试 {len(todo)} 页，有结果 {ok} 页，提取 {seen} 块。未尝试 {len(doc)-len(todo)} 页。'
        notice('全图 OCR',msg+'见图纸文字表。X、Y 为原页左上角起算的相对位置。可用 --ocr-pages 分批指定物理页。OCR 结果不代表所有标注已读。')
