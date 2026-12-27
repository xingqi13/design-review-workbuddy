"""Read-only design evidence extraction. No workbook calculation, OLE activation or OCR."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import posixpath
import re
from tempfile import TemporaryDirectory
import zipfile
from xml.etree import ElementTree as ET

from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl.utils.datetime import from_excel, MAC_EPOCH, WINDOWS_EPOCH

MB = 1024 * 1024


class _Limit(Exception):
    pass


class _Evidence:
    def __init__(self):
        self.rows, self.notices = [], []
        self.length = 0

    def notice(self, loc, text, hidden=False, kind="覆盖"):
        self.notices.append(dict(kind=kind, loc=loc, text=text, hidden=bool(hidden)))

    def add(self, section, loc, text="", cells=None, hidden=False, raw=None):
        cells = cells or []
        if cells:
            text = " | ".join(v for _, v in cells)
        text = text.strip()
        if not text:
            return
        self.length += len(text)
        if len(self.rows) >= 100000 or self.length > 12000000 or len(text) > 64000:
            raise _Limit("单行或累计提取量超过限制，后续内容未提取，请拆分文件复核。")
        self.rows.append(dict(section=section, loc=loc, text=text, cells=cells, hidden=bool(hidden), raw=raw or {}))


def _xml(z, name):
    # Never unpack ZIP paths onto disk or expand external entities.
    blob = z.read(name)
    if b"<!DOCTYPE" in blob or b"<!ENTITY" in blob or b"\x00" in blob:
        raise _Limit("XML 含 DTD、实体或不支持的编码，未继续读取。")
    root = ET.fromstring(blob)
    for item in root.iter():
        item.tag = item.tag.rsplit("}", 1)[-1]
        item.attrib = {k.rsplit("}", 1)[-1]: v for k, v in item.attrib.items()}
    return root


def _truth(v):
    return v in ("true", "1", "on")


def _word(z, out):
    parts = [("正文", "word/document.xml")]
    for f in sorted(z.namelist()):
        m = re.fullmatch(r"word/(header|footer)(\d*)\.xml", f)
        if m:
            label = "页眉" if m[1] == "header" else "页脚"
            parts.append((label + m[2], f))
    count = Counter()

    def render(node):
        if node.tag in ("del", "moveFrom", "instrText"):
            return ""
        if node.tag == "r" and node.find("rPr/vanish") is not None:
            count["隐藏文字"] += 1
            return ""
        if node.tag == "AlternateContent":
            return render(node[0]) if len(node) else ""
        if node.tag == "t":
            return node.text or ""
        if node.tag in ("tab", "br", "cr"):
            return " "
        return "".join(render(ch) for ch in node)

    def visit(node):
        if node.tag in ("del", "moveFrom"):
            return
        if node.tag == "p":
            count["段"] += 1
            loc = f"{part}段{count['段']}"
            for j, line in enumerate(render(node).splitlines(), 1):
                out.add(part, loc if j == 1 else f"{loc}·行{j}", line)
        elif node.tag == "tbl":
            count["表"] += 1
            key = f"{part}表{count['表']}"
            for i, tr in enumerate(node.findall("tr"), 1):
                col, cells = 1, []
                before = tr.find("trPr/gridBefore")
                if before is not None:
                    col += int(before.get("val", "0"))
                for tc in tr.findall("tc"):
                    text = " ".join(render(p).strip() for p in tc.iter("p")).strip()
                    if text:
                        cells.append([get_column_letter(col), text])
                    span = tc.find("tcPr/gridSpan")
                    col += max(1, int(span.get("val", "1"))) if span is not None else 1
                out.add(key, f"{key}行{i}", cells=cells)
        elif node.tag == "AlternateContent":
            if len(node):
                visit(node[0])
        else:
            for child in node:
                visit(child)

    for part, f in parts:
        count.clear()
        root = _xml(z, f)
        visit(root)
        if count["隐藏文字"]:
            out.notice(part, "存在隐藏文字，未计入可见段落。", True)
        if root.find(".//tbl//tbl") is not None:
            out.notice(part, "存在嵌套表格，按外表行合并文本，需核对原表列位。")
        if root.find(".//drawing") is not None or root.find(".//pict") is not None:
            out.notice(part, "存在图形或插图，未执行图像识别。")
        if root.find(".//altChunk") is not None:
            out.notice(part, "嵌入的外部文档片段未解析。")


def _legacy(path, out):
    if os.name != "nt":
        out.notice("文件", "旧 DOC 需要 Windows Word，请先另存为 DOCX。")
        return
    import pythoncom
    from win32com.client import dynamic, VARIANT
    data = path.read_bytes()
    if not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        out.notice("文件", "旧 DOC 不是标准复合文档，请另存为 DOCX。")
        return
    # Reject active fields that may fetch content even under restricted Office settings.
    for encoding in ("latin1", "utf-16le"):
        if re.search(r"\b(?:DDEAUTO|DDE|INCLUDEPICTURE|INCLUDETEXT|LINK\s+Excel)\b",
                     data.decode(encoding, "ignore"), re.I):
            out.notice("文件", "含潜在外部动态域，未调用 Word。请提供已静态化的 DOCX 或 PDF。")
            return
    with TemporaryDirectory(prefix="review_word_") as wd:
        original, converted = Path(wd) / "source.doc", Path(wd) / "copy.docx"
        original.write_bytes(data)
        pythoncom.CoInitialize()
        app = doc = prior = None
        try:
            # Late-bound IDispatch avoids using or editing the user's generated COM wrappers.
            app = dynamic.Dispatch(pythoncom.CoCreateInstance(
                "Word.Application", None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch))
            app.Visible = False
            app.DisplayAlerts = 0
            app.AutomationSecurity = 3
            prior = app.Options.UpdateLinksAtOpen
            app.Options.UpdateLinksAtOpen = False
            # Generated Open() wrappers may also re-enter the cache for the return value.
            docs = app.Documents._oleobj_
            missing = VARIANT(pythoncom.VT_ERROR, -2147352572)  # DISP_E_PARAMNOTFOUND
            raw = docs.Invoke(docs.GetIDsOfNames("Open"), 0, pythoncom.DISPATCH_METHOD, True,
                              str(original), False, True, False, "", "", False, "", "",
                              missing, missing, False, False, missing, True)
            doc = dynamic.Dispatch(raw)
            raw = docs = None
            doc.SaveAs2(str(converted), FileFormat=12, AddToRecentFiles=False)
        finally:
            try:
                if doc is not None:
                    doc.Close(0)
                if prior is not None:
                    app.Options.UpdateLinksAtOpen = prior
            finally:
                try:
                    if app is not None:
                        app.Quit(0)
                finally:
                    doc = app = None
                    pythoncom.CoUninitialize()
        _archive(converted, out)
        out.notice("文件", "旧 DOC 已经 Word 只读打开副本并转换。定位为转换后段表序号，非原页码。")


def _rich(el):
    if el is None:
        return ""
    return "".join(n.text or "" for n in el.findall("t") + el.findall("r/t"))


def _number(value, fmt, epoch):
    if not value or fmt == "General":
        return value
    try:
        if is_date_format(fmt):
            return from_excel(float(value), epoch=epoch).isoformat().removesuffix("T00:00:00")
        if "%" in re.sub(r'"[^"]*"|\\.', "", fmt.split(";")[0]):
            return format((Decimal(value) * 100).normalize(), "f") + "%"
        if re.fullmatch("0{2,40}", fmt) and value.isdecimal():
            return value.zfill(len(fmt))
    except (ValueError, OverflowError, InvalidOperation):
        pass
    return value


def _spreadsheet(z, out):
    book = _xml(z, "xl/workbook.xml")
    rels = {r.get("Id"): posixpath.normpath(posixpath.join("xl", r.get("Target", ""))).lstrip("/")
            for r in _xml(z, "xl/_rels/workbook.xml.rels") if r.get("TargetMode") != "External"}
    strings = [_rich(s) for s in _xml(z, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
    props = book.find("workbookPr")
    epoch = MAC_EPOCH if props is not None and _truth(props.get("date1904")) else WINDOWS_EPOCH
    formats = ["General"]
    if "xl/styles.xml" in z.namelist():
        styles = _xml(z, "xl/styles.xml")
        codes = {**BUILTIN_FORMATS, **{int(x.get("numFmtId")): x.get("formatCode", "")
                                     for x in styles.findall("numFmts/numFmt")}}
        formats = [codes.get(int(x.get("numFmtId", 0)), "General") for x in styles.findall("cellXfs/xf")] or formats
    if book.find("externalReferences/externalReference") is not None:
        out.notice("工作簿", "存在工作簿外部链接记录，未联网更新，可能含历史残留。", kind="风险")
    names = [x for x in book.findall("definedNames/definedName") if "#REF!" in (x.text or "").upper()]
    if names:
        out.notice("工作簿", f"定义名称含断引用 #REF! 共 {len(names)} 项，请复核名称管理器。", kind="风险")
    if "xl/vbaProject.bin" in z.namelist():
        out.notice("工作簿", "未运行或审查宏。")
    for sh in book.findall("sheets/sheet"):
        key, hidden = sh.get("name"), sh.get("state", "visible") != "visible"
        name = rels.get(sh.get("id"), "")
        if not name.startswith("xl/worksheets/") or name not in z.namelist():
            out.notice(key, "工作表关系缺失或不是普通工作表，未读取。", hidden)
            continue
        if hidden:
            out.notice(key, "已读取隐藏表，相关内容需与正式打印范围分开核实。", True)
        tree = _xml(z, name)
        cols = set()
        for c in tree.findall("cols/col"):
            if _truth(c.get("hidden")) or c.get("width") in ("0", "0.0"):
                cols.update(range(int(c.get("min")), min(16384, int(c.get("max"))) + 1))
        counts = Counter()
        examples = {}
        formulas = hidden_rows = 0
        rownum = 0
        for row in tree.findall("sheetData/row"):
            rownum = int(row.get("r", rownum + 1))
            row_hidden = _truth(row.get("hidden")) or row.get("ht") in ("0", "0.0")
            hidden_rows += int(row_hidden)
            blocks = {False: [], True: []}
            raw = {False: {}, True: {}}
            col = 0
            for cell in row.findall("c"):
                ref = cell.get("r", "")
                label = ref.rstrip("0123456789") if ref else get_column_letter(col + 1)
                col = column_index_from_string(label)
                ref = ref or f"{label}{rownum}"
                hide = hidden or row_hidden or col in cols
                def mark(text):
                    category = (text, hide)
                    counts[category] += 1
                    if counts[category] <= 5:
                        examples.setdefault(category, []).append(ref)
                v = cell.findtext("v") or ""
                typ = cell.get("t", "n")
                formula = cell.find("f")
                if typ == "n" or formula is not None:
                    raw[hide][label] = (v, formula.text if formula is not None else None)
                if formula is not None:
                    formulas += 1
                    expr = re.sub(r'"(?:[^"]|"")*"', "", formula.text or "")
                    if "#REF!" in expr.upper():
                        mark("公式含断引用 #REF!")
                    if re.search(r"\[[^\]]{1,256}\][^!]{0,128}!", expr):
                        mark("公式引用外部工作簿")
                    if not v and not (typ == "str" and cell.find("v") is not None):
                        mark("公式缓存缺失")
                        continue
                if typ == "e":
                    mark(("公式缓存错误 " if formula is not None else "错误常量 ") + v[:24])
                    continue
                if typ == "s":
                    v = strings[int(v)]
                elif typ == "inlineStr":
                    v = _rich(cell.find("is"))
                elif typ == "b":
                    v = "TRUE" if v == "1" else "FALSE"
                elif typ == "n":
                    fmt = int(cell.get("s", 0))
                    v = _number(v, formats[fmt] if fmt < len(formats) else "General", epoch)
                if v.strip():
                    blocks[hide].append([label, v.strip()])
            for hide, cells in blocks.items():
                if cells:
                    addr = f"{cells[0][0]}{rownum}"
                    if len(cells) > 1:
                        addr += f":{cells[-1][0]}{rownum}"
                    out.add(key, f"{key}!{addr}", cells=cells, hidden=hide, raw=raw[hide])
        if hidden_rows or cols:
            out.notice(key, f"含 {hidden_rows} 个隐藏行、{len(cols)} 个隐藏列，已分开读取。", True)
        if formulas:
            out.notice(key, f"含 {formulas} 个公式，读取缓存值，仅对支持的计费表达式独立复算，未运行工作簿。", hidden)
        for (label, hide), n in counts.items():
            refs = examples[label, hide]
            out.notice(f"{key}!{','.join(refs)}", f"{label}，共 {n} 处。"
                       + ("未填作零，需在原软件中复算副本。" if label == "公式缓存缺失" else ""),
                       hide, "覆盖" if label == "公式缓存缺失" else "风险")


def _archive(path, out):
    with zipfile.ZipFile(path) as z:
        items = z.infolist()
        if len(items) > 8000 or sum(x.file_size for x in items) > 160 * MB or any(
                i.file_size > 32 * MB and i.filename.endswith((".xml", ".rels")) for i in items):
            raise _Limit("压缩包成员数量或解压规模超限，请分拆文档。")
        if path.suffix.lower() == ".docx":
            _word(z, out)
        else:
            _spreadsheet(z, out)


def _pdf(path, out):
    try:
        from pypdf import PdfReader
    except ImportError:
        try:
            import pymupdf
        except ImportError:
            import fitz as pymupdf
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                out.notice("文件", "PDF 有密码，未读取。")
                return
            _pages(len(doc), lambda i: doc[i].get_text("text", sort=True), out)
    else:
        with path.open("rb") as f:
            doc = PdfReader(f)
            if doc.is_encrypted and not doc.decrypt(""):
                out.notice("文件", "PDF 有密码，未读取。")
                return
            _pages(len(doc.pages), lambda i: doc.pages[i].extract_text(), out)


def _pages(n, get_page, out):
    limit = min(n, 1500)
    blank, failed = [], []
    for i in range(limit):
        key = f"物理页{i+1}"
        try:
            page = get_page(i) or ""
        except Exception:
            failed.append(i + 1)
            continue
        if len(re.sub(r"\s", "", page)) < 10:
            blank.append(i + 1)
        for j, line in enumerate(page.splitlines(), 1):
            out.add(key, f"{key}·行{j}", line)
    for pages, detail in ((blank, "可提取文字少于 10 个字符，可能为空白或图像页"),
                          (failed, "提取失败")):
        if pages:
            examples = ",".join(map(str, pages[:15]))
            out.notice("物理页" + examples, f"{len(pages)} 页{detail}，位置最多列出 15 页，请核对渲染图。")
    out.notice("文件", f"PDF 共 {n} 页。按物理页提取文本层。图签 OCR 覆盖另列，图形、印章和表格列位需人工核验。")
    if limit < n:
        out.notice("文件", f"仅处理前 {limit} 页，后续页未读取。")


def _plain(path, out):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    for i, line in enumerate(text.splitlines(), 1):
        if "|" in line and line.count("|") >= 2:
            fields = line.strip().strip("|").split("|")
            if all(re.fullmatch(r"\s*:?-{2,}:?\s*", v) for v in fields):
                continue
            if len(fields) <= 256:
                out.add("正文", f"行{i}", cells=[[get_column_letter(k), v.strip()]
                                               for k, v in enumerate(fields, 1) if v.strip()])
                continue
        out.add("正文", f"行{i}", line)


def extract(path: Path, office: bool = False) -> tuple[list[dict], list[dict]]:
    """Return saved document contents and explicit extraction/quality limitations."""
    path = Path(path)
    ext = path.suffix.lower()
    out = _Evidence()
    try:
        if path.stat().st_size > (12 if ext in (".md", ".txt") else 96) * MB:
            raise _Limit("文件大小超限，请分拆后检查。")
        if ext in (".docx", ".xlsx", ".xlsm"):
            _archive(path, out)
        elif ext == ".doc":
            if office:
                _legacy(path, out)
            else:
                out.notice("文件", "未启用 --office，旧 DOC 未读。请提供 DOCX 或 PDF。")
        elif ext == ".pdf":
            _pdf(path, out)
        elif ext in (".txt", ".md"):
            _plain(path, out)
        else:
            out.notice("文件", "不支持此格式，未读取。")
    except _Limit as e:
        out.notice("文件", str(e))
    except ImportError as e:
        out.notice("文件", f"缺少所需组件 {e.name or ''}，未完整读取。")
    except Exception as e:
        out.notice("文件", f"未完整读取（{type(e).__name__}），请核对格式、文件完整性和密码保护。")
    if not out.rows and not out.notices:
        out.notice("文件", "未提取到非空文字。")
    return out.rows, out.notices
