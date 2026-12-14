"""Gera proposta, contrato de honorários, procuração, análises e pré-laudo na identidade visual do escritório.

Visual law: fundo branco, destaques em vermelho, Verdana 11, logo no cabeçalho e contatos no rodapé.
Saída: PDF (para enviar e assinar) + DOCX editável (para ajustes).
Tudo é MINUTA para revisão do advogado antes de seguir ao cliente.
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import bacen, honorarios
from .config import settings

log = logging.getLogger("documentos")
BASE = Path(__file__).resolve().parent.parent
PREENCHER = "[PREENCHER]"
MODALIDADES = {"veiculo": "aquisição de veículos", "pessoal_nao_consignado": "crédito pessoal não consignado",
               "consignado_inss": "crédito consignado INSS", "consignado_privado": "consignado setor privado",
               "consignado_publico": "consignado setor público", "consignado_total": "crédito consignado",
               "cheque_especial": "cheque especial", "cartao_rotativo": "cartão de crédito rotativo",
               "cartao_parcelado": "cartão de crédito parcelado"}
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]


# ---------------------------------------------------------------- utilidades
def brl(v: float | None) -> str:
    if v is None:
        return PREENCHER
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


_UN = ["", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze", "treze",
       "quatorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove"]
_DZ = ["", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
_CT = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos", "oitocentos",
       "novecentos"]


def _ate_mil(n: int) -> str:
    if n == 0:
        return ""
    if n == 100:
        return "cem"
    c, r = divmod(n, 100)
    partes = [_CT[c]] if c else []
    if r:
        if r < 20:
            partes.append(_UN[r])
        else:
            d, u = divmod(r, 10)
            partes.append(_DZ[d] + (f" e {_UN[u]}" if u else ""))
    return " e ".join(partes)


def extenso_reais(v: float) -> str:
    reais = int(v)
    centavos = round((v - reais) * 100)
    if reais == 0 and centavos == 0:
        return "zero reais"
    grupos = []
    milhoes, resto = divmod(reais, 1_000_000)
    milhares, unidades = divmod(resto, 1000)
    if milhoes:
        grupos.append(_ate_mil(milhoes) + (" milhão" if milhoes == 1 else " milhões"))
    if milhares:
        grupos.append("mil" if milhares == 1 else _ate_mil(milhares) + " mil")
    if unidades:
        grupos.append(_ate_mil(unidades))
    txt = ""
    for i, g in enumerate(grupos):
        if i == 0:
            txt = g
        else:
            ultimo = i == len(grupos) - 1
            txt += (" e " if ultimo and (unidades < 100 or unidades % 100 == 0) else " ") + g
    if reais:
        txt += (" de reais" if reais % 1_000_000 == 0 and milhoes else (" real" if reais == 1 else " reais"))
    if centavos:
        txt += (" e " if reais else "") + _ate_mil(centavos) + (" centavo" if centavos == 1 else " centavos")
    return txt


def data_extenso(d: date | None = None) -> str:
    d = d or date.today()
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _v(x) -> str:
    return str(x).strip() if x not in (None, "") else PREENCHER


# ---------------------------------------------------------------- identidade visual (visual law)
LOGO = BASE / "templates" / "logo_rz.png"
VERMELHO = "#B81F2E"
TEXTO_COR = "#262626"
CINZA = "#707070"
TINTA = "#FBEEEF"   # fundo dos quadros
FIO = "#EBC9CD"     # linhas finas
MARGEM = 2.2 * cm
LARGURA = A4[0] - 2 * MARGEM
_PASTAS_FONTE = (Path("/usr/share/fonts/truetype/msttcorefonts"), BASE / "templates" / "fontes",
                 Path("/usr/share/fonts/truetype/dejavu"))
_FAMILIAS = (("Verdana", ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf")),
             ("DejaVuSans", ("dejavusans.ttf", "dejavusans-bold.ttf", "dejavusans-oblique.ttf",
                             "dejavusans-boldoblique.ttf")))


@dataclass
class Bloco:
    tipo: str  # titulo | subtitulo | texto | centro | aviso | pequeno | assinatura | tabela | resumo | passos |
    #            destaque | espaco
    texto: str = ""
    linhas: list | None = None


def _achar(nome: str) -> Path | None:
    for pasta in _PASTAS_FONTE:
        if pasta.is_dir():
            for f in pasta.iterdir():
                if f.name.lower() == nome:
                    return f
    return None


@lru_cache(maxsize=1)
def fonte() -> tuple[str, str]:
    """Verdana, padrão do escritório. Sem ela no servidor, DejaVu Sans (desenho quase igual); por último Helvetica."""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for familia, arquivos in _FAMILIAS:
        achados = [_achar(a) for a in arquivos]
        if not (achados[0] and achados[1]):
            continue
        try:
            nomes = [familia, f"{familia}-Bold", f"{familia}-Italic", f"{familia}-BoldItalic"]
            for nome, arq in zip(nomes, [achados[0], achados[1], achados[2] or achados[0], achados[3] or achados[1]]):
                pdfmetrics.registerFont(TTFont(nome, str(arq)))
            for negrito, italico, nome in ((0, 0, nomes[0]), (1, 0, nomes[1]), (0, 1, nomes[2]), (1, 1, nomes[3])):
                addMapping(familia, negrito, italico, nome)
            return familia, nomes[1]
        except Exception:
            log.exception("Falha ao carregar a fonte %s", familia)
    log.warning("Verdana/DejaVu não encontradas: usando Helvetica nos PDFs")
    return "Helvetica", "Helvetica-Bold"


@lru_cache(maxsize=1)
def _estilos() -> dict[str, ParagraphStyle]:
    f, fb = fonte()
    base = {"fontName": f, "fontSize": 11, "leading": 16, "textColor": TEXTO_COR}

    def e(nome: str, **kw) -> ParagraphStyle:
        return ParagraphStyle(nome, **{**base, **kw})

    return {
        "titulo": e("titulo", fontName=fb, fontSize=15, leading=20, alignment=TA_CENTER, textColor=VERMELHO,
                    spaceBefore=2, spaceAfter=10),
        "subtitulo": e("subtitulo", fontName=fb, textColor=VERMELHO),
        "texto": e("texto", alignment=TA_JUSTIFY, spaceAfter=7),
        "centro": e("centro", alignment=TA_CENTER, spaceAfter=6),
        "aviso": e("aviso", fontName=fb, fontSize=8.5, leading=11.5, alignment=TA_CENTER, textColor=VERMELHO),
        "pequeno": e("pequeno", fontSize=8.5, leading=12, textColor=CINZA, spaceAfter=6),
        "celula": e("celula"),
        "celula_dir": e("celula_dir", alignment=TA_RIGHT),
        "cabecalho": e("cabecalho", fontName=fb, textColor="#FFFFFF"),
        "rotulo": e("rotulo", fontName=fb, fontSize=8.5, leading=12, textColor=VERMELHO),
        "numero": e("numero", fontName=fb, fontSize=14, leading=17, alignment=TA_CENTER, textColor="#FFFFFF"),
        "assinatura": e("assinatura", alignment=TA_CENTER, leading=15),
        "direita": e("direita", alignment=TA_RIGHT, spaceBefore=6, spaceAfter=6),
        "recorte": e("recorte", fontSize=9, leading=13, alignment=TA_CENTER, textColor=CINZA),
    }


def _negrito(t: str, destaque: bool = False) -> str:
    """**trecho** vira negrito e *trecho* vira itálico. destaque=True pinta de vermelho o rótulo inicial em negrito
    ("**Cláusula 5ª.**", "**CONTRATANTE:**"), que é o que guia o olho na leitura (visual law)."""
    partes = _esc_keep(t).split("**")
    saida = []
    for i, p in enumerate(partes):
        p = re.sub(r"\*([^*\n]+)\*", r"<i>\1</i>", p)
        if i % 2:
            p = f'<font color="{VERMELHO}">{p}</font>' if destaque and i == 1 and not partes[0].strip() else p
            p = f"<b>{p}</b>"
        saida.append(p)
    return "".join(saida)


def _esc_keep(t: str) -> str:
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("&lt;br/&gt;", "<br/>"))


def _p(texto: str, estilo: str = "celula", destaque: bool = False) -> Paragraph:
    texto = str(texto).replace("R$ ", "R$\u00a0")  # o valor nunca quebra de linha separado do "R$"
    return Paragraph(_negrito(texto, destaque), _estilos()[estilo])


def _caixa(conteudo, fundo: str = TINTA, barra: str | None = VERMELHO, pad: float = 9) -> Table:
    t = Table([[conteudo]], colWidths=[LARGURA])
    estilo = [("BACKGROUND", (0, 0), (-1, -1), fundo), ("LEFTPADDING", (0, 0), (-1, -1), pad + 3),
              ("RIGHTPADDING", (0, 0), (-1, -1), pad), ("TOPPADDING", (0, 0), (-1, -1), pad - 2),
              ("BOTTOMPADDING", (0, 0), (-1, -1), pad)]
    if barra:
        estilo.append(("LINEBEFORE", (0, 0), (0, -1), 3.5, barra))
    t.setStyle(TableStyle(estilo))
    return t


def _subtitulo(texto: str) -> Table:
    t = Table([["", _p(texto.upper(), "subtitulo")]], colWidths=[0.16 * cm, LARGURA - 0.16 * cm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), VERMELHO), ("LEFTPADDING", (1, 0), (1, 0), 8),
                           ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return t


_QUADROS = ("resumo", "passos", "destaque")


def _tabela(b: Bloco) -> Table:
    linhas = [list(map(str, r)) for r in b.linhas or [] if r]
    ncol = max(len(r) for r in linhas)
    larguras = [LARGURA * 0.62, LARGURA * 0.38] if ncol == 2 else [LARGURA / ncol] * ncol
    opcoes = set((b.texto or "").split(","))
    cab, total = "cabecalho" in opcoes, "total" in opcoes
    numero = re.compile(r"^(R\$|-?\d[\d.,]*%?$|\d+ meses$|valor a conferir$)")
    dados = []
    for i, r in enumerate(linhas):
        if (cab and i == 0) or (total and i == len(linhas) - 1):
            dados.append([_p(c, "cabecalho") for c in r])
        else:
            dados.append([_p(c, "celula_dir" if j and (numero.match(c) or (ncol == 2 and len(c) < 45)) else "celula")
                          for j, c in enumerate(r + [""] * (ncol - len(r)))])
    t = Table(dados, colWidths=larguras, repeatRows=1 if cab else 0)
    estilo = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.6, FIO),
              ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
              ("ROWBACKGROUNDS", (0, 1 if cab else 0), (-1, -1), ["#FFFFFF", TINTA])]
    if cab:
        estilo.append(("BACKGROUND", (0, 0), (-1, 0), VERMELHO))
    if total:
        k = next((j for j, c in enumerate(linhas[-1]) if c.strip()), 0)
        estilo += [("BACKGROUND", (0, -1), (-1, -1), "#FFFFFF"), ("BACKGROUND", (k, -1), (-1, -1), VERMELHO)]
    t.setStyle(TableStyle(estilo))
    return t


def _recorte(texto: str) -> Table:
    """Espaço tracejado para o advogado colar o print (recorte do contrato, Calculadora do Cidadão, SGS)."""
    t = Table([[_p(f"**INSERIR AQUI:** {texto}", "recorte")]], colWidths=[LARGURA], rowHeights=[2.6 * cm])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.9, VERMELHO, None, (3, 3)),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return t


def _resumo(b: Bloco) -> Table:
    dados = [[_p(f"**{b.texto or 'RESUMO'}**", "cabecalho"), ""]]
    dados += [[_p(rot.upper(), "rotulo"), _p(val)] for rot, val in b.linhas or []]
    t = Table(dados, colWidths=[LARGURA * 0.3, LARGURA * 0.7])
    t.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)), ("BACKGROUND", (0, 0), (-1, 0), VERMELHO),
        ("BACKGROUND", (0, 1), (-1, -1), TINTA), ("LINEBELOW", (0, 1), (-1, -2), 1.2, "#FFFFFF"),
        ("VALIGN", (0, 1), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 1), (0, -1), 8)]))
    return t


def _passos(b: Bloco) -> Table:
    dados = [[_p(str(i), "numero"), _p(f"**{tit}**<br/>{desc}" if desc else f"**{tit}**")]
             for i, (tit, desc) in enumerate(b.linhas or [], start=1)]
    t = Table(dados, colWidths=[1.1 * cm, LARGURA - 1.1 * cm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), VERMELHO), ("BACKGROUND", (1, 0), (1, -1), TINTA),
        ("LINEBELOW", (0, 0), (-1, -2), 4, "#FFFFFF"), ("VALIGN", (0, 0), (0, -1), "MIDDLE"),
        ("VALIGN", (1, 0), (1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8), ("LEFTPADDING", (1, 0), (1, -1), 10)]))
    return t


def _assinatura(texto: str) -> KeepTogether:
    linha = Table([[""]], colWidths=[9 * cm], rowHeights=[0.2 * cm])
    linha.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.8, TEXTO_COR)]))
    return KeepTogether([Spacer(1, 30), linha, Spacer(1, 3), _p(texto, "assinatura")])


def _flowables_do_bloco(b: Bloco) -> list:
    if b.tipo == "espaco":
        return [Spacer(1, float(b.texto) if b.texto.replace(".", "").isdigit() else 18)]
    if b.tipo == "quebra":
        return [PageBreak()]
    if b.tipo == "recorte":
        return [_recorte(b.texto), Spacer(1, 10)]
    if b.tipo == "assinatura":
        return [_assinatura(b.texto)]
    if b.tipo == "tabela":
        return [_tabela(b), Spacer(1, 10)]
    if b.tipo == "resumo":
        return [_resumo(b), Spacer(1, 6)]
    if b.tipo == "passos":
        return [_passos(b), Spacer(1, 10)]
    if b.tipo == "destaque":
        return [_caixa(_p(b.texto)), Spacer(1, 10)]
    if b.tipo == "aviso":
        return [_caixa(_p(b.texto, "aviso"), barra=None, pad=6), Spacer(1, 10)]
    if b.tipo == "titulo":
        return [_p(f"**{b.texto}**", "titulo")]
    return [_p(b.texto, b.tipo if b.tipo in _estilos() else "texto", destaque=b.tipo == "texto")]


def _flowables(blocos: list[Bloco]) -> list:
    flow: list = []
    secao: list | None = None  # título de seção esperando o primeiro bloco dela
    for b in blocos:
        if b.tipo == "subtitulo":
            if secao:
                flow += secao
            secao = [Spacer(1, 10), _subtitulo(b.texto), Spacer(1, 7)]
            continue
        itens = _flowables_do_bloco(b)
        if secao:  # o título da seção nunca fica sozinho no pé da página
            flow.append(KeepTogether(secao + itens))
            secao = None
        elif b.tipo in _QUADROS:  # quadros pequenos não se partem entre páginas
            flow.append(KeepTogether(itens))
        else:
            flow += itens
    return flow + (secao or [])


def _moldura(c, total: int) -> None:
    """Cabeçalho com o logo e rodapé com os contatos do escritório, em todas as páginas."""
    s = settings()
    f, fb = fonte()
    w, h = A4
    c.saveState()
    if LOGO.exists():
        c.drawImage(str(LOGO), MARGEM, h - 2.35 * cm, width=5.4 * cm, height=5.4 * cm * 274 / 1100, mask="auto")
    c.setStrokeColor(VERMELHO)
    c.setLineWidth(1.4)
    c.line(MARGEM, h - 2.85 * cm, w - MARGEM, h - 2.85 * cm)
    c.setStrokeColor(FIO)
    c.setLineWidth(0.6)
    c.line(MARGEM, 1.9 * cm, w - MARGEM, 1.9 * cm)
    c.setFillColor(CINZA)
    c.setFont(f, 7.5)
    c.drawString(MARGEM, 1.42 * cm, f"{s.escritorio_razao_social}  ·  {s.escritorio_endereco}, {s.escritorio_cidade}")
    c.drawString(MARGEM, 1.02 * cm, s.rodape_contatos)
    c.setFillColor(VERMELHO)
    c.setFont(fb, 8)
    c.drawRightString(w - MARGEM, 1.2 * cm, f"{c.getPageNumber()} / {total}")
    c.restoreState()


class _Paginas(rl_canvas.Canvas):
    """Canvas que conhece o total de páginas para escrever "n / total" no rodapé."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._estados: list[dict] = []

    def showPage(self):  # noqa: N802 (nome da API do reportlab)
        self._estados.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._estados)
        for estado in self._estados:
            self.__dict__.update(estado)
            _moldura(self, total)
            super().showPage()
        super().save()


