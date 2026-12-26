"""Turns the files students get into PDFs, so that every course has pages to remember.

Office documents are converted by Microsoft Office or LibreOffice when this computer has one of them, which keeps
their layout. Without them, the text, tables and pictures of the newer formats are taken out here.
"""

import base64
import csv
import html
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

from PySide6.QtCore import QMarginsF, QRectF, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QFont, QImage, QImageReader, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument

from words import t

WORD = (".docx", ".doc", ".odt", ".rtf", ".docm")
SLIDES = (".pptx", ".ppt", ".odp", ".ppsx", ".pptm")
SHEETS = (".xlsx", ".xls", ".ods", ".xlsm")
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")
TEXT = (".txt", ".md", ".markdown", ".csv", ".tsv", ".html", ".htm", ".log", ".tex", ".json", ".xml", ".yaml", ".yml")
CODE = (".py", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".js", ".ts", ".css", ".sql", ".r", ".m", ".go", ".rs",
        ".kt", ".swift", ".php", ".rb", ".sh", ".asm", ".vhd", ".v")
OTHER = (".epub", ".ipynb")
READABLE = (".pdf", *WORD, *SLIDES, *SHEETS, *OTHER, *IMAGES, *TEXT, *CODE)
BUILT_IN = (".docx", ".docm", ".pptx", ".ppsx", ".pptm", ".xlsx", ".xlsm")  # can be read without an office program
MOST_BYTES = 400_000_000  # unpacked, so that a broken or hostile file can't fill the memory
INDENT = 260  # one step to the right, in dots of the printed page, of which there are 1200 to an inch
WIDE = 600  # the widest picture on a page, in points of the layout
OFFICE_SECONDS = 150


class Unreadable(Exception):
    """Why a file can't be used, in words for the user."""


# ---------------------------------------------------------------- pages from text and pictures

class Pages:
    """Collects HTML or Markdown with pictures and writes it as a PDF."""

    def __init__(self, wide=False):
        self.document = QTextDocument()
        self.set_font("Segoe UI", 11)
        self.document.setDefaultStyleSheet("pre, code { font-family: Consolas; } td, th { padding: 4px; }")
        self.wide, self.pictures = wide, {}

    def set_font(self, name, size):
        self.document.setDefaultFont(QFont(name, size))

    def picture(self, data):
        """Stores a picture. Returns its name, or an empty string if it can't be read."""
        image = QImage.fromData(data)
        if image.isNull():
            return ""
        if image.width() > WIDE * 2:
            image = image.scaledToWidth(WIDE * 2, Qt.TransformationMode.SmoothTransformation)
        if image.height() > 1500:  # not taller than a page
            image = image.scaledToHeight(1500, Qt.TransformationMode.SmoothTransformation)
        image.setDevicePixelRatio(max(1, image.width() / WIDE, image.height() / 750))
        name = f"picture{len(self.pictures) + 1}"
        self.pictures[name] = image
        return name

    def tag(self, data):
        name = self.picture(data)
        return f'<img src="{name}">' if name else ""

    def write(self, target):
        text = self.document.toPlainText()
        if not text.strip():
            raise Unreadable(t("Nothing readable was found in this file."))
        font = self.document.defaultFont()
        if re.search("[\u0600-\u06ff]", text) and font.family() != "Consolas":
            # In Segoe UI, Arabic looks right but can't be searched or copied from the finished PDF.
            self.set_font("Arial", font.pointSize())
        for name, image in self.pictures.items():  # only now, because setting the text forgets them
            self.document.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), image)
        writer = pdf_writer(target, self.wide)
        self.document.print_(writer)
        del writer  # closes the file
        if re.search("[\u0600-\u06ff]", text) and not re.search("[\u06be\u06cc]", text):
            correct_letters(Path(target))


def correct_letters(target):
    """Makes Arabic in a PDF of ours searchable.

    Qt notes one letter for each shape, and for two shapes that Arabic shares with Persian and Urdu it notes the
    letter of those. That is put right in the tables that say which letter a shape stands for. The size stays the
    same, so nothing else in the file moves.
    """
    def table_of_letters(match):
        heh = re.sub(rb"(?i)<(06be|fba[a-d])>", b"<0647>", match[0])
        return re.sub(rb"(?i)<(06cc|fbf[c-f])>", b"<064a>", heh)
    data = target.read_bytes()
    target.write_bytes(re.sub(rb"(?s)begincmap.*?endcmap", table_of_letters, data))


