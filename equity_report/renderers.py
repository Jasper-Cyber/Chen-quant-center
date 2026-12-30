"""
Writes a Report as Markdown, HTML or Word (Strategy: one renderer per format, picked by the file extension).
"""
from __future__ import annotations

import base64
import html
from abc import ABC, abstractmethod
from pathlib import Path

from equity_report.models import BulletList, Image, LinkItem, Note, Paragraph, Report, Subheading, Table

NOTE_PREFIX = {"unavailable": "Not available: ", "ai": "AI-written: ", "info": ""}


class Renderer(ABC):
    extension = ""

    @abstractmethod
    def render(self, report: Report):
        """The document as text (or bytes for binary formats)."""

    def save(self, report: Report, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        content = self.render(report)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path


def _header_lines(report: Report) -> list:
    return [f"Generated {report.generated_at:%Y-%m-%d %H:%M}",
            f"Data: {', '.join(report.sources) if report.sources else 'none'}"]


class MarkdownRenderer(Renderer):
    extension = ".md"

    @staticmethod
    def _cell(text) -> str:
        return str(text).replace("|", "\\|").replace("\n", " ")

    def render(self, report: Report) -> str:
        out = [f"# {report.title}", "", " · ".join(_header_lines(report)), ""]
        for section in report.sections:
            out += [f"## {section.title}", ""]
            for block in section.blocks:
                if isinstance(block, Paragraph):
                    out += [block.text, ""]
                elif isinstance(block, Subheading):
                    out += [f"### {block.text}", ""]
                elif isinstance(block, BulletList):
                    for item in block.items:
                        if isinstance(item, LinkItem):
                            out.append(f"- [{item.text}]({item.url})" + (f" — {item.detail}" if item.detail else ""))
                        else:
                            out.append(f"- {item}")
                    out.append("")
                elif isinstance(block, Table):
                    if block.caption:
                        out += [f"**{block.caption}**", ""]
                    headers = [self._cell(h) or " " for h in block.headers]
                    out.append("| " + " | ".join(headers) + " |")
                    out.append("|" + "|".join(["---"] + ["---:"] * (len(headers) - 1)) + "|")
                    out += ["| " + " | ".join(self._cell(c) for c in row) + " |" for row in block.rows]
                    out.append("")
                elif isinstance(block, Note):
                    out += [f"*{NOTE_PREFIX.get(block.kind, '')}{block.text}*", ""]
                elif isinstance(block, Image):
                    out += [f"![{block.caption or block.name}]({block.name})", ""]
        return "\n".join(out).rstrip() + "\n"

    def save(self, report: Report, path) -> Path:
        """The Markdown file, and each picture as a PNG file next to it."""
        path = super().save(report, path)
        for section in report.sections:
            for block in section.blocks:
                if isinstance(block, Image):
                    (path.parent / block.name).write_bytes(block.data)
        return path


HTML_STYLE = """
:root { --bg: #ffffff; --text: #1e293b; --muted: #64748b; --line: #e2e8f0; --head: #f1f5f9; --accent: #1d4ed8; --warn: #b45309; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #0f172a; --text: #e2e8f0; --muted: #94a3b8; --line: #334155; --head: #1e293b; --accent: #93c5fd; --warn: #fbbf24; }
}
body { background: var(--bg); color: var(--text); font: 15px/1.55 "Segoe UI", system-ui, sans-serif; margin: 0; }
main { max-width: 920px; margin: 0 auto; padding: 32px 20px 60px; }
h1 { font-size: 26px; margin: 0 0 6px; } h3 { font-size: 16px; margin: 18px 0 6px; } h2 { font-size: 19px; margin: 34px 0 10px; padding-bottom: 4px; border-bottom: 1px solid var(--line); }
.meta, .note { color: var(--muted); font-size: 13px; } .note.unavailable { color: var(--warn); } .note.ai { font-style: italic; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-variant-numeric: tabular-nums; }
table.kv { width: auto; min-width: 60%; }
th, td { border-bottom: 1px solid var(--line); padding: 5px 8px; text-align: right; } th:first-child, td:first-child { text-align: left; }
th { background: var(--head); font-weight: 600; } a { color: var(--accent); } li { margin: 4px 0; }
.table-wrap { overflow-x: auto; }
"""


# For Qt's rich text (preview and PDF), which understands only simple CSS
QT_STYLE = """
body { color: #1e293b; font-family: "Segoe UI"; font-size: 10pt; }
h1 { font-size: 17pt; } h2 { font-size: 13pt; color: #0f172a; margin-top: 18px; } h3 { font-size: 11pt; color: #1e293b; }
.meta, .note { color: #64748b; font-size: 9pt; } .note.unavailable { color: #b45309; } .note.ai { font-style: italic; }
table { border-collapse: collapse; } th { background-color: #f1f5f9; font-weight: 600; }
td, th { padding: 3px 6px; border-bottom: 1px solid #e2e8f0; } a { color: #1d4ed8; }
"""


class HtmlRenderer(Renderer):
    extension = ".html"

    def __init__(self, style: str = HTML_STYLE, image_src=None):
        """image_src(image) -> the img src; by default the picture is embedded in the page (data URI)."""
        self.style = style
        self.image_src = image_src or (lambda image: "data:image/png;base64," + base64.b64encode(image.data).decode())

    def render(self, report: Report) -> str:
        e = html.escape
        body = [f"<h1>{e(report.title)}</h1>", f"<p class='meta'>{' · '.join(e(x) for x in _header_lines(report))}</p>"]
        for section in report.sections:
            body.append(f"<h2>{e(section.title)}</h2>")
            for block in section.blocks:
                if isinstance(block, Paragraph):
                    body.append(f"<p>{e(block.text)}</p>")
                elif isinstance(block, Subheading):
                    body.append(f"<h3>{e(block.text)}</h3>")
                elif isinstance(block, BulletList):
                    items = []
                    for item in block.items:
                        if isinstance(item, LinkItem):
                            items.append(f"<li><a href='{e(item.url, quote=True)}' target='_blank' rel='noopener'>"
                                         f"{e(item.text)}</a>" + (f"<br><span class='meta'>{e(item.detail)}</span>"
                                                                  if item.detail else "") + "</li>")
                        else:
                            items.append(f"<li>{e(str(item))}</li>")
                    body.append("<ul>" + "".join(items) + "</ul>")
                elif isinstance(block, Table):
                    if block.caption:
                        body.append(f"<p><b>{e(block.caption)}</b></p>")
                    head = "" if not any(block.headers) else \
                        "<thead><tr>" + "".join(f"<th>{e(str(h))}</th>" for h in block.headers) + "</tr></thead>"
                    rows = "".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in row) + "</tr>" for row in block.rows)
                    width = " width='100%'" if head else " class='kv'"  # label / value tables only as wide as needed
                    body.append(f"<div class='table-wrap'><table{width} cellspacing='0'>{head}<tbody>{rows}</tbody>"
                                f"</table></div>")
                elif isinstance(block, Note):
                    body.append(f"<p class='note {e(block.kind)}'>{e(NOTE_PREFIX.get(block.kind, '') + block.text)}</p>")
                elif isinstance(block, Image):
                    body.append(f"<p><img src='{e(self.image_src(block), quote=True)}' alt='{e(block.caption)}' "
                                f"width='640' style='max-width: 100%'></p>")
        return ("<!doctype html>\n<html lang='en'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                f"<title>{e(report.symbol)} research report</title><style>{self.style}</style></head>"
                f"<body><main>{''.join(body)}</main></body></html>\n")