def render_pdf(blocos: list[Bloco]) -> bytes:
    buf = io.BytesIO()
    s = settings()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGEM, rightMargin=MARGEM, topMargin=3.45 * cm,
                            bottomMargin=2.5 * cm, title=next((b.texto for b in blocos if b.tipo == "titulo"), ""),
                            author=s.escritorio_razao_social)
    doc.build(_flowables(blocos), canvasmaker=_Paginas)
    return buf.getvalue()


def render_docx(blocos: list[Bloco]) -> bytes:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    vermelho = RGBColor.from_string(VERMELHO.lstrip("#"))
    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name = "Verdana"
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "Verdana")
    st.font.size = Pt(11)
    sec = d.sections[0]
    sec.left_margin = sec.right_margin = Cm(2.2)
    if LOGO.exists():
        sec.header.paragraphs[0].add_run().add_picture(str(LOGO), width=Cm(4.8))

    def add(texto: str, align=WD_ALIGN_PARAGRAPH.JUSTIFY, bold_all=False, size=None, cor=None, destino=None):
        texto = texto.replace("<br/>", "\n")
        p = destino if destino is not None else d.add_paragraph()
        p.alignment = align
        for i, parte in enumerate(texto.split("**")):
            for j, pedaco in enumerate(re.split(r"\*([^*\n]+)\*", parte)):
                r = p.add_run(pedaco)
                r.bold = bold_all or bool(i % 2)
                r.italic = bool(j % 2)
                if size:
                    r.font.size = Pt(size)
                if cor or (i == 1 and not texto.split("**")[0].strip() and align == WD_ALIGN_PARAGRAPH.JUSTIFY):
                    r.font.color.rgb = cor or vermelho
        return p

    def tabela(linhas, cab=False):
        t = d.add_table(rows=0, cols=max(len(r) for r in linhas))
        t.style = "Table Grid"
        for i, row in enumerate(linhas):
            for c, val in zip(t.add_row().cells, row):
                c.text = ""
                add(str(val), WD_ALIGN_PARAGRAPH.LEFT, bold_all=cab and i == 0, destino=c.paragraphs[0])
        d.add_paragraph()

    for b in blocos:
        if b.tipo == "titulo":
            add(b.texto, WD_ALIGN_PARAGRAPH.CENTER, True, 15, vermelho)
        elif b.tipo == "subtitulo":
            add(b.texto.upper(), WD_ALIGN_PARAGRAPH.LEFT, True, cor=vermelho)
        elif b.tipo in ("centro", "aviso"):
            add(b.texto, WD_ALIGN_PARAGRAPH.CENTER, b.tipo == "aviso", cor=vermelho if b.tipo == "aviso" else None)
        elif b.tipo == "pequeno":
            add(b.texto, WD_ALIGN_PARAGRAPH.LEFT, size=8.5)
        elif b.tipo == "assinatura":
            d.add_paragraph()
            add("_" * 45, WD_ALIGN_PARAGRAPH.CENTER)
            add(b.texto, WD_ALIGN_PARAGRAPH.CENTER)
        elif b.tipo == "tabela":
            tabela(b.linhas, "cabecalho" in (b.texto or ""))
        elif b.tipo == "resumo":
            tabela([[f"**{b.texto or 'RESUMO'}**", ""]] + [[r.upper(), v] for r, v in b.linhas], cab=True)
        elif b.tipo == "passos":
            tabela([[str(i), f"**{t}**\n{x}" if x else f"**{t}**"] for i, (t, x) in enumerate(b.linhas, 1)])
        elif b.tipo == "destaque":
            add(b.texto, WD_ALIGN_PARAGRAPH.LEFT)
        elif b.tipo == "espaco":
            d.add_paragraph()
        elif b.tipo == "quebra":
            d.add_page_break()
        elif b.tipo == "recorte":
            add(f"**[INSERIR AQUI: {b.texto}]**", WD_ALIGN_PARAGRAPH.CENTER, cor=vermelho)
        elif b.tipo == "direita":
            add(b.texto, WD_ALIGN_PARAGRAPH.RIGHT)
        else:
            add(b.texto)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- qualificações