def pdf_writer(target, wide=False):
    writer = QPdfWriter(str(target))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    if wide:
        writer.setPageOrientation(QPageLayout.Orientation.Landscape)
    writer.setCreator("Study Ledger")
    return writer


def from_images(sources, target):
    """One page for each picture, in the picture's own shape."""
    writer = painter = None
    try:
        for source in sources:
            reader = QImageReader(str(source))
            reader.setAutoTransform(True)  # photos from a phone are often stored on their side
            while True:
                image = reader.read()
                if image.isNull():
                    raise Unreadable(t("This picture could not be opened."))
                tall = image.height() / image.width()
                size = QPageSize(QRectF(0, 0, 595, min(595 * tall, 5000)).size(), QPageSize.Unit.Point, "",
                                 QPageSize.SizeMatchPolicy.ExactMatch)
                if writer is None:
                    writer = pdf_writer(target)
                writer.setPageSize(size)
                writer.setPageMargins(QMarginsF(0, 0, 0, 0))
                if painter is None:
                    painter = QPainter(writer)
                else:
                    writer.newPage()
                painter.drawImage(QRectF(0, 0, writer.width(), writer.height()), image)
                if source.suffix.lower() not in (".tif", ".tiff") or not reader.canRead():
                    break  # only scans have several pages; the moving parts of a GIF are not pages
    finally:  # closes the file, also when a picture is damaged
        if painter:
            painter.end()


def read_text(source):
    data = source.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("mbcs" if os.name == "nt" else "latin-1", "replace")


def table(rows):
    cells = "".join("<tr>" + "".join(f"<td>{html.escape(str(cell))}</td>" for cell in one) + "</tr>" for one in rows)
    return f'<table border="1" cellspacing="0">{cells}</table>' if cells else ""


def clean_html(text, pages, load):
    """The body of a web page, with its pictures from load(address) and without scripts and styles."""
    text = re.sub(r"(?is)<(script|style|head|svg)\b.*?</\1\s*>", "", text)
    text = re.sub(r"(?is)<\?xml.*?\?>|<!doctype.*?>|<link\b[^>]*>", "", text)

    def picture(match):
        source = re.search(r"""(?is)\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')""", match[0])
        try:
            data = load(html.unescape(source[1] or source[2] or "")) if source else None
        except (OSError, ValueError):  # not a usable address
            data = None
        return pages.tag(data) if data else ""
    return re.sub(r"(?is)<img\b[^>]*>", picture, text)


def inline_picture(address):
    match = re.match(r"(?is)data:image/[\w.+-]+;base64,(.*)", address)
    try:
        return base64.b64decode(match[1]) if match else None
    except ValueError:
        return None


def from_text(source, target):
    kind, text, pages = source.suffix.lower(), read_text(source), Pages()
    if kind in (".md", ".markdown"):
        pages.document.setMarkdown(text)
    elif kind in (".html", ".htm"):
        def load(address):
            if address.startswith("data:"):
                return inline_picture(address)
            if re.match(r"\s*[/\\]|[^/]*:", address):  # a website, a drive or another computer: never contacted
                return None
            found = (source.parent / unquote(address.split("?")[0])).resolve()
            beside = found.is_relative_to(source.parent.resolve())  # nothing from elsewhere on the computer
            return found.read_bytes() if beside and found.is_file() else None
        pages.document.setHtml(clean_html(text, pages, load))
    elif kind in (".csv", ".tsv"):
        csv.field_size_limit(MOST_BYTES)
        first = text[:4000]
        mark = "\t" if kind == ".tsv" else max(",;\t", key=first.count)
        pages.document.setHtml(table(csv.reader(io.StringIO(text), delimiter=mark)))
    else:
        if kind in CODE:
            pages.set_font("Consolas", 10)
        pages.document.setPlainText(text)
    pages.write(target)


