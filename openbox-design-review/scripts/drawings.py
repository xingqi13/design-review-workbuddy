"""Local DXF evidence extraction. No CAD installation needed for DXF input."""
from pathlib import Path
from collections import Counter, defaultdict
import math
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata


def _notice(text, loc="图纸", kind="覆盖", hidden=False):
    return dict(kind=kind, loc=loc, text=text, hidden=hidden)


def _column(index):
    col = ""
    while index:
        index, rem = divmod(index - 1, 26)
        col = chr(65 + rem) + col
    return col


def _frame(ent):
    # Use a closed, axis-aligned outer sheet boundary, not the insertion point.
    if ent.dxftype() != "LWPOLYLINE" or len(ent) not in (4, 5):
        return None
    pts = [(round(x, 4), round(y, 4)) for x, y in ent.get_points("xy")]
    if not ent.closed and pts[0] != pts[-1]:
        return None
    xs, ys = {p[0] for p in pts}, {p[1] for p in pts}
    if len(set(pts)) != 4 or len(xs) != 2 or len(ys) != 2:
        return None
    a, b, c, d = min(xs), min(ys), max(xs), max(ys)
    return (c-a)*(d-b), a, b, c, d


def _layout(layout, layers, budget, skipped):
    frames, points = [], []
    name = layout.name
    def take(ent, hidden=False, block=None, lineage=()):
        if budget[0] <= 0 or budget[1] <= 0:
            return
        budget[0] -= 1
        typ = ent.dxftype()
        if typ not in {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "INSERT", "LWPOLYLINE", "ACAD_TABLE"}:
            if typ in ("IMAGE", "ACAD_PROXY_ENTITY", "PDFUNDERLAY"):
                skipped["影像、代理或底图对象"] += 1
            return
        layer = layers.get(ent.dxf.layer.casefold())
        hid = bool(hidden or ent.dxf.get("invisible", 0) or (layer and (layer.is_off() or layer.is_frozen())))
        if typ == "LWPOLYLINE":
            if block is not None:
                rect = _frame(ent)
                if rect:
                    block.append(rect)
            return
        if typ == "INSERT":
            key = ent.dxf.name
            if key in lineage or len(lineage) >= 10:
                skipped["嵌套过深或循环块"] += 1
                return
            if ent.mcount > 1:
                for item in ent.multi_insert():
                    if budget[0] <= 0 or budget[1] <= 0:
                        break
                    take(item, hid, block, lineage)
                return
            if ent.block() is None or ent.block().block.is_xref:
                skipped["外部参照或缺失块"] += 1
                return
            at = len(points)
            rects = [] if re.search(r"图框|图幅|边框|frame|border|title.?block", key, re.I) else block
            for attr in ent.attribs:
                take(attr, hid, rects, lineage)
            def not_supported(_, reason):
                skipped["块中未能变换的对象"] += 1
            for item in ent.virtual_entities(skipped_entity_callback=not_supported):
                take(item, hid, rects, lineage+(key,))
                if budget[0] <= 0 or budget[1] <= 0:
                    break
            if rects and rects is not block and not hid and len(points) > at:
                area, x0, y0, x1, y1 = max(rects)
                h = max(pt[2] for pt in points[at:])
                if min(x1-x0,y1-y0) > 20*h and len(frames) < 500:
                    frames.append((area, x0, y0, x1, y1))
            return
        if typ == "ACAD_TABLE":
            skipped["原生 CAD 表格未展开"] += 1
            return
        if typ == "ATTDEF" and not ent.is_const:
            return
        if typ in ("ATTRIB", "ATTDEF"):
            hid = hid or bool(ent.dxf.flags & 1)
        value = ent.plain_text().strip()
        if not value:
            return
        if len(value) > 4000:
            skipped["超长文本已截取前 4000 字"] += 1
            value = value[:4000]
        p = ent.dxf.insert
        if typ == "MTEXT":
            h, rotation = ent.dxf.char_height, ent.get_rotation()
        else:
            h, rotation = ent.dxf.height, ent.dxf.rotation
            if ent.dxf.hasattr("align_point") and (ent.dxf.halign or ent.dxf.valign):
                p = ent.dxf.align_point
        if not all(map(math.isfinite, (p.x, p.y, h, rotation))):
            skipped["无效坐标"] += 1
            return
        if typ in ("ATTRIB", "ATTDEF"):
            tag = ent.dxf.tag.strip()
            if tag and not value.startswith(tag):
                value = tag+"："+value
        points.append((p.x, p.y, max(abs(h), 1e-6), value, hid, abs(math.remainder(rotation,360))>3))
        budget[1] -= 1
    for ent in layout:
        if budget[0] <= 0 or budget[1] <= 0:
            break
        try:
            take(ent)
        except Exception as exc:
            skipped["对象解析异常 "+type(exc).__name__] += 1
    grouped = defaultdict(list)
    frames = sorted(set(frames), key=lambda f:(-f[4],f[1]))
    for pt in points:
        x, y = pt[:2]
        ids = [i for i,(_,a,b,c,d) in enumerate(frames,1) if a<=x<c and b<=y<d]
        section = name + (f"·图框{ids[0]}" if len(ids)==1 else ("·未分框" if frames else ""))
        grouped[section,pt[4]].append(pt)
    for (section,hid), entries in grouped.items():
        line = []
        for pt in sorted(entries, key=lambda p:(-p[1],p[0])):
            if pt[-1] or "\n" in pt[3]:
                yield _row([pt],section,hid)
                continue
            if line and abs(pt[1]-line[0][1]) > 0.45*min(pt[2],line[0][2]):
                yield from _split(line,section,hid)
                line = []
            line.append(pt)
        if line:
            yield from _split(line,section,hid)