# quem representa o contratante (incapaz, menor ou quem outorgou procuração): (no texto, na assinatura)
REPRESENTANTES = {"curador": ("seu(sua) curador(a)", "curador(a)"),
                  "procurador": ("seu(sua) procurador(a)", "procurador(a)"),
                  "pai_mae": ("seu(sua) genitor(a)", "genitor(a)"),
                  "tutor": ("seu(sua) tutor(a)", "tutor(a)")}
# com representante, estes dados do representado podem faltar (bebê sem RG, interditado sem profissão, e-mail
# de quem assina é o do representante)
OPCIONAIS_REPRESENTADO = ("rg", "estado_civil", "profissao", "email")


def representante(c: dict | None) -> dict | None:
    r = (c or {}).get("representante")
    return r if isinstance(r, dict) and r.get("tipo") in REPRESENTANTES else None


def _qualif_pessoa(p: dict, opcionais: tuple = ()) -> str:
    partes = [f"**{_v(p.get('nome_completo')).upper()}**", _v(p.get("nacionalidade") or "brasileiro(a)")]
    for k, modelo in (("estado_civil", "{}"), ("profissao", "{}"), ("rg", "portador(a) da cédula de identidade nº {}")):
        if p.get(k) or k not in opcionais:
            partes.append(modelo.format(_v(p.get(k))))
    partes += [f"inscrito(a) no CPF sob o nº {_v(p.get('cpf'))}",
               f"residente e domiciliado(a) em {_v(p.get('endereco_com_cep'))}"]
    if p.get("email") or "email" not in opcionais:
        partes.append(f"e-mail {_v(p.get('email'))}")
    return ", ".join(partes)


def _qualif_cliente(c: dict) -> str:
    rep = representante(c)
    if not rep:
        return _qualif_pessoa(c)
    doc = f", conforme {rep['documento'].strip().rstrip('.')}" if (rep.get("documento") or "").strip() else ""
    return (f"{_qualif_pessoa(c, OPCIONAIS_REPRESENTADO)}, neste ato representado(a) por "
            f"{REPRESENTANTES[rep['tipo']][0]}, {_qualif_pessoa(rep)}{doc}")


def _assinatura_cliente(c: dict, papel: str) -> str:
    """Linha de assinatura do contratante/outorgante: com representante, quem assina é ele."""
    nome = _v(c.get("nome_completo")).upper()
    rep = representante(c)
    if not rep:
        return f"**{papel}**<br/>{nome}"
    return (f"**{papel}**<br/>{nome}<br/>representado(a) por {REPRESENTANTES[rep['tipo']][1]} "
            f"{_v(rep.get('nome_completo')).upper()}")


def _sociedade() -> str:
    s = settings()
    return (f"**{s.escritorio_razao_social}**, sociedade de advogados inscrita na OAB/SP sob o nº "
            f"{_v(s.escritorio_registro_oab)} e no CNPJ sob o nº {_v(s.escritorio_cnpj)}, com sede na "
            f"{_v(s.escritorio_endereco)}, em {_v(s.escritorio_cidade)}")


def _qualif_escritorio() -> str:
    """Contratado do contrato de honorários: sempre o escritório, nunca a pessoa do advogado."""
    return f"{_sociedade()}, neste ato representada na forma do seu contrato social"


def advogados_procuracao() -> list[tuple[str, str]]:
    s = settings()
    lista = []
    for item in (s.advogados_procuracao or "").split(";"):
        nome, _, oab = item.strip().rpartition(",")
        if nome.strip() and oab.strip():
            lista.append((nome.strip().upper(), oab.strip()))
    return lista or [(s.advogado_nome_completo.upper(), s.advogado_oab)]


def _qualif_outorgados() -> tuple[str, bool]:
    """Procuração: a lei exige outorga aos advogados, indicando a sociedade (EAOAB art. 15, § 3º; CPC art. 105,
    § 3º: nome da sociedade, registro na OAB e endereço completo)."""
    advs = advogados_procuracao()
    nomes = [f"**{n}**, {o}" for n, o in advs]
    juntos = nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
    varios = len(advs) > 1
    return (f"{juntos}, {'advogados integrantes' if varios else 'advogado integrante'} da sociedade {_sociedade()}, onde "
            f"{'recebem' if varios else 'recebe'} intimações"), varios


def pendencias_escritorio() -> list[str]:
    s = settings()
    nomes = {"escritorio_cnpj": "CNPJ", "escritorio_registro_oab": "registro da sociedade na OAB",
             "escritorio_cidade": "cidade da sede/foro"}
    return [v for k, v in nomes.items() if not getattr(s, k)]


# ---------------------------------------------------------------- tipo de serviço
SERVICOS = {"revisional": "ação revisional (o cliente processa o banco)",
            "defesa_execucao": "defesa em ação de execução movida pelo banco",
            "extrajudicial": "negociação extrajudicial, sem processo"}


def tipo_servico(lead_ou_c: dict | None) -> str:
    t = (lead_ou_c or {}).get("tipo_servico")
    return t if t in SERVICOS else "revisional"


def tem_processo(tipo: str | None) -> bool:
    """Laudo e gratuidade da justiça só quando há processo: revisional ou defesa em execução. A procuração vai
    sempre (na negociação extrajudicial, com poderes para negociar com o banco)."""
    return (tipo or "revisional") in ("revisional", "defesa_execucao")


def _ponto(texto: str) -> str:
    """Ponto final só se o texto já não terminar em ponto (ex.: "BANCO PAN S.A.")."""
    return "" if texto.replace("*", "").rstrip().endswith(".") else "."


def _somar_meses(d: date, meses: int) -> date:
    import calendar
    a, m = divmod(d.month - 1 + meses, 12)
    ano, mes = d.year + a, m + 1
    return date(ano, mes, min(d.day, calendar.monthrange(ano, mes)[1]))


def _ultimo_vencimento(vencimento: str | None, n: int) -> str:
    try:
        dia, mes, ano = (int(x) for x in (vencimento or "").split("/"))
        return _somar_meses(date(ano, mes, dia), n - 1).strftime("%d/%m/%Y")
    except ValueError:
        return PREENCHER


