"""Read one explicit design set. All output goes to a new directory."""
from __future__ import annotations
import argparse
import json
import hashlib
import sys
import re
from pathlib import Path
from collections import Counter
from audit import compare
from reports import write

DOCS={'.doc','.docx','.pdf','.xlsx','.xlsm','.txt','.md'}
CAD={'.dxf','.dwg'}
ROLES=('说明','图纸','预算','估算','清单','方案','其他')
def infer(f):
    # A priced workbook can also mention quantities in its file name.
    if f.suffix.lower() in ('.xlsx','.xlsm') and '工作量' in f.stem:
        if re.search('预算|概算|造价',f.stem):return '预算'
        if re.search('工作量(?:统计|汇总|明细|一览|表|清单|$)',f.stem):return '清单'
    for k,v in [('图纸','图纸|设计图|平面图|系统图|图册'),('清单','工程量|清单|附表|布线表|材料表|设备表'),('说明','说明|文本|设计书'),('估算','估算|建议书|可研'),('预算','预算|概算|造价'),('方案','方案|规划')]:
        if re.search(v,f.stem): return k
    return '图纸' if f.suffix.lower() in CAD else '其他'

def load_cfg(path):
    if not path: return {}
    cfg=json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(cfg,dict) or set(cfg)-{'roles','project','aliases','watch'}:
        raise ValueError('仅接受 roles、project、aliases、watch。')
    for k in ['roles','aliases']:
        obj=cfg.get(k,{})
        if not isinstance(obj,dict) or not all(isinstance(x,str) and isinstance(v,str) and x.strip() and v.strip() for x,v in obj.items()):
            raise ValueError(k+' 应为非空字符串到字符串的映射')
    if not all(r in ROLES for r in cfg.get('roles',{}).values()):
        raise ValueError('角色须为 '+','.join(ROLES))
    if not isinstance(cfg.get('project',''),str) or not isinstance(cfg.get('watch',[]),list) or not all(isinstance(k,str) and k.strip() for k in cfg.get('watch',[])):
        raise ValueError('project 为字符串，watch 为旧模板关键词数组')
    return cfg