def _split(line, section, hidden):
    group = []
    for pt in sorted(line):
        if group:
            prev = group[-1]
            left = min(prev[2], pt[2])
            title = re.sub(r"\s+","",prev[3]).strip(":：") in ("图号","图纸编号","图纸号","工程编号","设计编号")
            span = 28 if title and "·图框" in section else 12
            if (pt[0]-prev[0] > span*left or max(prev[2],pt[2]) > 2.5*left or len(group)>=40):
                yield _row(group,section,hidden)
                group = []
        group.append(pt)
    if group:
        yield _row(group,section,hidden)


def _row(group, section, hidden):
    x, y = group[0][:2]
    loc = f"{section} X={x:.3f} Y={y:.3f}"
    values = [re.sub(r"\s+", " ", p[3]).strip() for p in group]
    cells = [[_column(i),v] for i,v in enumerate(values,1)] if len(values)>1 else []
    return dict(loc=loc, text=" | ".join(values), cells=cells, hidden=bool(hidden), section=section)


def _dxf(path):
    try:
        import ezdxf
    except ImportError:
        return [], [_notice("未读取 DXF，请在当前 Python 环境提供 ezdxf 1.4 或以上。")]
    if path.stat().st_size > 128*1024*1024:
        return [], [_notice("DXF 大于 128 MiB，未读取。请按图幅拆分或提供文字版 PDF。")]
    doc = ezdxf.readfile(path)
    layers = {layer.dxf.name.casefold():layer for layer in doc.layers}
    skipped = Counter()
    rows, notes, budget = [], [], [360000,60000]
    numbers = defaultdict(dict)
    for layout in doc.layouts:
        for row in _layout(layout,layers,budget,skipped):
            rows.append(row)
            if row["hidden"]:
                continue
            text = re.sub(r"\s+","",unicodedata.normalize("NFKC",row["text"]))
            m = re.search(r"(?:^|\|)(?:图号|图纸编号|图纸号|DRAWINGNO\.?)[|:]+([A-Za-z0-9._/-]{1,64})(?:\||$)", text, re.I)
            if m and re.search(r"\d",m[1]):
                numbers[m[1]].setdefault(row["section"], row["loc"])
        if min(budget)<=0:
            notes.append(_notice("已达到 36 万个对象或 6 万条文字上限，尚有未检查内容。"))
            break
    for num, sheets in numbers.items():
        if len(sheets)>1:
            notes.append(_notice(f"图号 {num} 出现在 {len(sheets)} 个图框或布局，需结合图名、分册和分站编号规则核对。",
                                 "；".join(list(sheets.values())[:4]),"风险"))
    if skipped:
        notes.append(_notice("未完全解析的项目："+"，".join(f"{k} {n} 处" for k,n in skipped.items())))
    if rows:
        frames = len({r["section"] for r in rows if "·图框" in r["section"]})
        notes.append(_notice(f"按文字位置识别 {frames} 个图框。同行与分框为几何推断，须按坐标回图核实。"
                             "未核算图形、尺寸和图例数量，未解析视口裁剪、外链或非打印状态。"))
    else:
        notes.append(_notice("未定位到可读取的文字或属性，请提供带文字的 DXF 或 PDF。"))
    return rows, notes


