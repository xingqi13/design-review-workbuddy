"""Local review reports. Write extracted text as literal data only."""
import html, re, unicodedata
from collections import Counter
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.page import PageMargins

INK, DARK, TEAL, PALE, WHITE = "19344B", "123049", "076D68", "EFF6F7", "FFFFFF"
STYLES = {"优先核对": ("FFE3D9", "962E12"), "一般核对": ("FFF0C5", "79500C"),
          "底稿核对": ("E9EDF4", "455778")}
NAME = "设计交叉审查"
PAGE = 50000


def _safe(v, limit=16000):
    s = ILLEGAL_CHARACTERS_RE.sub(" ", str(v or ""))
    s = re.sub(r"[\ud800-\udfff\ufffe\uffff]", " ", s)
    return s if len(s) <= limit else s[:limit] + "…〔节选，详见原件〕"


def _md(v, limit=130):
    text = _safe(" ".join(str(v or "").split()), limit)
    return re.sub(r"([\\\[\]*_\x60~|!])", r"\\\1", html.escape(text, quote=False))


def _level(item):
    if item["a"].get("hidden") or (item.get("b") or {}).get("hidden"):
        return "底稿核对"
    return item["level"] if item["level"] in STYLES else "一般核对"


def _place(ref):
    if not ref:
        return ""
    return f"{ref['file']} · {ref['loc']}" + ("〔隐藏〕" if ref.get("hidden") else "")


def _visibility(row):
    return "隐藏" if row.get("hidden") else "常规"


def _styled(c, value, bg, fg=INK, size=10, bold=False, align="left"):
    if isinstance(value, int):
        c.value = value
    else:
        c.value = _safe(value)
        c.data_type = "s"
        if c.value.lstrip().startswith(("=", "+", "-", "@")):
            c.quotePrefix = True
    c.fill = PatternFill("solid", fgColor=bg)
    c.font = Font(name="微软雅黑", size=size, bold=bold, color=fg)
    c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)


def _base(book, name, widths, color=TEAL):
    s = book.create_sheet(name)
    s.sheet_properties.pageSetUpPr.fitToPage = True
    s.sheet_properties.tabColor = color
    s.sheet_view.showGridLines = False
    s.sheet_view.zoomScale = 90
    s.page_setup.orientation = "landscape"
    s.page_setup.paperSize = s.PAPERSIZE_A3 if sum(widths) > 165 else s.PAPERSIZE_A4
    s.page_setup.fitToWidth, s.page_setup.fitToHeight = 1, 0
    s.page_margins = PageMargins(left=.3, right=.3, top=.5, bottom=.5, header=.2, footer=.2)
    s.oddFooter.left.text = NAME + "  /  " + name
    s.oddFooter.right.text = "第 &P 页  共 &N 页"
    for j, width in enumerate(widths, 1):
        s.column_dimensions[get_column_letter(j)].width = width
    return s


def _cover(book, files, issues, facts, notes, levels):
    s = _base(book, "审查概览", [15]*8, DARK)
    s.freeze_panes = "A3"

    def label(i, start, end, value, bg, fg=INK, size=11, bold=False, mid=False, goto=None):
        s.merge_cells(start_row=i, end_row=i, start_column=start, end_column=end)
        c = s.cell(i, start)
        if goto:
            c.hyperlink = Hyperlink(ref=c.coordinate, location=f"'{goto}'!A1", display=str(value))
        _styled(c, value, bg, fg, size, bold, "center" if mid else "left")

    label(1, 1, 8, "  设计交叉审查    /    文件一致性与复核记录", DARK, WHITE, 17, True)
    label(2, 1, 8, "   文件、页码及单元格以本轮输入为准。请先检查读取范围，再逐项核对原文。", TEAL, WHITE)
    s.row_dimensions[1].height, s.row_dimensions[2].height = 42, 27
    for j, (title, count) in enumerate([("全部线索", len(issues))] + [(k, levels[k]) for k in STYLES]):
        start = 2*j+1
        bg, fg = STYLES.get(title, (PALE, TEAL))
        label(4, start, start+1, title, bg, fg, 11, True, True)
        label(5, start, start+1, count, bg, fg, 20, True, True)
    s.row_dimensions[4].height, s.row_dimensions[5].height = 25, 35
    n = sum(int(x["count"]) > 0 for x in files)
    cards = [
        ("文件范围", f"共 {len(files)} 份输入，{n} 份提取到记录。先核对文件版本、角色、读取状态及文件摘要。"),
        ("覆盖与局限", f"共 {len(notes)} 条读取或范围说明，独立于线索计数。无记录的文件和未识别的内容仍需人工核验。"),
        ("复核清单", "按优先级筛选，凭文件编号和位置回看证据。请在浅蓝色列填写复核状态、说明和复核人。"),
        ("提取底稿", f"共 {len(facts)} 条字段记录。按字段筛选，比较原值、统一量纲及适用口径，再判断差异是否成立。"),
    ]
    for i,(title, msg) in enumerate(cards, 7):
        label(i, 1, 2, title+"  →", TEAL, WHITE, 11, True, True, title)
        label(i, 3, 8, "  "+msg, PALE if i % 2 else "F8FAFB")
        s.row_dimensions[i].height = 41
    label(12, 1, 8, "  如何判读", DARK, WHITE, 11, True)
    s.row_dimensions[12].height = 25
    for i,v in enumerate([
        "线索数量只表示建议核查的条目数。涉及隐藏区域的线索归入底稿核对，先确认其是否参与本次出图或计算。",
        "先统一期次、单项、范围、单位及含税口径。金额或数量不同可能来自分项和汇总关系。请用原件判断。",
        "未检出差异不能证明成套文件完整或工程安全。本表不代替设计校审、算量复核、计价审定及签章。",
    ],13):
        label(i, 1, 8, "  "+v, PALE if i%2 else "F8FAFB")
        s.row_dimensions[i].height = 29
    s.print_area = "A1:H15"