# ---------------------------------------------------------------- contrato (modelo do escritório)
def contrato(c: dict, banco: str | None, valor_divida: float | None, vencimento: str | None = None,
             final: bool = False, tipo: str | None = None, processo: str | None = None,
             hon: dict | None = None) -> list[Bloco]:
    """Contrato de honorários no modelo do escritório. final=True: versão para assinatura (sem o aviso de minuta).
    tipo: revisional | defesa_execucao | extrajudicial. hon: honorários validados pelo advogado para o caso."""
    s = settings()
    tipo = tipo if tipo in SERVICOS else "revisional"
    judicial = tem_processo(tipo)
    p = honorarios.plano(valor_divida, hon)
    fixo, pct = p["fixo"], p["exito_pct"]
    parcelado = c.get("forma_pagamento") == "parcelado"
    venc = (lambda k: _ultimo_vencimento(vencimento, k) if vencimento else PREENCHER)  # k-ésimo mês a partir do 1º
    if parcelado and p["entrada_pct"]:  # entrada + saldo em parcelas (padrão do escritório)
        pc = honorarios.parcelamento(p)
        n, e, par = pc["n"], pc["entrada"], pc["parcela"]
        pagamento = (f"sendo {brl(e)} ({extenso_reais(e)}) a título de entrada, com vencimento em {_v(vencimento)}, "
                     f"e o saldo em {n} ({_ate_mil(n)}) parcelas iguais, mensais e sucessivas de {brl(par)} "
                     f"({extenso_reais(par)}), sendo o vencimento da primeira em {venc(2)} e o da última em "
                     f"{venc(n + 1)}")
        valor_ini = f"{brl(fixo)}: entrada de {brl(e)} + {n}x de {brl(par)}"
        if vencimento:
            valor_ini += f" (entrada em {vencimento})"
    elif parcelado and (c.get("parcelas") or 0) > 1:  # validação antiga, sem entrada: parcelas iguais
        n = int(c["parcelas"])
        pagamento = (f"em {n} ({_ate_mil(n)}) parcelas iguais, mensais e sucessivas de {brl(fixo / n)} "
                     f"({extenso_reais(round(fixo / n, 2))}), sendo o vencimento da primeira em {_v(vencimento)} e "
                     f"o da última em {venc(n)}")
        valor_ini = f"{brl(fixo)} em {n}x de {brl(fixo / n)}" + (f" (1ª parcela em {vencimento})" if vencimento else "")
    else:
        pagamento = f"à vista, com vencimento em {_v(vencimento)}"
        valor_ini = f"{brl(fixo)} à vista" + (f" (vencimento em {vencimento})" if vencimento else "")
    cidade = _v(s.escritorio_cidade)
    banco_txt, banco_up = _v(banco), _v(banco).upper()
    proc_txt = f", processo nº {processo}" if processo else ""

    if tipo == "defesa_execucao":
        o_que = f"Sua defesa na ação de execução movida por {banco_txt}, com acompanhamento do processo."
        objeto = (f"**Cláusula 1ª.** O presente contrato tem como objeto a prestação de serviços advocatícios "
                  f"visando à **DEFESA DO CONTRATANTE NA AÇÃO DE EXECUÇÃO** movida por **{banco_up}**{proc_txt}"
                  + ("." if proc_txt else _ponto(banco_up)))
        unico = ("**Parágrafo único.** O objeto específico desta prestação de serviços é apresentar a defesa cabível, "
                 "acompanhar a parte contratante em eventual audiência designada pelo juiz da causa e proceder ao "
                 "acompanhamento do processo.")
    elif tipo == "extrajudicial":
        o_que = f"Negociação da sua dívida com {banco_txt}, sem processo judicial."
        objeto = (f"**Cláusula 1ª.** O presente contrato tem como objeto a prestação de serviços advocatícios de "
                  f"assessoria jurídica para a **NEGOCIAÇÃO EXTRAJUDICIAL** da dívida do CONTRATANTE perante "
                  f"**{banco_up}**, sem o ajuizamento de ação judicial.")
        unico = ("**Parágrafo único.** O objeto específico desta prestação de serviços é analisar o contrato e a "
                 "dívida, apresentar proposta e conduzir a negociação com a instituição financeira. Eventual ação "
                 "judicial não está incluída neste contrato e, se necessária, será contratada à parte.")
    else:
        o_que = f"Ação revisional do seu contrato com {banco_txt}: ajuizamento, audiências e acompanhamento do processo."
        objeto = (f"**Cláusula 1ª.** O presente contrato tem como objeto a prestação de serviços advocatícios visando "
                  f"à propositura de **AÇÃO REVISIONAL DE CONTRATO** a ser movida em desfavor de **{banco_up}**"
                  + _ponto(banco_up))
        unico = ("**Parágrafo único.** O objeto específico desta prestação de serviços é ajuizar a demanda, acompanhar "
                 "a parte contratante em eventual audiência designada pelo juiz da causa e proceder ao "
                 "acompanhamento do processo.")
    if judicial:
        atos = ("DOS ATOS PROCESSUAIS", "**Cláusula 3ª.** A gestão do processo correrá por conta e responsabilidade "
                "do CONTRATADO, podendo, se necessário, substabelecer os poderes que lhe foram conferidos pelo "
                "CONTRATANTE a outro advogado.")
        despesas = ("**Cláusula 4ª.** Caberá ao CONTRATANTE, se necessário, o pagamento das custas judiciais, em caso "
                    "de indeferimento do benefício da gratuidade da justiça.")
        custas = ("Custas do processo", "Pedimos a justiça gratuita. Você só paga custas se o pedido for negado.")
        acordo = "havendo acordo entre as partes litigantes ou sentença"
        quitacao = "por acordo ou liquidação de sentença"
        momento = "na data da celebração do acordo ou do trânsito em julgado"
    else:
        atos = ("DA CONDUÇÃO DO SERVIÇO", "**Cláusula 3ª.** A condução da negociação correrá por conta e "
                "responsabilidade do CONTRATADO, que poderá, se necessário, contar com outros advogados.")
        despesas = ("**Cláusula 4ª.** Caberá ao CONTRATANTE o pagamento de eventuais despesas extrajudiciais, como "
                    "custas de cartório e de notificação, se necessárias.")
        custas = ("Despesas", "Só eventuais custos de cartório ou notificação, se forem necessários.")
        acordo = "havendo acordo com a instituição financeira"
        quitacao = "por acordo"
        momento = "na data da celebração do acordo"

    blocos = [
        Bloco("aviso", "MINUTA GERADA AUTOMATICAMENTE - REVISAR ANTES DE ENVIAR PARA ASSINATURA"),
        Bloco("titulo", "CONTRATO DE PRESTAÇÃO DE SERVIÇOS ADVOCATÍCIOS"),
        Bloco("resumo", "RESUMO DO CONTRATO", [
            ["O que fazemos", o_que],
            ["Honorários iniciais", valor_ini],
            ["Honorários de êxito", f"{pct:g}% sobre a economia obtida: a dívida de hoje ({brl(valor_divida)}) "
                                    "menos o valor pago ao final. Sem economia, não há êxito."],
            list(custas),
            ["Acordo direto", "Se você fizer acordo com o banco ou desistir, os honorários continuam devidos."],
            ["Atraso", "Multa de 10%, juros de 1% ao mês e correção pelo IGP-M."],
            ["Cancelamento", "Por escrito, com 30 dias de aviso. Os valores combinados continuam devidos."],
            ["Resultado", "O advogado trabalha com toda a diligência, mas nenhum advogado pode garantir resultado."],
        ]),
        Bloco("pequeno", "Este resumo facilita a leitura. Em caso de dúvida, valem as cláusulas abaixo."),
        Bloco("texto", f"**CONTRATANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**CONTRATADO:** {_qualif_escritorio()}."),
        Bloco("texto", "As partes acima identificadas têm, entre si, justo e acertado o presente Contrato de "
                       "Honorários Advocatícios, que se regerá pelas cláusulas e pelas condições a seguir descritas."),
        Bloco("subtitulo", "DO OBJETO DO CONTRATO"),
        Bloco("texto", objeto),
        Bloco("texto", unico),
        Bloco("subtitulo", "DAS ATIVIDADES"),
        Bloco("texto", "**Cláusula 2ª.** O CONTRATADO deverá praticar todos os atos relacionados ao exercício da "
                       "advocacia, obrigações tipicamente de meio, particularmente aqueles constantes no Estatuto da "
                       "Ordem dos Advogados do Brasil, assim como o que for especificado na outorga da procuração, "
                       "com a diligência habitual que se presume da atuação profissional."),
        Bloco("subtitulo", atos[0]),
        Bloco("texto", atos[1]),
        Bloco("subtitulo", "DAS DESPESAS"),
        Bloco("texto", despesas),
        Bloco("subtitulo", "DOS HONORÁRIOS"),
        Bloco("texto", f"**Cláusula 5ª.** O CONTRATANTE, como contraprestação aos serviços jurídicos prestados, "
                       f"pagará ao CONTRATADO o valor de **{brl(fixo)} ({extenso_reais(fixo)})**, {pagamento}."),
        Bloco("texto", "**Subcláusula 1ª.** O pagamento dos valores ajustados nesta cláusula será feito por boleto "
                       "bancário, PIX ou cartão de crédito, conforme cobrança emitida pelo CONTRATADO."),
        Bloco("texto", f"**Subcláusula 2ª.** Consigna-se que, nesta data, o valor nominal da dívida do CONTRATANTE "
                       f"perante o banco adverso corresponde a **{brl(valor_divida)}** "
                       f"({extenso_reais(valor_divida) if valor_divida else PREENCHER})."),
        Bloco("texto", f"**Subcláusula 3ª.** Ao final, {acordo}, caberá ainda ao CONTRATANTE o pagamento de "
                       f"**{pct:g}% ({_ate_mil(int(pct))} por cento)** sobre a vantagem auferida, que será medida pela "
                       f"subtração do valor nominal da dívida (indicado na Subcláusula 2ª) pelo valor efetivamente pago "
                       f"para a quitação da dívida, {quitacao}. Estes honorários são devidos {momento} e poderão ser "
                       f"parcelados mediante ajuste entre as partes."),
        Bloco("texto", "**Cláusula 6ª.** Os honorários de sucumbência pertencem ao CONTRATADO e não se confundem com "
                       "os honorários contratuais aqui tratados."),
        Bloco("texto", "**Parágrafo único.** Caso haja morte ou incapacidade civil do CONTRATADO, seus sucessores ou "
                       "representante legal receberão os honorários na proporção do trabalho realizado."),
        Bloco("texto", "**Cláusula 7ª.** Havendo acordo entre o CONTRATANTE e a parte contrária ou desistência pelo "
                       "CONTRATANTE, este fato não prejudicará o recebimento de todos os honorários contratados e da "
                       "sucumbência, se houver, pelo CONTRATADO."),
        Bloco("texto", "**Cláusula 8ª.** As partes estabelecem que o atraso no pagamento dos honorários ensejará multa "
                       "de 10% (dez por cento) sobre o valor devido, juros de mora de 1% (um por cento) ao mês e "
                       "atualização monetária pelo IGP-M."),
        Bloco("texto", "**Parágrafo primeiro.** Caso a mora seja superior a 30 (trinta) dias, é facultado ao "
                       "CONTRATADO rescindir este contrato de pleno direito, independentemente de qualquer medida "
                       "judicial ou extrajudicial, considerando-se vencidas as demais obrigações vincendas, que serão "
                       "exigidas de imediato."),
        Bloco("texto", "**Parágrafo segundo.** Havendo a necessidade de propor-se ação judicial para cobrança dos "
                       "honorários aqui estabelecidos, o valor principal será atualizado monetariamente pelo IGP-M, com "
                       "acréscimo de juros de 1% ao mês, multa de 10% sobre o valor a ser executado e honorários "
                       "advocatícios de 20% sobre o valor cobrado naquela demanda."),
        Bloco("subtitulo", "DA VIGÊNCIA E DA RESCISÃO"),
        Bloco("texto", "**Cláusula 9ª.** Este contrato tem vigência até o adimplemento das obrigações ajustadas e pode "
                       "ser rescindido a qualquer tempo por qualquer das partes, mediante aviso prévio de 30 (trinta) "
                       "dias, por escrito e com comprovante de entrega."),
        Bloco("texto", "**Subcláusula 1ª.** Na hipótese de rescisão antecipada pelo CONTRATANTE, este deverá pagar "
                       "todos os valores pactuados neste contrato, bem como, para os valores pro êxito, um percentual "
                       "correspondente à parcela do serviço que foi executada pelo CONTRATADO, nunca inferior a 50% "
                       "(cinquenta por cento) do total. Em nenhum caso os valores já recebidos pelo CONTRATADO serão "
                       "devolvidos ao CONTRATANTE."),
        Bloco("texto", "**Subcláusula 2ª.** Na hipótese de rescisão antecipada pelo CONTRATADO, haverá cobrança de "
                       "honorários proporcionais aos serviços prestados."),
        Bloco("subtitulo", "DA RESPONSABILIDADE"),
        Bloco("texto", "**Cláusula 10ª.** O CONTRATADO não será responsabilizado por quaisquer danos que sobrevierem "
                       "das demandas que patrocinar, cabendo-lhe tão somente o emprego diligente de seus "
                       "conhecimentos, meios e técnicas para a defesa dos interesses do CONTRATANTE, **inexistindo "
                       "qualquer garantia de resultado**."),
        Bloco("texto", "**Cláusula 11ª.** O CONTRATADO não será responsabilizado caso resultem danos por não tomar "
                       "conhecimento de informações e documentos substanciais para a sua atividade ou em decorrência "
                       "da impossibilidade de contato com o CONTRATANTE, que deverá manter atualizadas quaisquer "
                       "informações relevantes para a demanda, bem como as informações cadastrais fornecidas."),
        Bloco("texto", "**Cláusula 12ª.** É obrigação do CONTRATANTE, sempre que solicitado, entregar, fornecer ou "
                       "disponibilizar ao CONTRATADO todos os documentos necessários, provas, informações e subsídios, "
                       "em tempo hábil, para que este possa cumprir o objeto do presente contrato. Qualquer omissão ou "
                       "negligência por parte do CONTRATANTE será de sua inteira responsabilidade, caso advenha algum "
                       "prejuízo a seus interesses."),
        Bloco("subtitulo", "DO FORO"),
        Bloco("texto", f"**Cláusula 13ª.** Para dirimir quaisquer controvérsias oriundas deste contrato, as partes "
                       f"elegem o foro da comarca de {cidade}."),
        Bloco("texto", "Por estarem assim justos e contratados, firmam o presente instrumento, inclusive por meio "
                       "de assinatura eletrônica, nos termos do art. 10, § 2º, da MP 2.200-2/2001."),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "CONTRATANTE")),
        Bloco("assinatura", f"**CONTRATADO**<br/>{s.escritorio_razao_social}"),
    ]
    return blocos[1:] if final else blocos