def from_notebook(source, target):
    pages, parts = Pages(), []
    try:
        cells = json.loads(read_text(source))["cells"]
        for cell in cells:
            text = "".join(cell.get("source", ""))
            if cell.get("cell_type") != "code":
                parts.append(text)
                continue
            parts.append(f"````\n{text}\n````")
            for output in cell.get("outputs", []):
                data = output.get("data", {})
                name = pages.picture(base64.b64decode("".join(data["image/png"]))) if "image/png" in data else ""
                words = "".join(output.get("text", "") or data.get("text/plain", ""))
                parts.append(f"![picture]({name})" if name else f"````\n{words}\n````" if words.strip() else "")
    except (ValueError, KeyError, TypeError, AttributeError) as problem:
        raise Unreadable(t("This notebook could not be read.")) from problem
    pages.document.setMarkdown("\n\n".join(parts))
    pages.write(target)


# ---------------------------------------------------------------- formats that are a ZIP of XML

class Package(zipfile.ZipFile):
    def __init__(self, source):
        try:
            super().__init__(source)
        except (zipfile.BadZipFile, OSError) as problem:
            raise Unreadable(t("This file is damaged or protected with a password.")) from problem
        if sum(one.file_size for one in self.infolist()) > MOST_BYTES:
            self.close()
            raise Unreadable(t("This file is too large."))

    def xml(self, name):
        try:
            root = ElementTree.fromstring(self.read(name))
        except (KeyError, ElementTree.ParseError, RuntimeError, zipfile.BadZipFile) as problem:
            raise Unreadable(t("This file is damaged or protected with a password.")) from problem
        for one in root.iter():  # names without their long prefixes are enough here
            if isinstance(one.tag, str):
                one.tag = one.tag.rpartition("}")[2]
            for key in [key for key in one.attrib if key.startswith("{")]:
                kind, _, short = key[1:].partition("}")
                one.attrib["r:" + short if kind.endswith("/relationships") else short] = one.attrib.pop(key)
        return root

    def links(self, name):
        """{relation id: file inside the package}"""
        folder, file = posixpath.split(name)
        where = f"{folder}/_rels/{file}.rels"
        if where not in self.namelist():
            return {}
        return {one.get("Id"): posixpath.normpath(posixpath.join(folder, one.get("Target", "")))
                if not one.get("Target", "").startswith("/") else one.get("Target")[1:]
                for one in self.xml(where) if one.get("TargetMode") != "External"}

    def data(self, name):
        try:
            return self.read(name)
        except (KeyError, RuntimeError, zipfile.BadZipFile):
            return None


def on(properties, name):
    """Whether a switch such as bold is on in these properties."""
    found = properties.find(name) if properties is not None else None
    return found is not None and found.get("val", "1") not in ("0", "false", "none")


def from_epub(source, target):
    pages, parts = Pages(), []
    with Package(source) as book:
        root = next((one.get("full-path") for one in book.xml("META-INF/container.xml").iter("rootfile")), "")
        content, folder = book.xml(root), posixpath.dirname(root)
        files = {one.get("id"): posixpath.normpath(posixpath.join(folder, unquote(one.get("href", ""))))
                 for one in content.iter("item")}
        chapters = [files.get(one.get("idref")) for one in content.iter("itemref")]
        locked = book.data("META-INF/encryption.xml") or b""
        if any(name and name.encode() in locked for name in chapters):
            raise Unreadable(t("This e-book is protected against copying, so it can't be opened here."))
        for name in chapters:
            data = book.data(name) if name else None
            if data is None:
                continue

            def load(address, name=name):
                if address.startswith("data:"):
                    return inline_picture(address)
                return book.data(posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(address))))
            words = clean_html(data.decode("utf-8", "replace"), pages, load)
            words = re.sub(r"(?is)</?(html|body)\b[^>]*>", "", words)
            if re.sub(r"(?s)<(?!img)[^>]*>|\s", "", words):
                parts.append(f'<p style="page-break-before: always; font-size: 1px"></p>{words}' if parts else words)
    if not parts:
        raise Unreadable(t("Nothing readable was found in this file."))
    pages.document.setHtml("".join(parts))
    pages.write(target)