def _engine():
    # Only a local Autodesk installation or an explicit absolute path supplied by its owner.
    chosen = os.environ.get("OPENBOX_ACCORECONSOLE")
    if chosen:
        f = Path(chosen)
        if f.is_absolute() and f.name.lower()=="accoreconsole.exe" and f.is_file():
            return f
        return None
    base = os.environ.get("ProgramFiles")
    if base:
        root = Path(base)/"Autodesk"
        return next((f for f in sorted(root.glob("AutoCAD 20??/accoreconsole.exe"),reverse=True) if f.is_file()),None)
    return None


def extract(path:Path, convert:bool=False):
    """Read DXF, or optionally export a trusted DWG copy to a fresh local folder."""
    path = Path(path)
    try:
        if path.suffix.lower()==".dxf":
            return _dxf(path)
        if path.suffix.lower()!=".dwg" or not convert:
            return [], [_notice("未转换图纸。请提供 DXF 或文字版 PDF，或在授权后对可信 DWG 启用本地转换。")]
        app = _engine() if os.name=="nt" else None
        if not app:
            return [], [_notice("未发现 Windows AutoCAD Core Console，请先另存 DXF 或导出文字版 PDF。")]
        if path.stat().st_size > 96*1024*1024:
            return [], [_notice("DWG 大于 96 MiB，请拆分后提供 DXF 或文字版 PDF。")]
        with tempfile.TemporaryDirectory(prefix="design_review_",ignore_cleanup_errors=True) as folder:
            temp = Path(folder)
            copy, scr, out = temp/"source.dwg",temp/"extract.scr",temp/"result.dxf"
            shutil.copyfile(path,copy)
            scr.write_text("_.DXFOUT\nresult.dxf\n16\n",encoding="ascii")
            result = subprocess.run([str(app),"/i",str(copy),"/s",str(scr),"/l","en-US"],
                cwd=temp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=150, check=False)
            if result.returncode or not out.is_file() or out.is_symlink() or not out.stat().st_size:
                return [], [_notice("AutoCAD 未成功导出图纸副本，请手动另存 DXF 或文字版 PDF。")]
            rows, notes = _dxf(out)
            notes.insert(0,_notice("已用本机 AutoCAD Core Console 转换 DWG 副本，未复制外部参照。"))
            return rows,notes
    except subprocess.TimeoutExpired:
        return [], [_notice("DWG 副本转换超时，未读取。请手动导出 DXF 或文字版 PDF。")]
    except Exception as exc:
        return [], [_notice(f"图纸读取中断（{type(exc).__name__}），请检查文件格式并提供可读 DXF 或文字版 PDF。")]