def _height(v, width):
    lines = 0
    for chunk in str(v).split("\n"):
        n = sum(2 if unicodedata.east_asian_width(ch) in "WFA" else 1 for ch in chunk)
        lines += 1 + n // max(1, int(width*.86)-2)
        if lines >= 20:
            break
    return min(360, max(32, 18 * lines + 6))


def _table(book, name, titles, widths, rows, freeze="C2"):
    titles = titles.split()
    assert len(titles) == len(widths)
    review = name == "复核清单"
    page = 0
    records = iter(rows)
    values = next(records, None)
    while not page or values is not None:
        page += 1
        s = _base(book, name + (f"_{page}" if page > 1 else ""), widths, "B56032" if review else TEAL)
        s.print_title_rows = "1:1"
        s.freeze_panes = freeze
        s.row_dimensions[1].height = 29
        for j,v in enumerate(titles,1):
            _styled(s.cell(1,j), v, TEAL if j <= 3 else DARK, WHITE, 10, True, "center")
        i = 1
        while values is not None and i <= PAGE:
            i += 1
            bg = PALE if i % 2 else WHITE
            height = 34
            for j,(value,width) in enumerate(zip(values, widths),1):
                fill, color = (bg, TEAL if j == 1 else INK)
                if review and j == 2:
                    fill, color = STYLES[value]
                elif review and j >= 10:
                    fill = "E6F2FF" if i%2 else "F1F7FF"
                elif value == "隐藏":
                    fill, color = STYLES["底稿核对"]
                _styled(s.cell(i,j), value, fill, color, bold=j==1 or (review and j==2),
                        align="center" if j==1 or width < 16 else "left")
                height = max(height, _height(value, width))
            s.row_dimensions[i].height = height
            values = next(records, None)
        if review and i > 1:
            rule = DataValidation(type="list",formula1='"待核对,确认需改,口径不同,无需修改,待补依据,已复核修改"', allow_blank=True)
            s.add_data_validation(rule)
            rule.add(f"J2:J{i}")
        s.auto_filter.ref = f"A1:{get_column_letter(len(titles))}{i}"
        s.print_area = s.auto_filter.ref


def _review_rows(issues):
    for i,x in enumerate(issues,1):
        a,b = x["a"], x.get("b")
        yield [f"R{i:03d}",_level(x),x["kind"],x["title"],_place(a),a["text"],
               _place(b),b["text"] if b else "",x["action"],"待核对","",""]