class DocxRenderer(Renderer):
    extension = ".docx"

    def render(self, report: Report) -> bytes:
        import io
        import docx
        from docx.shared import Pt, RGBColor

        doc = docx.Document()
        doc.add_heading(report.title, level=0)
        meta = doc.add_paragraph(" · ".join(_header_lines(report)))
        meta.runs[0].font.size = Pt(9)
        for section in report.sections:
            doc.add_heading(section.title, level=1)
            for block in section.blocks:
                if isinstance(block, Paragraph):
                    doc.add_paragraph(block.text)
                elif isinstance(block, Subheading):
                    doc.add_heading(block.text, level=2)
                elif isinstance(block, BulletList):
                    for item in block.items:
                        if isinstance(item, LinkItem):
                            text = item.text + (f" — {item.detail}" if item.detail else "") + f" ({item.url})"
                        else:
                            text = str(item)
                        doc.add_paragraph(text, style="List Bullet")
                elif isinstance(block, Table):
                    if block.caption:
                        doc.add_paragraph().add_run(block.caption).bold = True
                    has_head = any(block.headers)
                    table = doc.add_table(rows=len(block.rows) + int(has_head), cols=len(block.headers))
                    table.style = "Light Grid Accent 1" if has_head else "Table Grid"
                    offset = 0
                    if has_head:
                        for i, h in enumerate(block.headers):
                            table.cell(0, i).text = str(h)
                        offset = 1
                    for r, row in enumerate(block.rows):
                        for c, value in enumerate(row):
                            table.cell(r + offset, c).text = str(value)
                elif isinstance(block, Image):
                    from docx.shared import Inches
                    doc.add_picture(io.BytesIO(block.data), width=Inches(6.0))
                    if block.caption:
                        doc.add_paragraph(block.caption).runs[0].font.size = Pt(9)
                elif isinstance(block, Note):
                    run = doc.add_paragraph().add_run(NOTE_PREFIX.get(block.kind, "") + block.text)
                    run.italic = True
                    run.font.size = Pt(9)
                    run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()


RENDERERS = {cls.extension: cls for cls in (MarkdownRenderer, HtmlRenderer, DocxRenderer)}


def save_report(report: Report, path) -> Path:
    """Writes the report in the format of the file extension (.md, .html, .docx), or its data as Excel (.xlsx)."""
    suffix = Path(path).suffix.lower()
    if suffix == ".xlsx":
        from equity_report.workbook import save_workbook
        return save_workbook(report, path)
    if suffix not in RENDERERS:
        raise ValueError(f"unsupported report format '{suffix}' (use {', '.join(RENDERERS)} or .xlsx)")
    return RENDERERS[suffix]().save(report, path)
