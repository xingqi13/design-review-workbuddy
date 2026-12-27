"""Verify existing PDF title-block cells locally. An OCR omission is never a blank."""
from collections import defaultdict
from statistics import median
import re

# Values are shown in this order even if a rotated PDF lists labels in another order.
_FIELDS = (('图号', '图纸编号', '设计图号', '图纸号'),
           ('出图日期', '设计日期', '制图日期', '绘图日期', '日期'),
           ('设计阶段', '设计阶段名称', '阶段'),
           ('单位比例', '比例', '比例尺', '图纸比例'))
_LABEL = {name: i for i, group in enumerate(_FIELDS) for name in group}
_TITLE = {'工程名', '工程名称', '项目名称', '项目名', '图名', '图纸名称'}
_ROT = {(1, 0): 0, (0, 1): -90, (-1, 0): 180, (0, -1): 90}
_PAGE_LIMIT = 40


def _labelled(page, pdf):
    """Require a compact title block, native anchor words and one unambiguous reading axis."""
    groups = defaultdict(list)
    spans = []
    for block in page.get_text('dict', flags=0).get('blocks', ()):
        for line in block.get('lines', ()):
            if len(spans) > 15000:
                return
            runs = line.get('spans', ())
            spans.extend(pdf.Rect(s['bbox']) for s in runs if s['text'].strip())
            key = re.sub(r'[\s:：]', '', ''.join(s['text'] for s in runs))
            if key not in _LABEL and key not in _TITLE:
                continue
            axis = tuple(round(x, 2) for x in line['dir'])
            if axis in _ROT:
                groups[_ROT[axis]].append((key, pdf.Rect(line['bbox'])))
    choices = []
    for angle, parts in groups.items():
        cells = [(k, box) for k, box in parts if k in _LABEL]
        kinds = {_LABEL[k] for k, _ in cells}
        if (not 2 <= len(kinds) == len(cells) or not any(_LABEL[k] == 0 or k == '出图日期' for k, _ in cells)
                or not any(k in _TITLE for k, _ in parts)):
            continue
        # Work in the normalized reading direction, independent of the PDF's /Rotate.
        normal = pdf.Matrix(1, 1).prerotate(angle)
        boxes = [box * normal for _, box in cells]
        em = median(box.height for box in boxes)
        bounds = pdf.Rect(boxes[0])
        for box in boxes[1:]:
            bounds |= box
        if (em < 1.6 or bounds.width > 75*em or bounds.height > 23*em
                or any(not 0.62*em <= b.height <= 1.65*em for b in boxes)):
            continue
        if not any(k in _TITLE and (box*normal).intersects(bounds + (-46*em, -18*em, 46*em, 18*em))
                   for k, box in parts):
            continue
        choices.append((angle, cells, em, bounds))
    if len(choices) == 1:
        return (*choices[0], spans)