def from_docx(source, target):
    pages = Pages()
    with Package(source) as file:
        main = "word/document.xml"
        links, styles = file.links(main), {}
        if "word/styles.xml" in file.namelist():
            for style in file.xml("word/styles.xml").iter("style"):
                name = style.find("name")
                styles[style.get("styleId")] = (name.get("val", "") if name is not None else "").lower()

        def run(one):
            text = ""
            for part in one:
                if part.tag == "t":
                    text += html.escape(part.text or "")
                elif part.tag == "tab":
                    text += "&nbsp;&nbsp;&nbsp;&nbsp;"
                elif part.tag == "br":
                    text += "<br>"
                elif part.tag in ("drawing", "pict", "object", "AlternateContent"):
                    for picture in (*part.iter("blip"), *part.iter("imagedata")):
                        data = file.data(links.get(picture.get("r:embed") or picture.get("r:id"), ""))
                        text += pages.tag(data) if data else ""
            style = one.find("rPr")
            for name, mark in (("b", "b"), ("i", "i"), ("u", "u")):
                if text and on(style, name):
                    text = f"<{mark}>{text}</{mark}>"
            return text

        def inside(one):
            text = ""
            for part in one:
                if part.tag == "r":
                    text += run(part)
                elif part.tag in ("oMath", "oMathPara"):
                    text += html.escape("".join(word.text or "" for word in part.iter("t")))
                elif part.tag in ("hyperlink", "ins", "smartTag", "sdt", "sdtContent", "fldSimple"):
                    text += inside(part)
            return text

        def blocks(parent):
            text = ""
            for one in parent:
                if one.tag == "p":
                    look, words = one.find("pPr"), inside(one)
                    style = look.find("pStyle") if look is not None else None
                    name = styles.get(style.get("val"), "") if style is not None else ""
                    level = 1 if name == "title" else int(name[-1]) if re.fullmatch(r"heading [1-6]", name) else 0
                    side = ' dir="rtl"' if on(look, "bidi") else ""
                    listed = look.find("numPr") if look is not None else None
                    if listed is not None and not level:
                        depth = listed.find("ilvl")
                        deep = int(depth.get("val", 0)) if depth is not None else 0
                        text += f'<p{side} style="margin-left: {INDENT * (deep + 1)}px">• {words}</p>'
                    else:
                        text += f"<h{level}{side}>{words}</h{level}>" if level else f"<p{side}>{words}</p>"
                elif one.tag == "tbl":
                    lines = "".join("<tr>" + "".join(f"<td>{blocks(cell)}</td>" for cell in line.iter("tc")) + "</tr>"
                                    for line in one.findall("tr"))
                    text += f'<table border="1" cellspacing="0">{lines}</table>'
                elif one.tag in ("sdt", "sdtContent"):
                    text += blocks(one)
            return text
        pages.document.setHtml(blocks(file.xml(main).find("body")))
    pages.write(target)


def from_pptx(source, target):
    pages, slides = Pages(wide=True), []
    with Package(source) as file:
        main = "ppt/presentation.xml"
        links = file.links(main)
        for number in file.xml(main).iter("sldId"):
            name = links.get(number.get("r:id"), "")
            slide, inner, text = file.xml(name), file.links(name), ""
            for shape in slide.iter():
                if shape.tag == "sp":
                    place = next(shape.iter("ph"), None)
                    title = place is not None and place.get("type") in ("title", "ctrTitle")
                    for line in shape.iter("p"):
                        words = html.escape("".join(word.text or "" for word in line.iter("t")))
                        deep = line.find("pPr").get("lvl", "0") if line.find("pPr") is not None else "0"
                        if words.strip():
                            text += (f"<h1>{words}</h1>" if title else
                                     f'<p style="margin-left: {INDENT * int(deep)}px; font-size: 15pt">{words}</p>')
                elif shape.tag == "tbl":
                    text += table([" ".join(word.text or "" for word in cell.iter("t")) for cell in line.iter("tc")]
                                  for line in shape.iter("tr"))
                elif shape.tag == "pic":
                    blip = next(shape.iter("blip"), None)
                    data = file.data(inner.get(blip.get("r:embed"), "")) if blip is not None else None
                    text += f"<p>{pages.tag(data)}</p>" if data else ""
            slides.append(text or "<p>&nbsp;</p>")
    if not slides:
        raise Unreadable(t("Nothing readable was found in this file."))
    pages.document.setHtml('<p style="page-break-before: always; font-size: 1px"></p>'.join(slides))
    pages.write(target)


