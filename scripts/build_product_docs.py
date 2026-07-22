"""Generate publishable Word editions of the product materials.

The source of truth remains the Markdown files in product-case/.  This script
creates Word copies for recruiters and reviewers without introducing new facts.
"""

from __future__ import annotations

from pathlib import Path
import re

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


ROOT = Path("product-case")
DOCS = ROOT / "docs"
SOURCES = {
    "MRD.md": "微信多 Agent 私人助手_MRD_V1.0.docx",
    "PRD.md": "微信多 Agent 私人助手_PRD_V1.0.docx",
    "PRODUCT_CASE.md": "微信多 Agent 私人助手_产品案例.docx",
}

BLUE = "2E74B5"
DARK_BLUE = "1F4D78"
INK = "1F2937"
MUTED = "5F6368"
TABLE_FILL = "F2F4F7"


def set_run(run, *, size=11, bold=False, color=INK, font_en="Calibri", font_cn="Microsoft YaHei", italic=False):
    run.font.name = font_en
    run._element.rPr.rFonts.set(qn("w:ascii"), font_en)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), font_en)
    run._element.rPr.rFonts.set(qn("w:eastAsia"), font_cn)
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor.from_string(color)
    run.bold = bold
    run.italic = italic


def set_para(paragraph, *, before=0, after=6, line=1.10, keep=False):
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line
    if keep:
        ppr = paragraph._p.get_or_add_pPr()
        ppr.append(OxmlElement("w:keepNext"))
        ppr.append(OxmlElement("w:keepLines"))


def set_bottom_rule(paragraph, color=BLUE):
    ppr = paragraph._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "12")
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color)
    pbdr.append(bottom)
    ppr.append(pbdr)


def set_cell_shading(cell, fill):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tcpr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tcpr.append(tc_mar)


def set_table_geometry(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tblpr = table._tbl.tblPr
    tblw = tblpr.find(qn("w:tblW"))
    if tblw is None:
        tblw = OxmlElement("w:tblW")
        tblpr.append(tblw)
    tblw.set(qn("w:w"), str(sum(widths)))
    tblw.set(qn("w:type"), "dxa")
    grid = table._tbl.tblGrid
    for col, width in zip(grid.gridCol_lst, widths):
        col.set(qn("w:w"), str(width))
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width / 1440)
            cell._tc.tcPr.tcW.set(qn("w:w"), str(width))
            cell._tc.tcPr.tcW.set(qn("w:type"), "dxa")
            set_cell_margins(cell)


def strip_md(text: str) -> str:
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text.strip()


def add_markdown_table(doc, rows: list[str]):
    parsed = [[strip_md(c.strip()) for c in row.strip().strip("|").split("|")] for row in rows]
    if len(parsed) < 2:
        return
    headers = parsed[0]
    values = [row for row in parsed[2:] if len(row) == len(headers)]
    if not values:
        return
    table = doc.add_table(rows=1, cols=len(headers))
    usable = 9360
    weights = [max(1, len(h)) for h in headers]
    total = sum(weights)
    widths = [int(usable * weight / total) for weight in weights]
    widths[-1] += usable - sum(widths)
    set_table_geometry(table, widths)
    for i, value in enumerate(headers):
        cell = table.rows[0].cells[i]
        set_cell_shading(cell, TABLE_FILL)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        set_para(p, after=0, line=1.05)
        set_run(p.add_run(value), size=9.5, bold=True, color=DARK_BLUE)
    for row_values in values:
        cells = table.add_row().cells
        for i, value in enumerate(row_values):
            p = cells[i].paragraphs[0]
            set_para(p, after=0, line=1.05)
            set_run(p.add_run(value), size=9.3)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def add_code_block(doc, lines):
    p = doc.add_paragraph()
    set_para(p, before=2, after=6, line=1.0)
    set_bottom_rule(p, color="D7E3F0")
    for idx, line in enumerate(lines):
        if idx:
            p.add_run("\n")
        set_run(p.add_run(line), size=8.7, color=DARK_BLUE, font_en="Consolas", font_cn="Microsoft YaHei")


