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
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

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
TITULO_COR = "#000000"  # nome do documento lá em cima: preto (pedido do advogado)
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
        "titulo": e("titulo", fontName=fb, fontSize=15, leading=20, alignment=TA_CENTER, textColor=TITULO_COR,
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
            add(b.texto, WD_ALIGN_PARAGRAPH.CENTER, True, 15, RGBColor.from_string(TITULO_COR.lstrip("#")))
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
        return f"**{nome}**<br/>{papel.capitalize()}"
    return (f"**{nome}**<br/>representado(a) por {REPRESENTANTES[rep['tipo']][1]} "
            f"{_v(rep.get('nome_completo')).upper()}<br/>{papel.capitalize()}")


def _assinatura_escritorio() -> str:
    s = settings()
    return (f"**{s.escritorio_razao_social}**<br/>OAB/SP {_v(s.escritorio_registro_oab)} — por "
            f"{s.advogado_nome_completo.title().replace(' De ', ' de ').replace(' Da ', ' da ')}, "
            f"{s.advogado_oab}<br/>Contratado")


def _endereco_escritorio() -> str:
    s = settings()
    return f"{_v(s.escritorio_endereco)}, {_v(s.escritorio_cidade)}" + (f", CEP {s.escritorio_cep}"
                                                                        if s.escritorio_cep else "")


def _sociedade() -> str:
    s = settings()
    return (f"**{s.escritorio_razao_social}**, inscrita na OAB/SP sob o nº {_v(s.escritorio_registro_oab)} e no "
            f"CNPJ sob o nº {_v(s.escritorio_cnpj)}, com sede na {_endereco_escritorio()}")


def _inscricao_oab(oab: str) -> str:
    """'OAB/SP 347.600' -> 'inscrito na OAB/SP sob o nº 347.600'."""
    m = re.match(r"\s*(OAB/[A-Z]{2})\s*(?:n[ºo°.]*\s*)?([\d.]+)", oab or "")
    return f"inscrito na {m.group(1)} sob o nº {m.group(2)}" if m else f"inscrito na {_v(oab)}"


def _qualif_escritorio() -> str:
    """Contratado do contrato de honorários: sempre a sociedade, representada pelo sócio."""
    s = settings()
    d = re.sub(r"\D", "", s.advogado_cpf)
    num = f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}" if len(d) == 11 else s.advogado_cpf.strip()
    cpf = f" e no CPF sob o nº {num}" if num else ""
    return (f"**{s.escritorio_razao_social}**, pessoa jurídica de direito privado, registrada na OAB/SP sob o nº "
            f"{_v(s.escritorio_registro_oab)}, inscrita no CNPJ sob o nº {_v(s.escritorio_cnpj)}, com escritório na "
            f"{_endereco_escritorio()}, neste ato representada por seu sócio **{s.advogado_nome_completo.upper()}**, "
            f"{s.advogado_qualificacao}, advogado {_inscricao_oab(s.advogado_oab)}{cpf}")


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
# qualquer outra ação ou serviço (distrato imobiliário, indenização, usucapião...): o advogado descreve e o contrato
# e a procuração escrevem o que ele disse (contratante["servico"] = {acao, resumo, judicial, base_exito, detalhes})
OUTRO = "personalizado"
TIPOS = {**SERVICOS, OUTRO: "outro serviço (descrito pelo advogado)"}
BANCARIOS_COM_PROCESSO = ("revisional", "defesa_execucao")


def tipo_servico(lead_ou_c: dict | None) -> str:
    t = (lead_ou_c or {}).get("tipo_servico")
    return t if t in TIPOS else "revisional"


def servico_de(lead: dict | None) -> dict:
    """Descrição do serviço personalizado (no contratante; o lead pode guardar uma cópia)."""
    lead = lead or {}
    return (lead.get("contratante") or {}).get("servico") or lead.get("servico") or {}


def tem_processo(tipo: str | None, servico: dict | None = None) -> bool:
    """Gratuidade da justiça e cláusulas de processo só quando há processo. Bancário: revisional ou defesa em
    execução. Personalizado: o que o advogado disse (sem dizer, judicial). A procuração vai sempre."""
    if tipo == OUTRO:
        return (servico or {}).get("judicial") is not False
    return (tipo or "revisional") in BANCARIOS_COM_PROCESSO


def descricao_servico(lead_ou_c: dict | None, tipo: str | None = None) -> str:
    """Texto curto do serviço para avisos e respostas ao advogado."""
    tipo = tipo or tipo_servico(lead_ou_c)
    if tipo != OUTRO:
        return SERVICOS[tipo]
    sv = (lead_ou_c or {}).get("servico") or servico_de(lead_ou_c)
    acao = (sv.get("acao") or "serviço a descrever").strip()
    parte = (lead_ou_c or {}).get("banco")
    return acao[0].lower() + acao[1:] + (f" contra {parte}" if parte else "")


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
def _ordinal(i: int) -> str:
    return f"{i}ª"