# ---------------------------------------------------------------- procuração (modelo do escritório)
def procuracao(c: dict, banco: str | None, final: bool = False, tipo: str | None = None,
               processo: str | None = None) -> list[Bloco]:
    """Vai em todos os casos: ad judicia (revisional, defesa em execução) ou para negociar (extrajudicial)."""
    s = settings()
    tipo = tipo if tipo in SERVICOS else "revisional"
    cidade = _v(s.escritorio_cidade)
    outorgados, varios = _qualif_outorgados()
    banco_up = _v(banco).upper()
    lhe = "os OUTORGADOS seus procuradores; onde estes se apresentarem, outorgando-lhes" if varios else \
        "o OUTORGADO seu procurador; onde este se apresentar, outorgando-lhe"
    if tipo == "extrajudicial":
        return _procuracao_extrajudicial(c, banco_up, lhe, outorgados, varios, cidade, final)
    if tipo == "defesa_execucao":
        acao = "junto à ação em que é executado(a)"
        extras = "transigir, desistir, reconvir, discordar, ratificar, retificar, receber quantias e intimações, " \
                 "dar quitação, opor embargos à execução, propor pedido contraposto"
        fim = (f"na **AÇÃO DE EXECUÇÃO** movida por **{banco_up}**"
               + (f", processo nº {processo}" if processo else ""))
    else:
        acao = f"junto à ação a ser proposta em face de {banco_up}"
        extras = "transigir, desistir, discordar, ratificar, retificar, receber quantias e intimações, dar quitação"
        fim = f"na **AÇÃO DE REVISÃO DE CONTRATO** a ser movida em desfavor de **{banco_up}**"
    poderes = (f"**PODERES:** O OUTORGANTE nomeia e constitui {lhe} os necessários poderes para representá-lo, em "
               f"juízo ou fora dele, {acao}, podendo, nesta ação, tudo praticar, requerer e assinar, com poderes para "
               f"{extras}, acompanhar quaisquer recursos em todos os termos ou instâncias, responder perante "
               f"qualquer repartição pública ou privada, autarquia ou órgão federal, estadual ou municipal no que se "
               f"refere a esta ação em específico, e ainda praticar todos os demais atos que se fizerem necessários "
               f"ao integral cumprimento do presente mandato, para o que confere os mais amplos poderes, bem como os "
               f"contidos na cláusula *ad judicia*, podendo, ainda, substabelecer, no todo ou em parte, com ou sem "
               f"reserva, os poderes ora conferidos, que se destinam especialmente à representação do OUTORGANTE "
               f"{fim}{_ponto(fim)}")
    blocos = [
        Bloco("aviso", "MINUTA GERADA AUTOMATICAMENTE - REVISAR ANTES DE ENVIAR PARA ASSINATURA"),
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", poderes),
        Bloco("subtitulo", "DECLARAÇÃO DE HIPOSSUFICIÊNCIA ECONÔMICA"),
        Bloco("texto", _declaracao_hipossuficiencia(c)),
        Bloco("centro", "Por ser esta a expressão da verdade, assino a presente."),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "OUTORGANTE")),
    ]
    return blocos[1:] if final else blocos


def _declaracao_hipossuficiencia(c: dict) -> str:
    inicio = ("Sob as penas da lei e para que produza seus jurídicos e legais efeitos, atendendo ao disposto nos arts. "
              "98 e 99 do Código de Processo Civil, especialmente para obter os benefícios da gratuidade da justiça, ")
    fim = ("pagar custas processuais, honorários advocatícios e valores de depósito recursal sem prejuízo do seu "
           "sustento e do de sua família, sendo, desta forma, considerado(a) juridicamente necessitado(a), e requeiro, "
           "portanto, o deferimento da gratuidade da justiça.")
    if rep := representante(c):
        return (inicio + f"**DECLARO**, na qualidade de {REPRESENTANTES[rep['tipo']][1]} do OUTORGANTE, que ele(a) "
                "não dispõe de rendimentos suficientes que lhe permitam " + fim)
    return (inicio + "**DECLARO** que não disponho de rendimentos suficientes que me permitam "
            + fim.replace("do seu sustento e do de sua família", "do meu sustento e do de minha família"))


def _procuracao_extrajudicial(c: dict, banco_up: str, lhe: str, outorgados: str, varios: bool, cidade: str,
                              final: bool) -> list[Bloco]:
    """Negociação sem processo: poderes para negociar e obter documentos do banco (inclusive sob sigilo)."""
    poderes = (f"**PODERES:** O OUTORGANTE nomeia e constitui {lhe} os necessários poderes para representá-lo "
               f"extrajudicialmente perante **{banco_up}** e perante quaisquer instituições financeiras, "
               "administradoras de cartão de crédito, empresas de cobrança e de recuperação de crédito, órgãos de "
               "proteção ao crédito (SPC, Serasa, Boa Vista e congêneres), tabelionatos de protesto, Banco Central do "
               "Brasil, Procon, plataforma consumidor.gov.br e demais repartições públicas ou privadas, podendo "
               "negociar, propor, aceitar e recusar acordos, transigir, renegociar dívidas, firmar termos de acordo e "
               "de renegociação, solicitar e receber cópias de contratos, extratos, faturas, planilhas de evolução do "
               "débito e demais documentos, inclusive os protegidos por sigilo bancário (Lei Complementar nº "
               "105/2001), requerer informações, apresentar reclamações, notificações e contranotificações, receber "
               "quantias e dar quitação, e praticar todos os demais atos necessários ao integral cumprimento do "
               "presente mandato, podendo, ainda, substabelecer, no todo ou em parte, com ou sem reserva, os poderes "
               "ora conferidos, que se destinam especialmente à negociação extrajudicial das dívidas do OUTORGANTE "
               f"com **{banco_up}**{_ponto(banco_up)}")
    blocos = [
        Bloco("aviso", "MINUTA GERADA AUTOMATICAMENTE - REVISAR ANTES DE ENVIAR PARA ASSINATURA"),
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", poderes),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "OUTORGANTE")),
    ]
    return blocos[1:] if final else blocos


def pendentes(blocos: list[Bloco]) -> bool:
    """True se ainda há algum [PREENCHER] no documento."""
    return any(PREENCHER in (b.texto or "") or PREENCHER in str(b.linhas or "") for b in blocos)


# ---------------------------------------------------------------- análise de documentos
def _limpo(t) -> str:
    return " ".join(str(t or "").replace("**", "").split())


def _pct(x) -> str:
    return f"{float(x):.2f}%".replace(".", ",")