def _summary(files, issues, facts, notes, levels):
    lines = ["# 设计交叉审查", "",
             f"本次纳入 {len(files)} 份文件，提取 {len(facts)} 条字段记录。共整理 **{len(issues)} 条复核线索**，"
             f"其中优先核对 {levels['优先核对']} 条、一般核对 {levels['一般核对']} 条、底稿核对 {levels['底稿核对']} 条。", "",
             f"覆盖与局限另列 {len(notes)} 条。隐藏内容单列为底稿线索，请核实是否参与正式输出。线索数不能作为已确认错误数。", "",
             "## 优先复核", ""]
    count = 0
    for level in STYLES:
        for i, item in enumerate(issues,1):
            if _level(item) != level:
                continue
            count += 1
            lines += [f"### R{i:03d} · {level} · {_md(item['title'])}", ""]
            for key in ("a","b"):
                ref = item.get(key)
                if ref:
                    lines.append(f"- **{_md(_place(ref))}**　{_md(ref['text'],165)}")
            lines += ["", "建议核查 " + _md(item["action"],180), ""]
            if count == 8:
                break
        if count == 8:
            break
    if not issues:
        lines += ["本轮未提取到可列示的差异线索。请先核实可读范围和缺件情况。", ""]
    if len(issues) > count:
        lines += [f"其余 {len(issues)-count} 条见工作簿「复核清单」，编号与原始顺序一致。", ""]
    lines += ["## 文件索引", ""]
    for f in files[:24]:
        lines.append(f"- **{_md(f['id'])}**　{_md(f['name'],180)}　·　{_md(f['role'])}　·　{_md(f['state'])}　·　{f['count']} 行")
    if len(files)>24:
        lines.append(f"- 另有 {len(files)-24} 份，详见工作簿「文件范围」。")
    if notes:
        lines += ["", "## 读取限制摘录", ""]
        for x in notes[:6]:
            lines.append(f"- {_md(_place(x))}　{_md(x['text'],160)}")
        if len(notes)>6:
            lines.append(f"- 完整 {len(notes)} 条见工作簿「覆盖与局限」。")
    lines += ["","## 人工复核", "",
              "请在 [设计交叉审查工作簿](./设计交叉审查.xlsx) 按编号填写复核状态、依据和复核人。比较前先统一期次、单项、单位、税费及统计范围。",
              "", "提取范围以实际读到的记录为限。未发现差异不能证明资料齐全或工程安全，结果不代替专业校审、计价审定或签章。"]
    return "\n".join(lines)+"\n"


def write(out: Path, files: list[dict], issues: list[dict], facts: list[dict], notes: list[dict], rows=()):
    out = Path(out)
    out.mkdir(parents=True,exist_ok=True)
    xlsx, md = out/(NAME+".xlsx"), out/(NAME+".md")
    for path in (xlsx, md):
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)
    levels = Counter(_level(x) for x in issues)
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = "开箱工场"
    book.properties.title = NAME
    _cover(book, files, issues, facts, notes, levels)
    _table(book, "复核清单", "编号 级别 类别 核对项 位置A 原文A 位置B 原文B 复核建议 复核状态 复核说明 复核人",
           [11,15,18,37,26,42,26,42,35,16,30,14], _review_rows(issues))
    _table(book, "提取底稿", "序号 文件 位置 字段 原值 归一值 适用口径 可见性 原文",
           [10,10,30,23,24,23,25,12,65],
           ([i,x["file"],x["loc"],x["field"],x["value"],x["norm"],x["scope"],_visibility(x),x["text"]]
            for i,x in enumerate(facts,1)))
    _table(book, "文件范围", "文件 角色 相对路径 读取状态 读取行数 SHA-256",
           [11,19,54,27,14,43],
           ([x["id"],x["role"],x["name"],x["state"],x["count"],x["sha256"]] for x in files),"B2")
    _table(book, "覆盖与局限", "序号 文件 类型 位置 可见性 记录",
           [10,11,16,30,12,74],
           ([i,x["file"],x["kind"],x["loc"],_visibility(x),x["text"]] for i,x in enumerate(notes,1)))
    drawings=[r for r in rows if r.get('role')=='图纸']
    if drawings:
        def drawing_text():
            for i,r in enumerate(drawings,1):
                mode='图签格核验' if r.get('title_check') else '全图 OCR' if r.get('drawing_ocr') else '图签 OCR' if r.get('ocr') else '原始提取'
                score=round(r['score'],3) if 'score' in r else ''
                yield [i,r['file'],r.get('section',''),mode,r['loc'],score,r['text']]
        _table(book,'图纸文字','序号 文件 页码或区域 来源 位置 识别分数 文字记录',
               [10,10,22,17,42,13,80],drawing_text(),'C2')
    expected = [(s.title,s.max_row,s.max_column) for s in book]
    summary = _summary(files, issues, facts, notes, levels)
    if drawings:
        n=sum(bool(r.get('drawing_ocr')) for r in drawings)
        summary+=f'\n## 图纸文字\n\n工作簿「图纸文字」共 {len(drawings)} 行，含全图 OCR {n} 块。图签格核验为补充证据。文本层与识别内容可能重合，不可直接叠加数量。按物理页及 X、Y 百分比定位，回看引线、设备新旧、图号和原单位。\n'
    with xlsx.open("xb") as stream:
        book.save(stream)
    book.close()
    with md.open("x",encoding="utf-8",newline="\n") as stream:
        stream.write(summary)
    with xlsx.open("rb") as stream:
        check = load_workbook(stream,read_only=True,data_only=False)
        try:
            if [(s.title,s.max_row,s.max_column) for s in check] != expected:
                raise ValueError("工作簿复开后结构或行数异常")
            if any(c.data_type == "f" for s in check for row in s for c in row):
                raise ValueError("工作簿存在未预期的可执行公式")
        finally:
            check.close()
    if md.read_text(encoding="utf-8") != summary:
        raise ValueError("报告复读失败")