def contrato(c: dict, banco: str | None, valor_divida: float | None, vencimento: str | None = None,
             final: bool = False, tipo: str | None = None, processo: str | None = None,
             hon: dict | None = None) -> list[Bloco]:
    """Contrato de honorários no modelo do escritório ("Este contrato em 1 minuto" + cláusulas com "Em resumo").
    final: só compatibilidade (minuta e versão final têm o mesmo texto, sem aviso de minuta).
    tipo: revisional | defesa_execucao | extrajudicial
    (na extrajudicial sai tudo o que é de processo). hon: honorários validados pelo advogado para o caso."""
    s = settings()
    tipo = tipo if tipo in TIPOS else "revisional"
    sv = (c.get("servico") or {}) if tipo == OUTRO else {}
    judicial = tem_processo(tipo, sv)
    p = honorarios.plano(valor_divida, hon)
    fixo, pct = p["fixo"], p["exito_pct"]
    parcelado = c.get("forma_pagamento") == "parcelado"
    venc = (lambda k: _ultimo_vencimento(vencimento, k) if vencimento else PREENCHER)  # k-ésimo mês a partir do 1º
    quadro: list[list[str]] = [["Parcela", "Vencimento", "Valor"]]
    if parcelado and p["entrada_pct"]:  # entrada + saldo em parcelas (padrão do escritório)
        pc = honorarios.parcelamento(p)
        n, e, par = pc["n"], pc["entrada"], pc["parcela"]
        pagamento = (f"à vista ou parcelados, sendo {brl(e)} ({extenso_reais(e)}) a título de entrada, com "
                     f"vencimento em {_v(vencimento)}, e o saldo em {n} ({_ate_mil(n)}) parcelas iguais, mensais e "
                     f"sucessivas de {brl(par)} ({extenso_reais(par)}), sendo o vencimento da primeira em {venc(2)} e "
                     f"o da última em {venc(n + 1)}, conforme o quadro abaixo")
        comecar = (f"{brl(fixo)}: entrada de {brl(e)} + {n} parcelas de {brl(par)}"
                   + (f", a entrada em {vencimento}" if vencimento else ""))
        resumo_ini = f"{brl(fixo)} para começar ({brl(e)} de entrada + {n}x de {brl(par)})"
        quadro += [["Entrada", venc(1), brl(e)]] + [[_ordinal(i), venc(i + 1), brl(par)] for i in range(1, n + 1)]
    elif c.get("forma_pagamento") == "cartao":  # à vista no PIX ou parcelado no cartão de crédito
        n = max(1, int(c.get("parcelas") or p["parcelas"] or 1))
        par = round(fixo / n, 2)
        vezes = f"em até {n} ({_ate_mil(n)}) parcelas de {brl(par)} ({extenso_reais(par)})" if n > 1 else "à vista"
        pagamento = (f"à vista, por PIX, com vencimento em {_v(vencimento)}, ou no cartão de crédito, {vezes}, pelo "
                     "link de pagamento enviado pelo CONTRATADO")
        comecar = f"{brl(fixo)}: à vista no PIX ou em até {n}x de {brl(par)} no cartão de crédito"
        resumo_ini = f"{brl(fixo)} para começar (PIX à vista ou até {n}x no cartão)"
        quadro = [["Forma de pagamento", "Vencimento / parcelas", "Total"], ["PIX, à vista", venc(1), brl(fixo)],
                  ["Cartão de crédito (link)", f"até {n}x de {brl(par)}", brl(fixo)]]
    elif parcelado and (c.get("parcelas") or 0) > 1:  # sem entrada: parcelas iguais
        n = int(c["parcelas"])
        par = round(fixo / n, 2)
        pagamento = (f"à vista ou em até {n} ({_ate_mil(n)}) parcelas iguais, mensais e sucessivas de {brl(par)} "
                     f"({extenso_reais(par)}), sendo o vencimento da primeira em {_v(vencimento)} e o da última em "
                     f"{venc(n)}, conforme o quadro abaixo")
        comecar = f"{brl(fixo)}, em até {n} parcelas de {brl(par)}" + (f", a primeira em {vencimento}"
                                                                       if vencimento else "")
        resumo_ini = f"{brl(fixo)} para começar, em até {n} vezes"
        quadro += [[_ordinal(i), venc(i), brl(par)] for i in range(1, n + 1)]
    else:
        pagamento = f"à vista, com vencimento em {_v(vencimento)}"
        comecar = f"{brl(fixo)} à vista" + (f", em {vencimento}" if vencimento else "")
        resumo_ini = f"{brl(fixo)} para começar, à vista"
        quadro += [["Única", venc(1), brl(fixo)]]
    cartao = c.get("forma_pagamento") == "cartao"
    if not cartao:
        quadro.append(["Total", "", brl(fixo)])
    cidade = _v(s.escritorio_cidade)
    banco_txt, banco_up = _v(banco), _v(banco).upper()
    proc_txt = f", processo nº {processo}" if processo else ""
    rep = representante(c)
    quem = _v(c.get("nome_completo")) + (f", representado(a) por {REPRESENTANTES[rep['tipo']][0]} "
                                         f"{_v(rep.get('nome_completo'))}" if rep else "")

    if tipo == OUTRO:
        acao = " ".join((sv.get("acao") or "").split()) or PREENCHER
        resumo_sv = " ".join((sv.get("resumo") or "").split()).rstrip(".")
        contra, contra_up = (f" contra {banco_txt}", f", em face de **{banco_up}**") if banco else ("", "")
        detalhes = " ".join((sv.get("detalhes") or "").split()).rstrip(".")
        para_que = (resumo_sv[0].upper() + resumo_sv[1:]) if resumo_sv else acao[0].upper() + acao[1:] + contra
        passos = ([("Assinatura", "do contrato e da procuração."),
                   ("Preparação:", "análise dos documentos e do caso."),
                   ("Ajuizamento", "da ação na Comarca competente."),
                   ("Resposta da outra parte, audiências e sentença.", "Acordos são avaliados em conjunto com você."),
                   ("Final:", f"apuramos o resultado e cobramos os {pct:g}% sobre ele.")] if judicial else
                  [("Assinatura", "do contrato e da procuração."),
                   ("Análise", "dos documentos e do caso."),
                   ("Atuação", ("junto à outra parte" if not banco else f"junto a {banco_txt}")
                    + ": contato, notificações e negociação."),
                   ("Acordo.", "Toda proposta é avaliada em conjunto com você antes de ser aceita."),
                   ("Final:", f"apuramos o resultado e cobramos os {pct:g}% sobre ele.")])
        obj_resumo = ((f"o escritório vai {resumo_sv[0].lower() + resumo_sv[1:]}." if resumo_sv else
                       f"o escritório vai cuidar do seguinte serviço: {acao.lower()}{contra}.")
                      + (" O processo é acompanhado até o fim, em 1ª e 2ª instâncias." if judicial else ""))
        objeto = [f"**1.1.** O CONTRATADO prestará ao CONTRATANTE serviços "
                  f"{'advocatícios' if judicial else 'de assessoria jurídica'} para o seguinte objeto: "
                  f"**{acao.upper()}**{contra_up}"
                  + (f", referente a {detalhes}" if detalhes else "")
                  + ", acompanhando o caso até o fim."]
    elif tipo == "defesa_execucao":
        para_que = f"Defender você na ação de execução movida por {banco_txt}{proc_txt}, até o fim do processo"
        passos = [("Assinatura", "do contrato e da procuração."),
                  ("Análise", "do processo, do contrato e do cálculo do banco."),
                  ("Defesa", "no processo, dentro do prazo (embargos à execução ou a medida cabível)."),
                  ("Audiências, decisões e recursos.", "Acordos são avaliados em conjunto com você."),
                  ("Final:", f"apuramos a economia e cobramos os {pct:g}% sobre ela.")]
        obj_resumo = (f"o escritório vai defender você na execução movida por {banco_txt} e acompanhar o processo até "
                      "o fim, em 1ª e 2ª instâncias.")
        objeto = [f"**1.1.** O CONTRATADO prestará ao CONTRATANTE serviços advocatícios para a **DEFESA DO "
                  f"CONTRATANTE NA AÇÃO DE EXECUÇÃO** movida por **{banco_up}**{proc_txt}, apresentando a defesa "
                  "cabível (embargos à execução ou outra medida adequada) e acompanhando o processo até o fim."]
    elif tipo == "extrajudicial":
        para_que = f"Negociar a sua dívida com {banco_txt}, sem processo judicial, para reduzir o valor"
        passos = [("Assinatura", "do contrato e da procuração."),
                  ("Análise", "do contrato e cálculo do valor justo da dívida."),
                  ("Negociação", f"com {banco_txt}: contato, propostas e contrapropostas."),
                  ("Acordo.", "Toda proposta é avaliada em conjunto com você antes de ser aceita."),
                  ("Final:", f"com o acordo assinado, apuramos a economia e cobramos os {pct:g}% sobre ela.")]
        obj_resumo = (f"o escritório vai negociar a sua dívida com {banco_txt}, sem processo. Se for preciso entrar "
                      "na Justiça, isso é outro contrato.")
        objeto = [f"**1.1.** O CONTRATADO prestará ao CONTRATANTE serviços de assessoria jurídica para a "
                  f"**NEGOCIAÇÃO EXTRAJUDICIAL** da dívida do CONTRATANTE perante **{banco_up}**, sem o ajuizamento de "
                  "ação judicial, compreendendo a análise do contrato e do débito, o cálculo do valor devido, o "
                  "contato e a negociação com a instituição financeira e o acompanhamento até a formalização do "
                  "acordo."]
    else:
        para_que = (f"Entrar com a ação revisional do seu contrato com {banco_txt} e buscar a redução da dívida "
                    "(juros e cobranças abusivas)")
        passos = [("Assinatura", "do contrato e da procuração."),
                  ("Preparação:", "análise do contrato e cálculo dos juros."),
                  ("Ajuizamento", "da ação revisional na Comarca competente."),
                  ("Defesa do banco, audiências e sentença.", "Acordos são avaliados em conjunto com você."),
                  ("Final:", f"apuramos a economia e cobramos os {pct:g}% sobre ela.")]
        obj_resumo = (f"o escritório vai propor e acompanhar a ação revisional do seu contrato com {banco_txt} até o "
                      "fim, em 1ª e 2ª instâncias.")
        objeto = [f"**1.1.** O CONTRATADO prestará ao CONTRATANTE serviços advocatícios para propor e acompanhar, "
                  f"até o fim, **AÇÃO REVISIONAL DE CONTRATO BANCÁRIO** em face de **{banco_up}**, para revisar os "
                  "juros e os encargos cobrados e reduzir a dívida do CONTRATANTE."]
    if judicial:
        objeto += ["**1.2.** Os serviços abrangem a atuação em 1ª e 2ª instâncias, incluindo audiências, recursos, "
                   "cumprimento de sentença e eventual acordo judicial ou extrajudicial sobre o mesmo objeto.",
                   "**1.3.** Não estão incluídos recursos aos tribunais superiores (STJ e STF), ações autônomas ou "
                   "outros processos que não decorram diretamente deste objeto, que dependerão de novo ajuste."]
        despesas = "Pedimos a justiça gratuita. Se for negada, custas, perícias e diligências ficam por sua conta"
        sem_resultado = ("Se o processo não der resultado", "Não há honorário de êxito; os honorários iniciais não "
                                                            "são devolvidos")
        por_meio = "por sentença, acordo ou qualquer outra forma de solução"
        apurada = "na data do acordo ou do trânsito em julgado da decisão que definir o valor devido"
        no_final = "no acordo ou na decisão final"
        devidos = ("na data da celebração do acordo ou do trânsito em julgado da decisão que definir o valor devido, "
                   "e poderão ser parcelados mediante ajuste entre as partes. Havendo levantamento de valores em favor "
                   "do CONTRATANTE, ele autoriza a retenção ou o destaque do percentual devido ao CONTRATADO, nos "
                   "termos do art. 22, § 4º, da Lei nº 8.906/94")
        nao_devolve = "da ação e não serão devolvidos em caso de improcedência, desistência ou revogação do mandato"
        procuracao_txt = "procuração *ad judicia et extra*"
        custas = ("**4.3.** Custas processuais, taxas, perícias, diligências, cópias e demais despesas do processo "
                  "correm por conta do CONTRATANTE e não estão incluídas nos honorários. O CONTRATADO pedirá a "
                  "gratuidade da justiça; se deferida, o CONTRATANTE fica dispensado dessas despesas enquanto durar o "
                  "benefício. Gastos fora das despesas operacionais do escritório dependerão de autorização prévia do "
                  "CONTRATANTE, por escrito.")
        profissionais = "peritos, assistentes técnicos, avaliadores"
        resultado = "dependem da decisão judicial e do tempo do processo"
        compartilha = "o Poder Judiciário, a parte contrária e terceiros indispensáveis ao serviço"
    else:
        objeto.append("**1.2.** Não estão incluídos o ajuizamento de ação judicial, a defesa em processo judicial ou "
                      "qualquer outro serviço que não decorra diretamente deste objeto, que dependerão de novo ajuste.")
        despesas = "Só eventuais custos de cartório, certidões ou notificações, se forem necessários"
        sem_resultado = ("Se não houver acordo", "Não há honorário de êxito; os honorários iniciais não são "
                                                 "devolvidos")
        por_meio = "por acordo com a instituição financeira ou qualquer outra forma de solução"
        apurada = "na data do acordo"
        no_final = "no acordo"
        devidos = "na data da celebração do acordo e poderão ser parcelados mediante ajuste entre as partes"
        nao_devolve = ("da negociação e não serão devolvidos se a instituição financeira não aceitar acordo, nem em "
                       "caso de desistência ou revogação do mandato")
        procuracao_txt = "procuração"
        custas = ("**4.3.** Eventuais despesas com cartórios, certidões, notificações, correspondências e cópias "
                  "correm por conta do CONTRATANTE e não estão incluídas nos honorários. Gastos fora das despesas "
                  "operacionais do escritório dependerão de autorização prévia do CONTRATANTE, por escrito.")
        profissionais = "contadores, avaliadores"
        resultado = "dependem da negociação com a instituição financeira"
        compartilha = "a instituição financeira credora e terceiros indispensáveis ao serviço"
        if tipo == OUTRO:
            por_meio = "por acordo com a parte contrária ou qualquer outra forma de solução"
            nao_devolve = ("da atuação e não serão devolvidos se a parte contrária não aceitar acordo, nem em caso de "
                           "desistência ou revogação do mandato")
            resultado = "dependem da negociação com a parte contrária"
            compartilha = "a parte contrária, órgãos públicos e terceiros indispensáveis ao serviço"
    razao = s.escritorio_razao_social.title().replace(" De ", " de ").replace(" Da ", " da ")
    if tipo == OUTRO:
        base = " ".join((sv.get("base_exito") or "").split()).rstrip(".")
        sobre_resumo = (f"sobre {base}" if base else
                        "do proveito econômico: tudo o que você receber, recuperar ou deixar de pagar")
        exito_resumo = f"{pct:g}% {sobre_resumo}, calculado no final, {no_final}"
        exito_clausula = (f"sobre {base}" if base else
                          "sobre o proveito econômico obtido pelo CONTRATANTE, assim entendidos todos os valores que "
                          "ele receber, recuperar ou deixar de pagar em razão dos serviços")
        exito_b = (f"b) **Honorários de êxito de {pct:g}%** ({_ate_mil(int(pct))} por cento) {exito_clausula}, "
                   f"apurado ao final, {apurada}, {por_meio}. Sem proveito econômico, não há honorário de êxito.")
        resumo_hon = (f"{resumo_ini} e {pct:g}% "
                      + (f"sobre {base}" if base else "do que você receber, recuperar ou deixar de pagar")
                      + " no final. Sem resultado, não há êxito.")
        outra_parte = "a parte contrária"
    else:
        exito_resumo = (f"{pct:g}% da economia: o total que o banco cobra menos o que você vai pagar, calculado no "
                        f"final, {no_final}")
        exito_b = (f"b) **Honorários de êxito de {pct:g}%** ({_ate_mil(int(pct))} por cento) sobre a economia "
                   f"gerada ao CONTRATANTE, apurada ao final, {apurada}, assim entendida a diferença entre o "
                   f"valor total da dívida cobrado pela instituição financeira, com todos os encargos, e o valor "
                   f"final que o CONTRATANTE pagar para quitá-la, {por_meio}. Sem economia, não há honorário de "
                   "êxito.")
        resumo_hon = f"{resumo_ini} e {pct:g}% da economia que você tiver no final. Sem economia, não há êxito."
        outra_parte = "o banco"
    sucumbencia = (f" Os honorários que o juiz mandar {outra_parte} pagar ficam com o escritório e não saem do seu "
                   "dinheiro." if judicial else "")
    # "Como pagar" fica em aberto até o advogado (ou a equipe) dizer à Dani a forma deste cliente
    como_pagar = " ".join(str(c.get("como_pagar") or "").split()).rstrip(".") or PREENCHER

    blocos = [
        Bloco("titulo", "CONTRATO DE PRESTAÇÃO DE SERVIÇOS ADVOCATÍCIOS E HONORÁRIOS"),
        Bloco("resumo", "ESTE CONTRATO EM 1 MINUTO", [
            ["Quem contrata", quem],
            ["Quem presta o serviço", razao],
            ["Para quê", para_que],
            ["Quanto custa para começar", comecar],
            ["Como pagar", como_pagar],
            ["Quanto custa no final", exito_resumo],
            list(sem_resultado),
            ["Despesas" + (" do processo" if judicial else ""), despesas],
            ["Assinatura", "Eletrônica, pelo ZapSign"],
        ]),
        Bloco("subtitulo", "Como o caso vai andar"),
        Bloco("passos", "", passos),
        Bloco("pequeno", "Este resumo serve para facilitar a leitura. Em caso de dúvida, valem as cláusulas abaixo."),
        Bloco("subtitulo", "Partes"),
        Bloco("texto", f"**CONTRATANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**CONTRATADO:** {_qualif_escritorio()}."),
        Bloco("texto", "As partes ajustam a prestação de serviços advocatícios nas cláusulas abaixo, regidas pela Lei "
                       "nº 8.906/94 (Estatuto da Advocacia) e pelo Código de Ética e Disciplina da OAB."),
        Bloco("subtitulo", "Cláusula 1 — Objeto"),
        Bloco("destaque", f"**Em resumo:** {obj_resumo}"),
        *[Bloco("texto", x) for x in objeto],
        Bloco("subtitulo", "Cláusula 2 — Honorários"),
        Bloco("destaque", f"**Em resumo:** {resumo_hon}{sucumbencia}"),
        Bloco("texto", "**2.1.** Pelos serviços, o CONTRATANTE pagará ao CONTRATADO:"),
        Bloco("texto", f"a) **Honorários iniciais de {brl(fixo)}** ({extenso_reais(fixo)}), {pagamento};"),
        Bloco("texto", exito_b),
        Bloco("tabela", "cabecalho" if cartao else "cabecalho,total", quadro),
        Bloco("texto", f"**2.2.** Os honorários de êxito são devidos {devidos}."),
        *([Bloco("texto", "**2.3.** Os honorários de sucumbência fixados pelo juízo pertencem exclusivamente ao "
                          "CONTRATADO (art. 23 da Lei nº 8.906/94) e não se compensam com os honorários "
                          "contratuais.")] if judicial else []),
        Bloco("texto", f"**2.{4 if judicial else 3}.** Os honorários iniciais remuneram o trabalho de análise e "
                       f"preparação {nao_devolve}."),
        Bloco("texto", f"**2.{5 if judicial else 4}.** Os pagamentos serão feitos por PIX, na chave CNPJ nº "
                       f"{_v(s.escritorio_cnpj)}, de titularidade do CONTRATADO ({_v(s.escritorio_razao_social)}), "
                       "ou por boleto bancário ou cartão de crédito, quando o CONTRATADO emitir a cobrança. O "
                       "comprovante do PIX vale como recibo."),
        Bloco("texto", f"**2.{6 if judicial else 5}.** No atraso de qualquer pagamento, incidirá multa de 10% (dez por "
                       "cento), juros de 1% (um por cento) ao mês e correção monetária pelo IGP-M."),
        Bloco("texto", f"**2.{7 if judicial else 6}.** A falta de pagamento de 2 (duas) parcelas consecutivas antecipa "
                       f"o vencimento de todo o saldo, com os acréscimos da cláusula 2.{6 if judicial else 5}, podendo "
                       "o CONTRATADO promover as medidas necessárias ao recebimento do crédito."),
        Bloco("subtitulo", "Cláusula 3 — Obrigações do escritório"),
        Bloco("destaque", "**Em resumo:** trabalhar com empenho, ética e sigilo, cuidar dos seus documentos e manter "
                          "você informado. O escritório não pode garantir o resultado."),
        Bloco("texto", "**3.1.** O CONTRATADO exercerá suas atividades com o máximo de empenho, técnica, boa-fé, "
                       "lisura e responsabilidade, seguindo os princípios éticos e as normas aplicáveis à advocacia, "
                       "podendo substabelecer os poderes recebidos a outro advogado, se necessário."),
        Bloco("texto", f"**3.2.** A obrigação do CONTRATADO é de meio: ele não garante o resultado nem os valores "
                       f"estimados em parecer, que {resultado}."),
        Bloco("texto", "**3.3.** O CONTRATADO responde pela guarda e integridade dos documentos que lhe forem "
                       "entregues, a partir do protocolo de recebimento."),
        Bloco("texto", "**3.4.** O CONTRATADO manterá sigilo sobre as informações e documentos do CONTRATANTE, por si "
                       "e por qualquer pessoa a ele ligada, respondendo pelos danos da violação."),
        Bloco("subtitulo", "Cláusula 4 — Obrigações do cliente"),
        Bloco("destaque", "**Em resumo:** entregar documentos verdadeiros, assinar a procuração, pagar em dia, arcar "
                          "com as despesas" + (" do processo" if judicial else "")
                          + " e avisar se mudar de endereço ou telefone."),
        Bloco("texto", f"**4.1.** Fornecer os documentos e informações pedidos pelo CONTRATADO e outorgar "
                       f"{procuracao_txt} sempre que solicitado."),
        Bloco("texto", "**4.2.** O CONTRATANTE declara que as informações e documentos fornecidos são lícitos e "
                       "verdadeiros, ciente de que omissão ou declaração falsa para alterar a verdade dos fatos pode "
                       "configurar o crime de falsidade ideológica (art. 299 do Código Penal)."),
        Bloco("texto", custas),
        Bloco("texto", f"**4.4.** Se for necessário contratar outros profissionais ({profissionais}), o CONTRATADO "
                       "os indicará e o CONTRATANTE decidirá se os aceita. Aceitando, os honorários desses "
                       "profissionais ficam a cargo exclusivo do CONTRATANTE."),
        Bloco("texto", "**4.5.** Agir com pontualidade nas obrigações deste contrato."),
        Bloco("subtitulo", "Cláusula 5 — Acordo e rescisão"),
        Bloco("destaque", f"**Em resumo:** não feche acordo com {outra_parte} sem o escritório. Se encerrar o "
                          "contrato sem motivo, há multa."
                          + (" Se em até 15 meses conseguirmos uma proposta com mais de 50% de desconto e você não "
                             "puder pagar o acordo, o serviço pode ser dado por encerrado, e os honorários que ainda "
                             "faltarem continuam devidos." if tipo == "extrajudicial" else "")),
        Bloco("texto", "**5.1.** O CONTRATANTE não fará acordo com "
                       + ("a parte contrária" if tipo == OUTRO else "a instituição financeira")
                       + " sem a ciência e a participação do CONTRATADO. O acordo feito sem ele obriga o CONTRATANTE "
                       "a pagar os honorários de êxito sobre "
                       + ("o proveito econômico obtido" if tipo == OUTRO else "a economia obtida")
                       + " e, a título de cláusula penal, 30% (trinta por cento) sobre o valor total deste "
                       "contrato."),
        Bloco("texto", "**5.2.** Se o CONTRATANTE rescindir este contrato ou revogar o mandato sem justo motivo, "
                       "pagará os honorários iniciais integrais, os honorários de êxito proporcionais ao trabalho "
                       "realizado, calculados sobre o proveito que vier a ser obtido, e multa de 30% (trinta por "
                       "cento) sobre o valor total deste contrato."),
        Bloco("texto", "**5.3.** O CONTRATADO poderá renunciar ao mandato, observado o art. 5º, § 3º, da Lei nº "
                       "8.906/94, recebendo os honorários proporcionais ao trabalho já feito."),
        *([Bloco("texto", "**5.4.** Se, no prazo de 15 (quinze) meses contados da assinatura deste contrato, o "
                          "CONTRATADO obtiver da instituição financeira proposta de acordo com desconto superior a 50% "
                          "(cinquenta por cento) sobre o valor total da dívida cobrado, com todos os encargos, e o "
                          "CONTRATANTE não tiver condições de arcar com o acordo, o CONTRATADO poderá considerar "
                          "finalizada a prestação dos serviços objeto deste contrato, mediante comunicação ao "
                          "CONTRATANTE, sem prejuízo do recebimento dos honorários ainda devidos, inclusive as parcelas "
                          "dos honorários iniciais ainda não pagas.")] if tipo == "extrajudicial" else []),
        Bloco("subtitulo", "Cláusula 6 — Comunicações"),
        Bloco("destaque", "**Em resumo:** vamos falar com você por e-mail e WhatsApp. Se mudar de endereço, e-mail ou "
                          "celular, avise por escrito."),
        Bloco("texto", "**6.1.** Comunicações, notificações e quaisquer contatos dirigidos ao endereço, ao e-mail ou ao "
                       "telefone do CONTRATANTE informados neste contrato, inclusive por SMS ou WhatsApp, presumem-se "
                       "válidos para todos os fins de direito."),
        Bloco("texto", "**6.2.** A mudança de endereço, e-mail ou telefone, ainda que temporária, deve ser comunicada "
                       "ao CONTRATADO de forma inequívoca e por escrito (e-mail, WhatsApp, carta com AR ou declaração "
                       "assinada). Sem essa comunicação, o CONTRATANTE arca com os efeitos de não ser localizado."),
        Bloco("subtitulo", "Cláusula 7 — Dados pessoais (LGPD)"),
        Bloco("texto", f"**7.1.** O CONTRATADO tratará os dados pessoais do CONTRATANTE apenas para executar este "
                       f"contrato, cumprir obrigações legais e exercer direitos{' em processo' if judicial else ''}, nos termos da Lei nº "
                       f"13.709/2018, e os compartilhará somente com {compartilha}."),
        Bloco("subtitulo", "Cláusula 8 — Disposições finais"),
        Bloco("texto", "**8.1.** As partes assinam este contrato por meio eletrônico, pela plataforma ZapSign, e "
                       "reconhecem a validade dessas assinaturas nos termos do art. 10, § 2º, da MP nº 2.200-2/2001."),
        Bloco("texto", "**8.2.** Este contrato é título executivo extrajudicial, nos termos do art. 24 da Lei nº "
                       "8.906/94 e do art. 784, XII, do Código de Processo Civil."),
        Bloco("texto", f"**8.3.** Para dirimir questões deste contrato, prevalece o Estatuto da Advocacia, ficando "
                       f"eleito o foro da Comarca de {cidade}."),
        Bloco("texto", "E, por estarem de pleno acordo, as partes assinam este instrumento eletronicamente."),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "CONTRATANTE")),
        Bloco("assinatura", _assinatura_escritorio()),
    ]
    return blocos