def checksum(f):
    h=hashlib.sha256()
    with f.open('rb') as handle:
        for chunk in iter(lambda:handle.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()

def read_file(f,opts,role):
    ext=f.suffix.lower()
    if ext in DOCS:
        import sources
        rr,nn=sources.extract(f,office=opts.office)
        if ext=='.pdf' and rr:
            try:
                from pdf_grid import ruled
                add,msg=ruled(f)
                rr.extend(add)
            except ImportError:msg='可选依赖 pdfplumber 缺失，未做网格表格识别。'
            except Exception:msg='网格表格识别失败，仅保留普通 PDF 文本结果。'
            nn.append(dict(kind='覆盖',loc='PDF 表格',text=msg,hidden=False))
        if ext=='.pdf' and role=='图纸':
            try:
                from title_fields import read_title_fields
                read_title_fields(f,rr,nn,opts.ocr_pages)
            except Exception as e:
                nn.append(dict(kind='覆盖',loc='图签格核验',text='图签格核验未完成（'+type(e).__name__+'），请查看原始图框。',hidden=False))
            if opts.ocr:
                try:
                    from signatures import read
                    read(f,rr,nn)
                except Exception as e:
                    nn.append(dict(kind='覆盖',loc='图签 OCR',text='未完成图签提取（'+type(e).__name__+'）。',hidden=False))
                try:
                    from page_ocr import scan
                    scan(f,rr,nn,opts.ocr_pages)
                except Exception as e:
                    nn.append(dict(kind='覆盖',loc='全图 OCR',text='未完成图面识别（'+type(e).__name__+'）。',hidden=False))
            else:nn.append(dict(kind='覆盖',loc='全图 OCR',text='未启用图签及图面识别，含混合、扫描或转曲内容的图纸可加 --ocr 重试。',hidden=False))
        return rr,nn
    if ext in CAD:
        import drawings
        return drawings.extract(f,convert=opts.convert)
    return [],[dict(kind='覆盖',loc='文件',text='不支持该格式。请提供对应可检索的 PDF、DOCX、XLSX 或 DXF 副本。',hidden=False)]

def main():
    ap=argparse.ArgumentParser(description='读取一套同版设计文件，输出可追溯的交叉审查线索。')
    ap.add_argument('source',type=Path,help='仅放本次文件的输入目录')
    ap.add_argument('--out',type=Path,required=True,help='必须是输入目录之外、尚不存在的新目录')
    ap.add_argument('--office',action='store_true',help='允许 Word 在本机读取旧 DOC 的副本')
    ap.add_argument('--convert',action='store_true',help='允许本机转换 DWG 副本')
    ap.add_argument('--config',type=Path,help='可选 JSON，配置工程名、角色、同义项与旧模板关键词')
    ap.add_argument('--recursive',action='store_true',help='含子文件夹，请先排除历史版本')
    ap.add_argument('--ocr',action='store_true',help='本机离线试读图纸 PDF 图签与整页文字，默认全图前 40 页')
    ap.add_argument('--ocr-pages',help='全图 OCR 与图签格核验物理页范围，如 1,3-6，单次至多 40 页。自动启用 --ocr')
    opts=ap.parse_args()
    if opts.ocr_pages is not None:
        from page_ocr import page_selection
        try:opts.ocr_pages=page_selection(opts.ocr_pages)
        except ValueError as exc:ap.error(str(exc))
        opts.ocr=True
    root=opts.source.resolve(strict=True)
    out=opts.out.resolve()
    if not root.is_dir() or out.exists() or root==out or root in out.parents: ap.error('核对输入目录和全新的外部输出目录')
    cfg=load_cfg(opts.config)
    candidates=sorted(root.rglob('*') if opts.recursive else root.iterdir(),key=lambda x:x.as_posix().casefold())
    todo=[]
    for f in candidates:
        if f.is_symlink() or not f.is_file() or f.name.startswith(('~$','.','~WR')) or root not in f.resolve().parents:continue
        if opts.config and f.resolve()==opts.config.resolve():continue
        todo.append(f)
    if not todo or len(todo)>120:ap.error('请仅放入一套 1 至 120 份设计文件')
    absent=set(cfg.get('roles',{}))-{x.relative_to(root).as_posix() for x in todo}
    if absent:ap.error('roles 中存在无法匹配的相对路径。请核对后再运行。')
    files=[]; rows=[]; notes=[]; seen={}
    def note(key,text):
        notes.append(dict(file=key,kind='覆盖',loc='范围',text=text,hidden=False))
    if not opts.recursive and any(x.is_dir() for x in candidates):
        note('全套','默认仅读顶层文件，子目录未纳入。')
    for num,f in enumerate(todo,1):
        key=f'F{num:02d}'; name=f.relative_to(root).as_posix()
        role=cfg.get('roles',{}).get(name,infer(f))
        meta=dict(id=key,name=name,role=role,sha256='',state='未读取',count=0)
        files.append(meta)
        try:
            if f.stat().st_size>200*1024**2:note(key,'单个文件超过 200 MiB，请拆分副本后复核。');continue
            sig=meta['sha256']=checksum(f)
            if sig in seen:
                meta['state']='内容重复'
                note(key,'与 '+seen[sig]+' 文件内容完全相同，仅计一次。');continue
            rr,nn=read_file(f,opts,role)
            if checksum(f)!=sig:note(key,'读取期间源文件发生变化，已排除。');continue
            if rr:seen[sig]=key
            meta['count']=len(rr)
            meta['state']=('有范围提示' if any(n['kind']=='覆盖' for n in nn) else '已提取') if rr else '无可用文本'
            if not rr and not nn:note(key,'没有可提取的文字。')
            rows.extend(dict(r,file=key,role=role) for r in rr)
            notes.extend(dict(n,file=key) for n in nn)
        except Exception as e:
            note(key,'读取失败（'+type(e).__name__+'）。请检查可访问性、依赖、格式或加密，导出副本再试。')
    done=[m for m in files if m['count']]
    for k,n in [('说明','设计说明'),('图纸','图纸'),('预算','预算或概算')]:
        if not any(m['role']==k for m in done):note('全套','未识别可用的'+n+'，对应跨册比对受限。可在配置中指定角色。')
    if len(done)<2:note('全套','不足两份独立可读文件，无法完成跨文件比对。')
    issues,facts,coverage=compare(files,rows,notes,cfg)
    out.mkdir(parents=True,exist_ok=False)
    write(out,files,issues,facts,coverage,rows)
    print(json.dumps(dict(version='1.4.0',files=len(files),read=len(done),facts=len(facts),candidates=len(issues),
                          levels=dict(Counter(i['level'] for i in issues)),coverage=len(coverage)),ensure_ascii=False))
    return 0 if done else 2

if __name__=='__main__':
    sys.exit(main())