def _right_cell(gray, dark, box, np):
    """Return only a closed label/value pair, in local pixel coordinates."""
    x0, y0, x1, y1 = map(round, box)
    em = y1-y0
    h, w = gray.shape
    if em < 13 or x1-x0 < em or x0 <= 0 or x1 >= w or y0 <= 0 or y1 >= h:
        return
    # Nearest continuous ruling above and below the label; no guessed cell offsets.
    mid = (y0+y1)//2
    pad = max(2, em//5)
    bars = np.flatnonzero(dark[:, x0+pad:x1-pad].all(axis=1))
    up, down = bars[bars < mid], bars[bars > mid]
    if not len(up) or not len(down):
        return
    top, bottom = int(up[-1]), int(down[0])
    if not (.4*em <= mid-top <= 2.3*em and .4*em <= bottom-mid <= 2.3*em):
        return
    verticals = np.flatnonzero(dark[top:bottom+1, :].all(axis=0))
    left = verticals[verticals <= x0+pad]
    right = verticals[verticals >= x1-pad]
    if not len(left) or not len(right):
        return
    sep = int(right[0])
    start = sep
    while start < w and dark[top:bottom+1, start].all():
        start += 1
    following = right[right >= start]
    if not len(following):
        return
    end = int(following[0])
    if not (1.25*em < end-start <= 35*em and sep-int(left[-1]) < 14*em and start-sep <= .35*em):
        return
    if not all(dark[y, int(left[-1]):end+1].all() for y in (top, bottom)):
        return
    # This is a label, not just an invisible text layer on top of an empty grid.
    if dark[y0+1:y1-1, x0+pad:x1-pad].mean() < .015:
        return
    return start, top+1, end, bottom


def _inspect(page, pdf, np):
    data = _labelled(page, pdf)
    if not data:
        return
    angle, labels, em, bounds, spans = data
    view = page.rotation_matrix
    align = pdf.Matrix(1, 1).prerotate(angle-page.rotation)
    region = (bounds + (-9*em, -4*em, 37*em, 4*em)) * ~align
    # Translation of the /Rotate transform must be included in the clip as well.
    region = region + (view.e, view.f, view.e, view.f)
    region &= page.rect
    if region.is_empty:
        return
    normal = region * align
    factor = min(28/em, 2300/normal.width, 1000/normal.height, 10)
    if factor*em < 14:
        return
    mat = pdf.Matrix(factor, factor).prerotate(angle-page.rotation)
    pix = page.get_pixmap(matrix=mat, clip=region, colorspace=pdf.csGRAY, alpha=False, annots=True)
    image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    dark = image < 174
    local = mat * pdf.Matrix(1, 0, 0, 1, -pix.x, -pix.y)
    raw = view * local
    checks, blanks = set(), []
    source = ~raw
    for name, box in sorted(labels, key=lambda x: _LABEL[x[0]]):
        pos = _right_cell(image, dark, box*raw, np)
        if not pos:
            continue
        checks.add(_LABEL[name])
        x0, y0, x1, y1 = pos
        # Leave one pixel for border antialiasing. Images, outlines and annotations count as ink.
        core = image[y0+1:y1-1, x0+1:x1-1]
        if core.size < 100 or core.min() < 246:
            continue
        rect = pdf.Rect(x0+1, y0+1, x1-1, y1-1)
        inside = rect * source
        if any(b.intersects(inside) for b in spans):
            continue
        b = rect * ~local
        x = (b.x0+b.x1)*.5/page.rect.width
        y = (b.y0+b.y1)*.5/page.rect.height
        blanks.append((name, f'X{x:.1%} Y{y:.1%}'))
    if len(checks) >= 2 and checks.intersection({0, 1}):
        return len(checks), blanks


def read_title_fields(path, rows, notes, selected=None):
    """Only check a bounded subset. Do not infer an empty cell from missing OCR."""
    def notify(message):
        notes.append(dict(kind='覆盖', loc='图签格核验', text=message, hidden=False))

    try:
        import pymupdf as pdf
        import numpy as np
    except (ImportError, OSError):
        notify('缺少可用的 PyMuPDF 或 NumPy，未检查图签格。请逐页核对。')
        return
    pages = checked = cells = skipped = found = failed = 0
    try:
        with pdf.open(path) as doc:
            if doc.needs_pass:
                notify('文档受保护，未检查图签格。')
                return
            pages = len(doc)
            chosen = range(1, min(pages, _PAGE_LIMIT)+1) if selected is None else selected
            for n in sorted({i for i in chosen if 1 <= i <= min(1500, pages)})[:_PAGE_LIMIT]:
                try:
                    result = _inspect(doc[n-1], pdf, np)
                except Exception:
                    failed += 1
                    continue
                if not result:
                    skipped += 1
                    continue
                count, blanks = result
                checked += 1
                cells += count
                if not blanks:
                    continue
                found += len(blanks)
                section = f'物理页{n}'
                detail = '、'.join(f'{key}（{xy}）' for key, xy in blanks)
                rows.append(dict(section=section, loc=section+'·图签格', cells=[], hidden=False,
                                 text=f'图签标签右侧封闭格内未见文字或明显墨迹，格中心为{detail}。',
                                 title_check=True, title_page=n, title_missing=[k for k, _ in blanks]))
    except Exception as exc:
        notify('图签格核验未完成（'+type(exc).__name__+'），请回查原图。')
        return
    notify(f'共 {pages} 页，在所选范围内核验 {checked} 页 {cells} 格，疑似空栏 {found} 格。'
           f'原生标签或格线不足 {skipped} 页，读取失败 {failed} 页，范围外 {pages-checked-skipped-failed} 页。'
           '限图号、日期、阶段、比例等可定位的右邻封闭格，默认前 40 页，可用 --ocr-pages 指定。'
           '纯扫描图签、转曲标签、无框或上下排版不作空栏判定。坐标相对当前页左上角，须放大原图核实。')


def review_title_fields(all_rows, put, warn, note):
    grouped = defaultdict(list)
    for row in all_rows:
        if (row.get('title_check') and row.get('title_missing') and
                row.get('role') == '图纸' and not row.get('hidden')):
            grouped[row['file']].append(row)
    for items in grouped.values():
        items.sort(key=lambda r: r['title_page'])
        affected = defaultdict(list)
        for r in items:
            for key in r['title_missing']:
                affected[key].append(r['title_page'])
                put(r, '图签疑似空栏', key, key, '封闭格核验，待看原图')
        details = '、'.join(k if len(ns) == len(items) else f'{k}（{len(ns)}页）'
                            for k, ns in affected.items())
        pages = '、'.join(str(r['title_page']) for r in items[:5])
        where = f'物理页{pages}' if len(items) <= 5 else f'物理页{pages}等{len(items)}页'
        warn('图签空栏', where+'的图签中，'+details+'栏未见填写痕迹',
             items[0], items[-1] if len(items)>1 else None,
             '逐页按图纸文字表中的图签格坐标放大核对。核实图版、签发要求和另处标注，'
             '排除浅色字、跨格或非右邻填值。工程名中的年份不能代替出图日期。')