def _linha_taxa(lead: dict) -> str | None:
    """Comparação da taxa com a média do Banco Central (números calculados pelo sistema, não pela IA)."""
    taxa, media, mult = lead.get("taxa_contrato_am"), lead.get("media_bacen_am"), lead.get("multiplo_da_media")
    if not (taxa and media):
        return None
    mes = lead.get("mes_referencia_bacen") or lead.get("mes_contratacao") or "do mês da contratação"
    if mult and mult >= 1.1:
        return (f"A taxa do seu contrato é de **{_pct(taxa)} ao mês**. A taxa média do Banco Central para esse tipo "
                f"de contrato, na referência {mes}, era de **{_pct(media)} ao mês**: a sua taxa é "
                f"**{f'{mult:.1f}'.replace('.', ',')} vezes** a média do mercado.")
    return (f"A taxa do seu contrato ({_pct(taxa)} ao mês) está próxima da média do Banco Central ({_pct(media)} ao "
            f"mês, referência {mes}). Por isso, o foco da análise fica nas demais cobranças.")


def _achados_tabela(achados: list[dict]) -> list[list[str]]:
    linhas = []
    for a in achados or []:
        item = _limpo(a.get("item"))
        if not item:
            continue
        onde = _limpo(a.get("onde"))
        linhas.append([item + (f" ({onde})" if onde else ""), brl(a["valor"]) if a.get("valor") else "valor a conferir"])
    return linhas


def parecer_interno(lead: dict, analise: dict) -> list[Bloco]:
    """Parecer preliminar para o advogado que vai conduzir o caso (uso interno)."""
    c = lead.get("contratante") or {}
    nome = _limpo(c.get("nome_completo") or lead.get("nome")) or "Lead sem nome"
    dados = [[rot, val] for rot, val in (
        ("Banco / parte contrária", _limpo(lead.get("banco") or lead.get("parte_contraria"))),
        ("Modalidade", MODALIDADES.get(lead.get("modalidade") or "", _limpo(lead.get("modalidade")))),
        ("Contratação", _limpo(lead.get("mes_contratacao"))),
        ("Valor financiado", brl(lead["valor_financiado"]) if lead.get("valor_financiado") else ""),
        ("Parcela / prazo", " / ".join(x for x in (brl(lead["parcela"]) if lead.get("parcela") else "",
                                                   f"{lead['n_parcelas']} meses" if lead.get("n_parcelas") else "")
                                       if x)),
        ("Parcelas pagas", _limpo(lead.get("parcelas_pagas"))),
        ("Dívida atual informada", brl(lead["valor_divida_atual"]) if lead.get("valor_divida_atual") else ""),
        ("Em dia?", {True: "sim", False: "não"}.get(lead.get("em_dia"), "")),
    ) if val]
    blocos = [
        Bloco("aviso", "USO INTERNO - ANÁLISE GERADA PELA IA A PARTIR DOS DOCUMENTOS ENVIADOS PELO LEAD. CONFERIR "
                       "COM O ORIGINAL ANTES DE QUALQUER USO."),
        Bloco("titulo", "PARECER PRELIMINAR"),
        Bloco("texto", f"**Cliente/lead:** {nome}<br/>**Documentos analisados:** "
                       f"{'; '.join(_limpo(d) for d in analise.get('documentos_analisados') or []) or '-'}<br/>"
                       f"**Legibilidade:** {'boa' if analise.get('legivel') else 'RUIM - números podem estar errados'}"),
    ]
    if dados:
        blocos += [Bloco("subtitulo", "1. DADOS DO CONTRATO"), Bloco("tabela", linhas=dados)]
    if (t := _linha_taxa(lead)):
        blocos += [Bloco("subtitulo", "2. TAXA X MÉDIA DO BANCO CENTRAL"), Bloco("texto", t)]
    if (tab := _achados_tabela(analise.get("achados"))):
        blocos += [Bloco("subtitulo", "3. COBRANÇAS E CLÁUSULAS ENCONTRADAS"), Bloco("tabela", linhas=tab)]
        obs = [f"**{_limpo(a.get('item'))}:** {_limpo(a.get('observacao_tecnica'))}"
               for a in analise.get("achados") or [] if _limpo(a.get("observacao_tecnica"))]
        blocos += [Bloco("texto", o) for o in obs]
    for n, (chave, titulo) in enumerate((("pontos_de_atencao", "PONTOS DE ATENÇÃO E RISCOS"),
                                         ("teses_sugeridas", "TESES A AVALIAR"),
                                         ("documentos_faltantes", "DOCUMENTOS QUE FALTAM")), start=4):
        itens = [_limpo(x) for x in analise.get(chave) or [] if _limpo(x)]
        if itens:
            blocos += [Bloco("subtitulo", f"{n}. {titulo}"), Bloco("texto", "<br/>".join(f"- {x}" for x in itens))]
    if _limpo(analise.get("resumo_para_advogado")):
        blocos += [Bloco("subtitulo", "7. RESUMO"), Bloco("texto", _limpo(analise["resumo_para_advogado"]))]
    return blocos


def analise_para_lead(lead: dict, analise: dict) -> list[Bloco] | None:
    """Análise preliminar enviada ao lead quando a própria Dani conduz a venda. Só fatos do documento, sem
    conclusão jurídica nem promessa de resultado. None se não houver nada concreto para mostrar."""
    taxa = _linha_taxa(lead)
    tab = _achados_tabela([a for a in analise.get("achados") or [] if a.get("valor")])
    if not (taxa or tab):
        return None
    nome = _limpo((lead.get("contratante") or {}).get("nome_completo") or lead.get("nome"))
    blocos = [Bloco("titulo", "ANÁLISE PRELIMINAR DO SEU CONTRATO")]
    if nome:
        blocos.append(Bloco("centro", f"Preparada para **{nome}**"))
    docs = "; ".join(_limpo(d) for d in analise.get("documentos_analisados") or [])
    blocos.append(Bloco("texto", "Analisamos os documentos que você nos enviou e separamos abaixo os pontos que "
                                 "chamaram a atenção."))
    if docs:
        blocos.append(Bloco("pequeno", f"Documentos analisados: {docs}."))
    if taxa:
        blocos += [Bloco("subtitulo", "Taxa de juros"), Bloco("texto", taxa)]
    if tab:
        blocos += [Bloco("subtitulo", "Cobranças identificadas no contrato"), Bloco("tabela", linhas=tab)]
    blocos += [
        Bloco("subtitulo", "O que isso significa"),
        Bloco("texto", "Esses pontos podem ser questionados, conforme o caso. A confirmação e a estratégia ficam com o "
                       "advogado, depois da análise completa dos documentos. O escritório negocia com o banco o tempo "
                       "todo: antes e, se for necessário entrar com o processo, também durante ele."),
        Bloco("texto", "Esta é uma análise preliminar, feita a partir dos documentos enviados, e não representa "
                       "garantia de resultado."),
    ]
    return blocos


# ---------------------------------------------------------------- proposta
def _iniciais_proposta(p: dict) -> str:
    pc = honorarios.parcelamento(p)
    if p["entrada_pct"]:
        return (f"**{brl(p['fixo'])}** à vista ou **{p['entrada_pct']:g}% de entrada ({brl(pc['entrada'])}) + "
                f"{pc['n']}x de {brl(pc['parcela'])}**")
    if pc["n"] > 1:
        return f"**{brl(p['fixo'])}** à vista ou em até **{pc['n']}x de {brl(pc['parcela'])}**"
    return f"**{brl(p['fixo'])}** à vista"


def proposta(lead: dict, valor_divida: float | None) -> list[Bloco]:
    """Proposta de honorários em visual law. Valores vêm só da configuração; nada é estimado pela IA."""
    s = settings()
    p = honorarios.plano(valor_divida, lead.get("honorarios"))
    fixo, pct = p["fixo"], p["exito_pct"]
    nome = _limpo((lead.get("contratante") or {}).get("nome_completo") or lead.get("nome"))
    banco = _limpo(lead.get("banco")).rstrip(".") or "o banco"
    caso = [[rot, val] for rot, val in (
        ("Banco", _limpo(lead.get("banco"))),
        ("Tipo de contrato", MODALIDADES.get(lead.get("modalidade") or "", _limpo(lead.get("modalidade")))),
        ("Dívida atual informada", brl(valor_divida) if valor_divida else ""),
    ) if val]
    blocos = [Bloco("titulo", "PROPOSTA DE HONORÁRIOS"),
              Bloco("centro", f"{f'Preparada para **{nome}**  ·  ' if nome else ''}{data_extenso()}")]
    if caso:
        blocos += [Bloco("subtitulo", "Seu caso"), Bloco("tabela", linhas=caso)]
    if (t := _linha_taxa(lead)):
        blocos.append(Bloco("destaque", t))
    exito_parc = (f", que também pode ser parcelado em até {s.exito_parcelas_max}x" if s.exito_parcelas_max > 1
                  else ", que também pode ser parcelado")
    blocos += [
        Bloco("subtitulo", "O que o escritório faz por você"),
        Bloco("passos", linhas=[
            ["Análise completa", "Conferimos juros, tarifas e seguros do contrato, com cálculo comparado à taxa "
                                 "média do Banco Central."],
            {"defesa_execucao": ["Defesa na execução", f"Apresentamos a sua defesa no processo movido por {banco}."],
             "extrajudicial": ["Negociação sem processo", f"Conduzimos a negociação da sua dívida com {banco}."]}
            .get(tipo_servico(lead), ["Ação revisional", f"Entramos com a ação para revisar o seu contrato com {banco}."]),
            *([["Negociação", "Negociamos com o banco antes e durante o processo, buscando o melhor acordo para "
                               "você."]] if tem_processo(tipo_servico(lead)) else []),
            ["Acompanhamento", "Notícias do caso por aqui mesmo, no WhatsApp."],
        ]),
        Bloco("subtitulo", "Investimento"),
        Bloco("resumo", "HONORÁRIOS", [
            ["Iniciais", _iniciais_proposta(p)],
            ["De êxito", f"**{pct:g}% sobre a economia** que o caso gerar{exito_parc}. "
                         "Sem economia, não há êxito."],
            ["Custas", "Pedimos a justiça gratuita. Custas só se o pedido for negado."
             if tem_processo(tipo_servico(lead)) else "Sem custas de processo."],
        ]),
        Bloco("destaque", "**Como se calcula a economia:** é o valor que o banco cobra hoje menos o valor que você "
                          "efetivamente pagar ao final, por acordo ou por decisão judicial. *Exemplo hipotético, só "
                          "para entender a conta:* se o banco cobra R$ 50.000,00 e ao final o valor a pagar fica em "
                          f"R$ 20.000,00, a economia é de R$ 30.000,00 e o êxito, de {brl(30000 * pct / 100)}."),
        Bloco("subtitulo", "Próximos passos"),
        Bloco("passos", linhas=[
            ["Você aceita a proposta", "É só responder aqui no WhatsApp."],
            ["Assina o contrato pelo celular", "Assinatura eletrônica, em poucos minutos."],
            ["Faz o pagamento", "Pix, boleto ou cartão de crédito."],
            ["Envia os documentos", "E o escritório começa o seu caso."],
        ]),
        Bloco("pequeno", f"Proposta válida por {s.validade_proposta_dias} dias. A advocacia é atividade de meio: o "
                         "escritório se compromete com um trabalho diligente, sem garantia de resultado. "
                         f"{s.escritorio_razao_social}, sociedade de advogados inscrita na OAB/SP sob o nº "
                         f"{s.escritorio_registro_oab}, CNPJ {s.escritorio_cnpj}."),
    ]
    return blocos