# ---------------------------------------------------------------- procuração (modelo do escritório)
def procuracao(c: dict, banco: str | None, final: bool = False, tipo: str | None = None,
               processo: str | None = None) -> list[Bloco]:
    """Vai em todos os casos: ad judicia (revisional, defesa em execução) ou para negociar (extrajudicial)."""
    s = settings()
    tipo = tipo if tipo in TIPOS else "revisional"
    cidade = _v(s.escritorio_cidade)
    outorgados, varios = _qualif_outorgados()
    banco_up = _v(banco).upper()
    lhe = "os OUTORGADOS seus procuradores; onde estes se apresentarem, outorgando-lhes" if varios else \
        "o OUTORGADO seu procurador; onde este se apresentar, outorgando-lhe"
    if tipo == "extrajudicial":
        return _procuracao_extrajudicial(c, banco_up, lhe, outorgados, varios, cidade, final)
    nesta, esta = "nesta ação", "esta ação"
    if tipo == OUTRO:
        sv = c.get("servico") or {}
        caso = (f"**{(' '.join((sv.get('acao') or '').split()) or PREENCHER).upper()}**"
                + (f", em face de **{banco_up}**" if banco else "")
                + (f", referente a {' '.join(sv['detalhes'].split()).rstrip('.')}" if sv.get("detalhes") else ""))
        if not tem_processo(tipo, sv):
            return _procuracao_outro_extrajudicial(c, banco_up if banco else "", caso, lhe, outorgados, varios, cidade)
        acao = "no caso indicado ao final"
        nesta, esta = "neste caso", "este caso"
        extras = "transigir, desistir, discordar, ratificar, retificar, receber quantias e intimações, dar quitação"
        fim = f"no seguinte caso: {caso}"
    elif tipo == "defesa_execucao":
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
               f"juízo ou fora dele, {acao}, podendo, {nesta}, tudo praticar, requerer e assinar, com poderes para "
               f"{extras}, acompanhar quaisquer recursos em todos os termos ou instâncias, responder perante "
               f"qualquer repartição pública ou privada, autarquia ou órgão federal, estadual ou municipal no que se "
               f"refere a {esta} em específico, e ainda praticar todos os demais atos que se fizerem necessários "
               f"ao integral cumprimento do presente mandato, para o que confere os mais amplos poderes, bem como os "
               f"contidos na cláusula *ad judicia*, podendo, ainda, substabelecer, no todo ou em parte, com ou sem "
               f"reserva, os poderes ora conferidos, que se destinam especialmente à representação do OUTORGANTE "
               f"{fim}{_ponto(fim)}")
    blocos = [
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", poderes),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "OUTORGANTE")),
    ]
    return blocos  # a declaração de hipossuficiência é outro documento, só quando o advogado pede