def from_xlsx(source, target):
    pages, parts = Pages(wide=True), []
    with Package(source) as file:
        words, dates = [], set()
        if "xl/sharedStrings.xml" in file.namelist():
            words = ["".join(part.text or "" for part in one.iter("t"))
                     for one in file.xml("xl/sharedStrings.xml").findall("si")]
        if "xl/styles.xml" in file.namelist():
            styles = file.xml("xl/styles.xml")
            own = {one.get("numFmtId") for one in styles.iter("numFmt")
                   if re.search(r"[dy]", re.sub(r'"[^"]*"|\[[^]]*\]', "", one.get("formatCode", "").lower()))}
            cells = styles.find("cellXfs")
            dates = {str(number) for number, one in enumerate(cells if cells is not None else ())
                     if one.get("numFmtId") in own or one.get("numFmtId") in ("14", "15", "16", "17", "22")}

        def value(cell):
            if cell.get("t") == "inlineStr":
                return "".join(part.text or "" for part in cell.iter("t"))
            found = cell.find("v")
            text = found.text or "" if found is not None else ""
            try:
                if cell.get("t") == "s":
                    return words[int(text)]
                if text and cell.get("s") in dates:
                    return str((datetime(1899, 12, 30) + timedelta(float(text))).date())
                return f"{float(text):.10g}" if text and cell.get("t", "n") == "n" else text
            except (ValueError, IndexError, OverflowError):
                return text

        def spot(cell):
            number = 0
            for letter in re.match(r"[A-Z]*", cell.get("r", ""))[0]:
                number = number * 26 + ord(letter) - 64
            return number
        links = file.links("xl/workbook.xml")
        for sheet in file.xml("xl/workbook.xml").iter("sheet"):
            rows = []
            for line in file.xml(links.get(sheet.get("r:id"), "")).iter("row"):
                cells = []
                for cell in line.findall("c"):
                    cells += [""] * (min(spot(cell), 200) - 1 - len(cells)) + [value(cell)]
                if any(cells):
                    rows.append(cells)
            if rows:
                most = max(map(len, rows))
                parts.append(f"<h2>{html.escape(sheet.get('name', ''))}</h2>"
                             + table(one + [""] * (most - len(one)) for one in rows))
    if not parts:
        raise Unreadable(t("Nothing readable was found in this file."))
    pages.document.setHtml("".join(parts))
    pages.write(target)


# ---------------------------------------------------------------- office programs

# Macros are switched off, and a program that already had something open is left running. The dummy passwords make
# a protected file fail at once instead of asking in a window nobody can see.
OFFICE = {
    "Word": """
$a = New-Object -ComObject Word.Application; $a.Visible = $false; $a.DisplayAlerts = 0; $a.AutomationSecurity = 3
try { $d = $a.Documents.Open($env:SL_FROM, $false, $true, $false, 'x', 'x')
$d.ExportAsFixedFormat($env:SL_TO, 17, $false, 0, 0, 1, 1, 0, $true, $true, 1); $d.Close(0) }
finally { if ($a.Documents.Count -eq 0) { $a.Quit() } }""",
    "PowerPoint": """
$a = New-Object -ComObject PowerPoint.Application; $a.AutomationSecurity = 3; $a.DisplayAlerts = 1
try { $d = $a.Presentations.Open($env:SL_FROM, -1, 0, 0); $d.SaveAs($env:SL_TO, 32); $d.Close() }
finally { if ($a.Presentations.Count -eq 0) { $a.Quit() } }""",
    "Excel": """
$a = New-Object -ComObject Excel.Application; $a.Visible = $false; $a.DisplayAlerts = $false; $a.AutomationSecurity = 3
try { $d = $a.Workbooks.Open($env:SL_FROM, 0, $true, 5, 'x', 'x')
$d.ExportAsFixedFormat(0, $env:SL_TO); $d.Close($false) }
finally { if ($a.Workbooks.Count -eq 0) { $a.Quit() } }""",
}