# ---------------------------------------------------------------- pré-laudo
def calcular_laudo(lead: dict, media_am: float | None, mes_ref: str | None) -> dict | None:
    pv, pmt, n = lead.get("valor_financiado"), lead.get("parcela"), lead.get("n_parcelas")
    if not (pv and pmt and n and media_am):
        return None
    pagas = int(lead.get("parcelas_pagas") or 0)
    taxa_real = bacen.taxa_implicita_mensal(pv, pmt, int(n))
    i = media_am / 100
    pmt_media = round(pv * i / (1 - (1 + i) ** -int(n)), 2)
    exc_parc = round(pmt - pmt_media, 2)
    return {
        "valor_financiado": pv, "parcela": pmt, "n": int(n), "pagas": pagas,
        "taxa_contratada_am": lead.get("taxa_mensal_contrato"),
        "taxa_real_am": taxa_real, "taxa_real_aa": bacen.mensal_para_anual(taxa_real),
        "media_am": media_am, "media_aa": bacen.mensal_para_anual(media_am), "mes_ref": mes_ref,
        "serie": bacen.SERIES.get(lead.get("modalidade") or ""),
        "pmt_media": pmt_media, "excesso_parcela": exc_parc,
        "excesso_total": round(exc_parc * int(n), 2),
        "pago_a_maior": round(exc_parc * pagas, 2),
        "pago_a_maior_dobro": round(exc_parc * pagas * 2, 2),
        "a_excluir": round(exc_parc * (int(n) - pagas), 2),
        "multiplo": round(taxa_real / media_am, 2) if media_am else None,
    }