def declaracao_hipossuficiencia(c: dict) -> list[Bloco]:
    """Documento à parte, só quando o advogado pede ("faz a declaração de hipossuficiência do Fulano")."""
    return [
        Bloco("titulo", "DECLARAÇÃO DE HIPOSSUFICIÊNCIA ECONÔMICA"),
        Bloco("texto", f"**DECLARANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", _declaracao_hipossuficiencia(c, "DECLARANTE")),
        Bloco("centro", "Por ser esta a expressão da verdade, assino a presente."),
        Bloco("centro", f"{_v(settings().escritorio_cidade)}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "DECLARANTE")),
    ]


def _declaracao_hipossuficiencia(c: dict, papel: str = "OUTORGANTE") -> str:
    inicio = ("Sob as penas da lei e para que produza seus jurídicos e legais efeitos, atendendo ao disposto nos arts. "
              "98 e 99 do Código de Processo Civil, especialmente para obter os benefícios da gratuidade da justiça, ")
    fim = ("pagar custas processuais, honorários advocatícios e valores de depósito recursal sem prejuízo do seu "
           "sustento e do de sua família, sendo, desta forma, considerado(a) juridicamente necessitado(a), e requeiro, "
           "portanto, o deferimento da gratuidade da justiça.")
    if rep := representante(c):
        return (inicio + f"**DECLARO**, na qualidade de {REPRESENTANTES[rep['tipo']][1]} do {papel}, que ele(a) "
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
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", poderes),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "OUTORGANTE")),
    ]
    return blocos


def _procuracao_outro_extrajudicial(c: dict, parte_up: str, caso: str, lhe: str, outorgados: str, varios: bool,
                                    cidade: str) -> list[Bloco]:
    """Serviço personalizado sem processo: poderes para atuar e negociar fora da Justiça."""
    perante = f"perante **{parte_up}** e perante" if parte_up else "perante"
    poderes = (f"**PODERES:** O OUTORGANTE nomeia e constitui {lhe} os necessários poderes para representá-lo "
               f"extrajudicialmente {perante} quaisquer pessoas físicas ou jurídicas, cartórios, tabelionatos, "
               "órgãos públicos, Procon, plataforma consumidor.gov.br e demais repartições públicas ou privadas, "
               "podendo negociar, propor, aceitar e recusar acordos, transigir, firmar termos de acordo e de "
               "distrato, notificar e contranotificar, requerer e receber documentos e informações, receber quantias "
               "e dar quitação, e praticar todos os demais atos necessários ao integral cumprimento do presente "
               "mandato, podendo, ainda, substabelecer, no todo ou em parte, com ou sem reserva, os poderes ora "
               f"conferidos, que se destinam especialmente ao seguinte caso: {caso}{_ponto(caso)}")
    return [
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", poderes),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", _assinatura_cliente(c, "OUTORGANTE")),
    ]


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


