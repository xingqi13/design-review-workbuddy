"""Supplement PDF line extraction with ruled tables carrying explicit measure headers."""
import re
from openpyxl.utils import get_column_letter

def ruled(path):
    import pdfplumber
    rows=[];problems=[];checked=0
    with pdfplumber.open(str(path)) as pdf:
        for i,page in enumerate(pdf.pages[:140],1):
            try:
                if not page.chars or len(page.chars)>12000 or len(page.lines)+len(page.rects)>2400 or len(page.curves)>1500:
                    problems.append(i); continue
                checked+=1
                for j,grid in enumerate(page.extract_tables()[:20],1):
                    if len(grid)<2 or len(grid)>400 or len(grid[0])>30: continue
                    h=' '.join(str(cell or '') for row in grid[:4] for cell in row)
                    title=re.sub(r'\s+','',h)
                    if not ('单位' in title and re.search('数量|工程量|工程数量|用量|长度', title)):continue
                    sec=f'物理页{i}·网格表{j}'
                    for n,row in enumerate(grid,1):
                        cells=[[get_column_letter(c),str(v).strip()] for c,v in enumerate(row,1) if v and str(v).strip()]
                        if not cells:continue
                        text=' | '.join(v for _,v in cells)
                        if len(text)>3000: continue
                        rows.append(dict(text=text,cells=cells,loc=sec+f'·行{n}',section=sec,hidden=False))
            except Exception:
                problems.append(i)
            finally:
                if hasattr(page,'close'):page.close()
        rest=len(pdf.pages)-min(len(pdf.pages),140)
    msg=f'尝试识别 {checked} 页有边框表格。提取 {len(rows)} 行，行列关系是推测，须核实原版。'
    if problems:msg+=f' {len(problems)} 页无文字、过于复杂或解析失败，未读网格，如第 '+','.join(map(str,problems[:8]))+' 页。'
    if rest:msg+=f' 后续 {rest} 页未做表格识别。'
    return rows,msg