def office_program(kind):
    """The installed Microsoft program for this kind of file, if there is one."""
    name = "Word" if kind in WORD else "PowerPoint" if kind in SLIDES else "Excel"
    if os.name != "nt":
        return ""
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, name + ".Application"))
        return name
    except OSError:
        return ""


def libre_office():
    places = [Path(os.environ.get(name, "")) / "LibreOffice/program/soffice.exe"
              for name in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(name)]
    return shutil.which("soffice") or next((str(one) for one in places if one.is_file()), "")


def in_order(paths):
    """Sorted the way people number things: page 2 before page 10."""
    return sorted(paths, key=lambda path: [(0, int(part), "") if part.isdigit() else (1, 0, part.lower())
                                           for part in re.split(r"([0-9]+)", str(path)) if part])


class Converter(QThread):
    """Makes a PDF at `target` in the background, then says what went wrong, or nothing."""

    done = Signal(str)

    def __init__(self, sources, target, parent=None):
        super().__init__(parent)
        self.sources, self.target = [Path(one) for one in sources], Path(target)
        self.stopped = threading.Event()
        self.process = None

    unfinished = set()  # cancelled ones that are still busy

    def cancel(self):
        """Stops without waiting. What it was making is removed as soon as it lets go of it."""
        self.setParent(None)
        self.unfinished.add(self)
        self.finished.connect(self._clean_up)
        if self.isFinished():
            self._clean_up()
        self.stopped.set()
        process = self.process
        if process and process.poll() is None:
            process.kill()

    def _clean_up(self):
        self.wait()
        self.target.unlink(missing_ok=True)
        self.unfinished.discard(self)

    def run(self):
        trouble = ""
        try:
            self.convert()
            if not self.target.is_file() or not self.target.stat().st_size:
                trouble = t("This file could not be converted.")
        except Unreadable as problem:
            trouble = str(problem)
        except Exception:  # a damaged file can fail in any way; the app must go on
            trouble = t("This file could not be converted.")
        self.done.emit(trouble)

    def convert(self):
        source = self.sources[0]
        kind = source.suffix.lower()
        if kind in IMAGES:
            from_images(self.sources, self.target)
        elif kind == ".epub":
            from_epub(source, self.target)
        elif kind == ".ipynb":
            from_notebook(source, self.target)
        elif kind in (*WORD, *SLIDES, *SHEETS):
            self._office(source, kind)
        else:
            from_text(source, self.target)

    def _office(self, source, kind):
        if kind in BUILT_IN:
            Package(source).close()  # protected files stop here
        if self._with_program(source, kind) or self.stopped.is_set():
            return
        if kind not in BUILT_IN and (office_program(kind) or libre_office()):
            raise Unreadable(t("This file is damaged or protected with a password."))
        if kind not in BUILT_IN:
            raise Unreadable(t("This older format needs Microsoft Office or LibreOffice on this computer. "
                             "You can also save it as a PDF first."))
        (from_docx if kind in WORD else from_pptx if kind in SLIDES else from_xlsx)(source, self.target)

    def _with_program(self, source, kind):
        """Let an installed office program convert a copy. Returns whether that worked."""
        with tempfile.TemporaryDirectory(prefix="study-ledger-", ignore_cleanup_errors=True) as folder:
            copy, made = Path(folder) / f"material{kind}", Path(folder) / "material.pdf"
            shutil.copyfile(source, copy)
            name, libre = office_program(kind), libre_office()
            if name:
                self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                           "$ErrorActionPreference = 'Stop'" + OFFICE[name]], copy, made)
            if not made.is_file() and libre and not self.stopped.is_set():
                self._run([libre, f"-env:UserInstallation={(Path(folder) / 'profile').as_uri()}", "--headless",
                           "--convert-to", "pdf", "--outdir", folder, str(copy)], copy, made)
            if not made.is_file() or self.stopped.is_set():
                return False
            shutil.move(made, self.target)
            return True

    def _run(self, command, copy, made):
        try:
            self.process = subprocess.Popen(
                command, env=os.environ | {"SL_FROM": str(copy), "SL_TO": str(made)}, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.process.wait(OFFICE_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
        except OSError:
            pass