def primeiro_vencimento(lead: dict) -> str | None:
    """Data da 1ª parcela (ou da entrada) que o advogado combinou, em DD/MM/AAAA; None se não há ou já passou."""
    iso = lead.get("primeiro_vencimento")
    try:
        d = date.fromisoformat(iso) if iso else None
    except ValueError:
        return None
    hoje = datetime.now(ZoneInfo(settings().fuso)).date()
    return d.strftime("%d/%m/%Y") if d and d >= hoje else None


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
        docs = [("contrato", contrato(c, lead.get("banco"), divida, vencimento=primeiro_vencimento(lead), tipo=tipo,
                                      processo=processo, hon=lead.get("honorarios")))]
        docs.append(("procuracao", procuracao(c, lead.get("banco"), tipo=tipo, processo=processo)))
        if c.get("hipossuficiencia"):  # só quando o advogado pediu
            docs.append(("declaracao-hipossuficiencia", declaracao_hipossuficiencia(c)))
        for nome, blocos in docs:
            pdf, dx = render_pdf(blocos), render_docx(blocos)
            salvar(contact_id, nome, pdf, dx)
            saida += [(f"{nome}-{tag}.pdf", pdf, "application/pdf"),
                      (f"{nome}-{tag}.docx", dx,
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]
    if tipo not in BANCARIOS_COM_PROCESSO:
        return saida  # laudo só no bancário com processo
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