def add_body_from_markdown(doc, source_text):
    lines = source_text.splitlines()
    index = 0
    code_lines = []
    in_code = False
    while index < len(lines):
        line = lines[index]
        if line.startswith("```"):
            if in_code:
                add_code_block(doc, code_lines)
                code_lines = []
            in_code = not in_code
            index += 1
            continue
        if in_code:
            code_lines.append(line)
            index += 1
            continue
        if not line.strip():
            index += 1
            continue
        if line.lstrip().startswith("|"):
            table_lines = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                table_lines.append(lines[index])
                index += 1
            add_markdown_table(doc, table_lines)
            continue
        if line.startswith("### "):
            p = doc.add_paragraph()
            set_para(p, before=8, after=4, line=1.0, keep=True)
            set_run(p.add_run(strip_md(line[4:])), size=12, bold=True, color=DARK_BLUE)
        elif line.startswith("## "):
            p = doc.add_paragraph()
            set_para(p, before=12, after=6, line=1.0, keep=True)
            set_run(p.add_run(strip_md(line[3:])), size=13, bold=True, color=BLUE)
        elif line.startswith("# "):
            # The document title is already present in the masthead.
            pass
        elif re.match(r"^\d+\. ", line):
            p = doc.add_paragraph(style="List Number")
            p.paragraph_format.left_indent = Inches(0.25)
            p.paragraph_format.first_line_indent = Inches(-0.25)
            set_para(p, after=5, line=1.167)
            set_run(p.add_run(strip_md(re.sub(r"^\d+\. ", "", line))), size=10.5)
        elif line.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.left_indent = Inches(0.25)
            p.paragraph_format.first_line_indent = Inches(-0.25)
            set_para(p, after=5, line=1.167)
            set_run(p.add_run(strip_md(line[2:])), size=10.5)
        elif line.startswith("> "):
            p = doc.add_paragraph()
            set_para(p, before=3, after=7, line=1.10)
            set_run(p.add_run(strip_md(line[2:])), size=10.5, color=DARK_BLUE, italic=True)
        else:
            p = doc.add_paragraph()
            set_para(p, after=6, line=1.10)
            set_run(p.add_run(strip_md(line)), size=10.5)
        index += 1


def configure_doc(doc, title, source_name):
    section = doc.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1)
    section.right_margin = Inches(1)
    section.header_distance = Inches(0.492)
    section.footer_distance = Inches(0.492)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10
    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_para(header, after=0)
    set_run(header.add_run("微信多 Agent 私人助手｜产品文档"), size=8.5, color=MUTED)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_para(footer, after=0)
    set_run(footer.add_run("个人可运行原型｜非生产级服务"), size=8.5, color=MUTED)
    title_p = doc.add_paragraph()
    set_para(title_p, after=4, line=1.0)
    set_run(title_p.add_run(title), size=22, bold=True, color=INK)
    subtitle = doc.add_paragraph()
    set_para(subtitle, after=14, line=1.0)
    set_run(subtitle.add_run("微信多 Agent 私人助手｜产品化材料"), size=12, color=MUTED)
    set_bottom_rule(subtitle)
    metadata = doc.add_table(rows=2, cols=2)
    set_table_geometry(metadata, [2700, 6660])
    values = [("文档版本", "V1.0"), ("来源", f"由 {source_name} 转换生成；Markdown 为源文件")]
    for row, (label, value) in zip(metadata.rows, values):
        set_cell_shading(row.cells[0], TABLE_FILL)
        for cell in row.cells:
            p = cell.paragraphs[0]
            set_para(p, after=0, line=1.05)
        set_run(row.cells[0].paragraphs[0].add_run(label), size=9.5, bold=True, color=DARK_BLUE)
        set_run(row.cells[1].paragraphs[0].add_run(value), size=9.5)
    doc.add_paragraph().paragraph_format.space_after = Pt(4)


def build_one(source_path, output_path):
    source = source_path.read_text(encoding="utf-8")
    first_title = next((line[2:].strip() for line in source.splitlines() if line.startswith("# ")), source_path.stem)
    doc = Document()
    configure_doc(doc, first_title, source_path.name)
    add_body_from_markdown(doc, source)
    props = doc.core_properties
    props.title = first_title
    props.subject = "微信多 Agent 私人助手产品材料"
    props.author = ""
    props.comments = ""
    doc.save(output_path)


def main():
    DOCS.mkdir(exist_ok=True)
    for source_name, output_name in SOURCES.items():
        build_one(ROOT / source_name, DOCS / output_name)
        print(DOCS / output_name)


if __name__ == "__main__":
    main()