def pre_laudo(lead: dict, r: dict, tipo: str | None = None) -> list[Bloco]:
    """Laudo de cálculo (parecer técnico) no modelo do escritório. Os números são calculados pelo sistema; os recortes
    de tela (contrato, Calculadora do Cidadão, SGS) ficam marcados para o advogado inserir no DOCX."""
    s = settings()
    c = lead.get("contratante") or {}
    nome = _v(c.get("nome_completo") or lead.get("nome")).upper()
    banco = _v(lead.get("banco")).upper()
    defesa = tipo == "defesa_execucao"
    pct = lambda x: f"{x:.2f}%".replace(".", ",") if x is not None else PREENCHER  # noqa: E731
    modalidade = MODALIDADES.get(lead.get("modalidade") or "", PREENCHER)
    significativa = (r["multiplo"] or 0) >= 1.25
    pp = r["taxa_real_aa"] - r["media_aa"]
    cidade = _v(s.escritorio_cidade)
    pagas, n = r["pagas"], r["n"]
    taxa_ctr = r["taxa_contratada_am"]
    conclusoes = [
        (f"A taxa de juros cobrada realmente no contrato foi **SIGNIFICATIVAMENTE SUPERIOR** à taxa média de mercado "
         f"divulgada pelo Banco Central, ficando **{pct(pp).replace('%', '')} pontos percentuais** a maior "
         f"({pct(r['taxa_real_aa'])} - {pct(r['media_aa'])} = {pct(pp)}), o que é considerado pela jurisprudência "
         f"como taxa abusiva;") if significativa else
        (f"A taxa de juros cobrada realmente no contrato ficou {pct(pp).replace('%', '')} pontos percentuais acima "
         f"da taxa média de mercado divulgada pelo Banco Central ({pct(r['taxa_real_aa'])} - {pct(r['media_aa'])});"),
        f"O cálculo da revisão utilizou-se dos juros de {pct(r['media_aa'])} ao ano e {pct(r['media_am'])} ao mês, em "
        f"consonância com a taxa média de mercado do BACEN para o período da contratação;",
        f"O mencionado cálculo atestou um excesso cobrado de **{brl(r['excesso_total'])}** na origem do contrato a "
        f"título de juros remuneratórios;",
    ]
    if pagas:
        conclusoes += [
            f"Considerando que {pagas} parcelas já foram quitadas, e considerando ainda que o excesso por parcela foi "
            f"de {brl(r['excesso_parcela'])}, é correto concluir que o banco deve ressarcir ao consumidor o valor de "
            f"{brl(r['pago_a_maior'])}, o que, à luz do que dispõe o artigo 42, parágrafo único, do CDC, deve ocorrer "
            f"de forma dobrada, perfazendo a monta de **{brl(r['pago_a_maior_dobro'])}**;",
            f"Considerando que o consumidor já pagou {brl(r['pago_a_maior'])} do excesso de {brl(r['excesso_total'])} "
            f"cobrado de forma irregular desde a constituição do contrato, além de devolver o valor pago (ou compensar "
            f"do saldo ainda devedor), deve ocorrer a revisão do contrato para declarar o excesso e extirpar do pacto a "
            f"diferença, a saber: **{brl(r['a_excluir'])}**;",
        ]
    conclusoes.append(
        "Por fim, acolhidos os embargos para, na forma desta análise técnica, revisar o contrato e excluir a cobrança "
        "dos encargos abusivos demonstrados nas alíneas acima, o valor executado deve ser recalculado, com a exclusão "
        "do excesso apurado." if defesa else
        "Por fim, havendo a procedência da ação para, na forma desta análise técnica, revisar o contrato e excluir a "
        "cobrança dos encargos abusivos demonstrados nas alíneas acima, deve ocorrer o reparcelamento do saldo devedor "
        "pelo mesmo prazo ainda faltante, nas mesmas datas ajustadas no contrato original.")
    return [
        Bloco("aviso", "MINUTA DE LAUDO GERADA AUTOMATICAMENTE - CONFERIR OS NÚMEROS NA CALCULADORA DO CIDADÃO (BACEN), "
                       "INSERIR OS RECORTES INDICADOS E REVISAR ANTES DE JUNTAR AO PROCESSO"),
        Bloco("texto", f"**{'Embargante' if defesa else 'Autor(a)'}:** {nome}<br/>"
                       f"**{'Embargado' if defesa else 'Demandado'}:** {banco}<br/>**Objeto:** Analisar a taxa de juros"),
        Bloco("espaco", "150"),
        Bloco("titulo", "PARECER TÉCNICO"),
        Bloco("centro", f"Contrato nº {_v(lead.get('numero_contrato'))}"),
        Bloco("espaco", "150"),
        Bloco("direita", f"{cidade}, {data_extenso()}."),
        Bloco("quebra"),
        Bloco("subtitulo", "1. Introdução"),
        Bloco("texto", "Trata-se de documento técnico que se propõe a analisar de forma isolada a correção e a legalidade "
                       f"da taxa de juros remuneratórios pactuada no contrato nº {_v(lead.get('numero_contrato'))}. Para "
                       "tanto, dividiu-se a análise em quatro tópicos: no primeiro, procurou-se identificar a taxa que "
                       "foi ajustada no contrato, demonstrando-se através de recorte do instrumento e da juntada em "
                       "anexo de seu conteúdo integral; no segundo, operou-se o cálculo da taxa de juros junto à "
                       "Calculadora do Cidadão do BACEN para conferir a correção da taxa pactuada na cédula contratual; "
                       "no terceiro, procurou-se identificar a taxa média de mercado do BACEN, também demonstrada "
                       "através de recorte e com referência da fonte de consulta; e, no quarto, apresentou-se o recálculo "
                       "do financiamento aplicando a taxa média de mercado (considerada como parâmetro pelo REsp nº "
                       "1.061.530/RS) sobre o valor tomado de crédito pelo consumidor no caso concreto. Ao final, "
                       "apresentaram-se os pontos conclusivos da análise."),
        Bloco("subtitulo", "2. Taxa de juros remuneratórios fixada no contrato"),
        Bloco("texto", "A taxa de juros remuneratórios está indicada no contrato (instrumento que vai anexo na "
                       "íntegra). A referida taxa está acompanhada do seu equivalente pelo CET, mas, para fins deste "
                       "cálculo, levou-se em consideração o encargo aplicado na sua forma simples."),
        Bloco("texto", (f"No recorte da cédula demonstrado abaixo, comprova-se o ajuste da taxa em **{pct(taxa_ctr)} ao "
                        f"mês** e **{pct(bacen.mensal_para_anual(taxa_ctr))} ao ano**:") if taxa_ctr else
                       f"No recorte da cédula demonstrado abaixo, comprova-se o ajuste da taxa em {PREENCHER} ao mês e "
                       f"{PREENCHER} ao ano:"),
        Bloco("recorte", "Recorte do contrato com a taxa de juros mensal e anual e o CET"),
        Bloco("texto", "Conforme o entendimento exarado no REsp paradigma nº 1.061.530/RS, de relatoria da Ministra "
                       "Nancy Andrighi, a taxa de juros remuneratórios, para não ser considerada abusiva, deve guardar "
                       "equiparação com a taxa média de mercado publicada mês a mês pelo Banco Central do Brasil. "
                       "Admite-se uma tolerância em caso de a referida taxa contratual ser superior. No entanto, refere o "
                       "mencionado precedente que, quando a taxa pactuada ultrapassar significativamente a taxa média de "
                       "mercado, torna-se possível a revisão do contrato."),
        Bloco("subtitulo", "3. Taxa de juros realmente praticada no contrato"),
        Bloco("texto", "A taxa de juros remuneratórios indicada no contrato é virtual, ou seja, nem sempre guarda relação "
                       "com o percentual de juros que foi cobrado no mundo real. Para apurá-lo, é necessário realizar o "
                       "cálculo dos juros, indicando o valor tomado de crédito, o prazo e a parcela cobrada pela "
                       "instituição financeira."),
        Bloco("texto", "A ferramenta mais confiável para a realização deste cálculo é a Calculadora do Cidadão, "
                       "disponibilizada no site do Banco Central do Brasil. No caso concreto, os parâmetros utilizados "
                       "são os mais simples, já que se trata de financiamento com prestações fixas."),
        Bloco("tabela", linhas=[["Valor tomado de crédito", brl(r["valor_financiado"])],
                                ["Prazo", f"{n} meses"], ["Parcela cobrada", brl(r["parcela"])],
                                ["Taxa realmente praticada", f"{pct(r['taxa_real_am'])} ao mês"]]),
        Bloco("texto", f"Dessa forma, aplicando as informações corretas no sistema, a taxa de juros encontrada como "
                       f"sendo a REALMENTE PRATICADA foi de **{pct(r['taxa_real_am'])} ao mês**, veja:"),
        Bloco("recorte", "Tela da Calculadora do Cidadão (financiamento com prestações fixas), com o campo da taxa "
                         "calculado pelo sistema"),
        Bloco("texto", f"Convertida para a periodicidade anual pela fórmula dos juros compostos [(1 + i)^12 - 1], a "
                       f"taxa realmente praticada equivale a **{pct(r['taxa_real_aa'])} ao ano**. Encontrada a taxa real "
                       f"praticada no contrato, tanto na sua periodicidade mensal quanto anual, passa-se a investigar a "
                       f"taxa média de mercado do BACEN."),
        Bloco("subtitulo", "4. Taxa média de mercado do BACEN"),
        Bloco("tabela", linhas=[["Código da série (SGS)", _v(r["serie"])], ["Período", _v(r["mes_ref"])],
                                ["Modalidade", f"Pessoas físicas - {modalidade}"], ["Tipo de encargo", "Pré-fixado"],
                                ["Valor contratado", brl(r["valor_financiado"])]]),
        Bloco("recorte", "Recorte da consulta à série no SGS do Banco Central"),
        Bloco("texto", f"Ao realizar a consulta ao site do Banco Central - BACEN, utilizando os dados contratuais, "
                       f"constatou-se que a TAXA MÉDIA DE MERCADO em {_v(r['mes_ref'])} (data da celebração do "
                       f"contrato), para a modalidade do crédito concedido (pessoas físicas - crédito com recursos "
                       f"livres - {modalidade}), foi de **{pct(r['media_aa'])} ao ano**, o que equivale, na "
                       f"periodicidade mensal, a **{pct(r['media_am'])} ao mês**."),
        Bloco("texto", "Neste ponto, deflagra-se **SIGNIFICATIVA DIFERENÇA** entre a taxa cobrada e a taxa média de "
                       "mercado, o que torna o contrato deveras prejudicial ao consumidor." if significativa else
                       "Neste ponto, verifica-se que a taxa cobrada supera a taxa média de mercado."),
        Bloco("subtitulo", "5. Recálculo das prestações pela Calculadora do Cidadão"),
        Bloco("texto", "Uma vez encontrada a taxa média de mercado na periodicidade mensal, passou-se a executar o "
                       "cálculo aplicando esta taxa sobre o valor tomado de crédito. **O objetivo deste cálculo é apurar "
                       "o valor incontroverso da prestação.** Para isso, utilizou-se a Calculadora do Cidadão do BACEN:"),
        Bloco("recorte", "Tela da Calculadora do Cidadão com a taxa média de mercado e a parcela recalculada"),
        Bloco("texto", f"Aplicando-se a taxa média de mercado do BACEN, o sistema gera automaticamente o valor da "
                       f"parcela. No caso concreto, o valor da prestação gerada foi de **{brl(r['pmt_media'])}**, "
                       f"inferior à parcela cobrada no contrato. A diferença está demonstrada na planilha abaixo:"),
        Bloco("tabela", "cabecalho,total", linhas=[
            ["Termos contratuais", "% / R$", "Como deveria ser", "% / R$"],
            ["Taxa de juros efetiva ao mês", pct(r["taxa_real_am"]), "Taxa de juros efetiva ao mês", pct(r["media_am"])],
            ["Valor total do empréstimo", brl(r["valor_financiado"]), "Valor total do empréstimo",
             brl(r["valor_financiado"])],
            ["Valor da prestação mensal", brl(r["parcela"]), "Valor da prestação mensal", brl(r["pmt_media"])],
            ["Quantidade de prestações", str(n), "Quantidade de prestações", str(n)],
            ["Valor final do empréstimo", brl(r["parcela"] * n), "Valor final do empréstimo", brl(r["pmt_media"] * n)],
            ["", "", "Valor cobrado a maior (total)", brl(r["excesso_total"])],
        ]),
        Bloco("subtitulo", "6. Conclusão"),
        Bloco("texto", "Com base na análise dos valores e cláusulas contratuais postos em estudo, concluímos que:"),
        *[Bloco("texto", f"**{'abcdefgh'[i]})** {t}") for i, t in enumerate(conclusoes)],
        Bloco("direita", "Sendo o que tinha a analisar."),
        Bloco("destaque", "**Nota interna (apagar antes de juntar):** se o valor financiado incluir tarifas, IOF e "
                          "seguros, a taxa calculada se aproxima do CET; a devolução em dobro independe de má-fé apenas "
                          "para cobranças posteriores a 30/03/2021 (STJ, EAREsp 676.608/RS), então ajuste o cálculo "
                          "conforme as datas dos pagamentos; valores sem correção monetária."),
    ]


# ---------------------------------------------------------------- orquestração
def salvar(contact_id: str, nome: str, pdf: bytes, docx_bytes: bytes | None = None) -> list[Path]:
    pasta = BASE / settings().db_path.rsplit("/", 1)[0] / "documentos" / contact_id
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos = [pasta / f"{nome}.pdf"]
    arquivos[0].write_bytes(pdf)
    if docx_bytes:
        arquivos.append(pasta / f"{nome}.docx")
        arquivos[1].write_bytes(docx_bytes)
    return arquivos


async def gerar_pacote(contact_id: str, lead: dict, fechamento: bool) -> list[tuple[str, bytes, str]]:
    """Gera os documentos do lead. Retorna [(nome_arquivo, bytes, mimetype)]."""
    saida: list[tuple[str, bytes, str]] = []
    primeiro = (lead.get("contratante") or {}).get("nome_completo") or lead.get("nome") or "cliente"
    tag = primeiro.split(" ")[0].lower()
    c = lead.get("contratante") or {}
    tipo = tipo_servico(c) if c.get("tipo_servico") else tipo_servico(lead)
    processo = c.get("numero_processo") or lead.get("numero_processo")
    if fechamento:
        divida = c.get("valor_divida") or lead.get("valor_divida_atual")
        docs = [("contrato", contrato(c, lead.get("banco"), divida, tipo=tipo, processo=processo,
                                      hon=lead.get("honorarios")))]
        docs.append(("procuracao", procuracao(c, lead.get("banco"), tipo=tipo, processo=processo)))
        for nome, blocos in docs:
            pdf, dx = render_pdf(blocos), render_docx(blocos)
            salvar(contact_id, nome, pdf, dx)
            saida += [(f"{nome}-{tag}.pdf", pdf, "application/pdf"),
                      (f"{nome}-{tag}.docx", dx,
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]
    if not tem_processo(tipo):
        return saida  # sem processo, sem laudo
    media = None
    if lead.get("modalidade") in bacen.SERIES and lead.get("mes_contratacao"):
        try:
            media = await bacen.taxa_media_bacen(lead["modalidade"], lead["mes_contratacao"])
        except Exception:
            log.exception("BACEN indisponível para o pré-laudo")
    r = calcular_laudo(lead, *(media or (None, None)))
    if r:
        blocos = pre_laudo(lead, r, tipo)
        pdf, dx = render_pdf(blocos), render_docx(blocos)
        salvar(contact_id, "laudo", pdf, dx)
        saida += [(f"laudo-{tag}.pdf", pdf, "application/pdf"),
                  (f"laudo-{tag}.docx", dx,
                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]
    return saida
