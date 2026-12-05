"""Converte a saída em Markdown num .docx editável no Word.

Cobre o que os agentes produzem: títulos, negrito, itálico, listas, tabelas,
citações, blocos de código, links e o bloco <details> dos anexos. Segue o
padrão formal do escritório: Verdana 11, texto preto, fecho centralizado.
"""

from __future__ import annotations

import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

FONTE = "Verdana"
TAMANHO = Pt(11)
PRETO = RGBColor(0, 0, 0)
TAMANHO_TITULO = {1: Pt(14), 2: Pt(13), 3: Pt(12)}

_INLINE = re.compile(
    r"(\*\*[^*\n]+\*\*"  # **negrito**
    r"|__[^_\n]+__"  # __negrito__
    r"|`[^`\n]+`"  # `código`
    r"|\[[^\]\n]+\]\([^)\s]+\)"  # [texto](url)
    r"|(?<![\*\w])\*(?!\s)[^*\n]+?\*(?![\*\w])"  # *itálico*
    r"|(?<!\w)_(?!\s)[^_\n]+?_(?!\w))"  # _itálico_
)
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_TABELA_SEPARADOR = re.compile(r"^:?-{2,}:?$")
_FECHO = re.compile(r"^(nestes termos,?|termos em que,?)$", re.IGNORECASE)


def _fonte(run, negrito=False, italico=False, mono=False, tamanho=None) -> None:
    run.bold = negrito
    run.italic = italico
    run.font.name = "Courier New" if mono else FONTE
    run.font.size = tamanho or (Pt(9) if mono else TAMANHO)
    run.font.color.rgb = PRETO
    # Sem isto o Word usa outra fonte em alguns caracteres (acentos em certos sistemas).
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), run.font.name)


def _inline(paragrafo, texto: str, negrito=False, italico=False, tamanho=None) -> None:
    pos = 0
    for m in _INLINE.finditer(texto):
        if m.start() > pos:
            _fonte(paragrafo.add_run(texto[pos : m.start()]), negrito, italico, tamanho=tamanho)
        tok = m.group(0)
        if tok.startswith(("**", "__")):
            _fonte(paragrafo.add_run(tok[2:-2]), True, italico, tamanho=tamanho)
        elif tok.startswith("`"):
            _fonte(paragrafo.add_run(tok[1:-1]), negrito, italico, mono=True)
        elif tok.startswith("["):
            rotulo, url = _LINK.match(tok).groups()
            _fonte(paragrafo.add_run(f"{rotulo} ({url})"), negrito, italico, tamanho=tamanho)
        else:
            _fonte(paragrafo.add_run(tok[1:-1]), negrito, True, tamanho=tamanho)
        pos = m.end()
    if pos < len(texto):
        _fonte(paragrafo.add_run(texto[pos:]), negrito, italico, tamanho=tamanho)


def _celulas(linha: str) -> list[str]:
    return [c.strip() for c in linha.strip().strip("|").split("|")]


def _tabela(doc, linhas: list[str]) -> None:
    linhas = [linha for linha in linhas if not all(_TABELA_SEPARADOR.match(c) for c in _celulas(linha) if c)]
    if not linhas:
        return
    grade = [_celulas(linha) for linha in linhas]
    colunas = max(len(r) for r in grade)
    tabela = doc.add_table(rows=len(grade), cols=colunas)
    tabela.style = "Table Grid"
    for i, row in enumerate(grade):
        for j in range(colunas):
            celula = tabela.cell(i, j)
            celula.text = ""
            _inline(celula.paragraphs[0], row[j] if j < len(row) else "", negrito=(i == 0))
    doc.add_paragraph()


def gerar(markdown: str) -> bytes:
    doc = Document()
    estilo = doc.styles["Normal"]
    estilo.font.name = FONTE
    estilo.font.size = TAMANHO
    estilo.font.color.rgb = PRETO
    estilo.paragraph_format.space_after = Pt(6)

    linhas = markdown.splitlines()
    i = 0
    centralizar = False
    while i < len(linhas):
        linha = linhas[i].rstrip()
        s = linha.strip()

        if s.startswith("```"):
            i += 1
            while i < len(linhas) and not linhas[i].strip().startswith("```"):
                _fonte(doc.add_paragraph().add_run(linhas[i]), mono=True)
                i += 1
            i += 1
            continue
        if s.startswith("|"):
            bloco = []
            while i < len(linhas) and linhas[i].strip().startswith("|"):
                bloco.append(linhas[i])
                i += 1
            _tabela(doc, bloco)
            centralizar = False
            continue

        i += 1
        if not s or re.fullmatch(r"</?details>", s):
            continue
        resumo = re.fullmatch(r"<summary>(.*)</summary>", s)
        if resumo:
            _inline(doc.add_paragraph(), resumo.group(1), negrito=True)
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            doc.add_paragraph()
            centralizar = False
            continue
        titulo = re.match(r"^(#{1,6})\s+(.*)$", s)
        if titulo:
            nivel = len(titulo.group(1))
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(10)
            _inline(p, titulo.group(2).replace("**", ""), negrito=True, tamanho=TAMANHO_TITULO.get(nivel, TAMANHO))
            centralizar = False
            continue
        if s.startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            _inline(p, s.lstrip("> ").strip(), italico=True)
            continue
        marcador = re.match(r"^[-*+]\s+(.*)$", s)
        if marcador:
            _inline(doc.add_paragraph(style="List Bullet"), marcador.group(1))
            centralizar = False
            continue
        if re.match(r"^\d+[.)]\s+", s):
            # Numeração literal: mantém exatamente o número escrito pelo agente.
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Pt(18)
            p.paragraph_format.first_line_indent = Pt(-18)
            _inline(p, s)
            centralizar = False
            continue

        if _FECHO.match(s):
            centralizar = True
        p = doc.add_paragraph()
        if centralizar:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _inline(p, s)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
