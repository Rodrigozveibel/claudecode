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
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import bacen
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
    cab = b.texto == "cabecalho"
    dados = []
    for i, r in enumerate(linhas):
        if cab and i == 0:
            dados.append([_p(c, "cabecalho") for c in r])
        else:
            dados.append([_p(c, "celula_dir" if ncol == 2 and j == 1 and len(c) < 30 else "celula")
                          for j, c in enumerate(r + [""] * (ncol - len(r)))])
    t = Table(dados, colWidths=larguras, repeatRows=1 if cab else 0)
    estilo = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.6, FIO),
              ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
              ("ROWBACKGROUNDS", (0, 1 if cab else 0), (-1, -1), ["#FFFFFF", TINTA])]
    if cab:
        estilo.append(("BACKGROUND", (0, 0), (-1, 0), VERMELHO))
    t.setStyle(TableStyle(estilo))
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
        return [Spacer(1, 18)]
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
            tabela(b.linhas, b.texto == "cabecalho")
        elif b.tipo == "resumo":
            tabela([[f"**{b.texto or 'RESUMO'}**", ""]] + [[r.upper(), v] for r, v in b.linhas], cab=True)
        elif b.tipo == "passos":
            tabela([[str(i), f"**{t}**\n{x}" if x else f"**{t}**"] for i, (t, x) in enumerate(b.linhas, 1)])
        elif b.tipo == "destaque":
            add(b.texto, WD_ALIGN_PARAGRAPH.LEFT)
        elif b.tipo == "espaco":
            d.add_paragraph()
        else:
            add(b.texto)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- qualificações
def _qualif_cliente(c: dict) -> str:
    return (f"**{_v(c.get('nome_completo')).upper()}**, {_v(c.get('nacionalidade') or 'brasileiro(a)')}, "
            f"{_v(c.get('estado_civil'))}, {_v(c.get('profissao'))}, portador(a) da cédula de identidade "
            f"nº {_v(c.get('rg'))}, inscrito(a) no CPF sob o nº {_v(c.get('cpf'))}, residente e domiciliado(a) "
            f"em {_v(c.get('endereco_com_cep'))}, e-mail {_v(c.get('email'))}")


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


# ---------------------------------------------------------------- contrato
def contrato(c: dict, banco: str | None, valor_divida: float | None, vencimento: str | None = None,
             final: bool = False) -> list[Bloco]:
    """final=True: versão para assinatura (sem o aviso de minuta), com o vencimento da 1ª parcela."""
    s = settings()
    fixo = s.honorarios_fixo
    n = 1
    if c.get("forma_pagamento") == "parcelado" and (c.get("parcelas") or 0) > 1:
        n = int(c["parcelas"])
        pagamento = (f"em {n} ({_ate_mil(n)}) parcelas mensais, iguais e sucessivas de {brl(fixo / n)} "
                     f"({extenso_reais(round(fixo / n, 2))})")
    else:
        pagamento = "à vista"
    cidade = _v(s.escritorio_cidade)
    parcelado = pagamento != "à vista"
    venc = (f"com vencimento da primeira parcela em {_v(vencimento)}" if parcelado
            else f"com vencimento em {_v(vencimento)}")
    banco_txt = _v(banco)
    valor_ini = f"{brl(fixo)} à vista" if not parcelado else f"{brl(fixo)} em {n}x de {brl(fixo / n)}"
    if vencimento:
        valor_ini += f" ({'1ª parcela' if parcelado else 'vencimento'} em {vencimento})"
    blocos = [
        Bloco("aviso", "MINUTA GERADA AUTOMATICAMENTE - REVISAR ANTES DE ENVIAR PARA ASSINATURA"),
        Bloco("titulo", "CONTRATO DE PRESTAÇÃO DE SERVIÇOS ADVOCATÍCIOS"),
        Bloco("resumo", "RESUMO DO CONTRATO", [
            ["O que fazemos", f"Ação revisional do seu contrato com {banco_txt}, do início ao fim, com recursos e "
                              "negociação com o banco."],
            ["Honorários iniciais", valor_ini],
            ["Honorários de êxito", f"{s.honorarios_exito_pct:g}% sobre a economia obtida: a dívida de hoje "
                                    f"({brl(valor_divida)}) menos o valor pago ao final. Sem economia, não há êxito."],
            ["Custas do processo", "Pedimos a justiça gratuita. Você só paga custas se o pedido for negado."],
            ["Acordo direto", "Se você fizer acordo com o banco ou desistir, os honorários continuam devidos."],
            ["Atraso", "Multa de 10%, juros de 1% ao mês e correção pelo IPCA."],
            ["Cancelamento", "Por escrito, com 30 dias de aviso. Os valores combinados continuam devidos."],
            ["Resultado", "O advogado trabalha com toda a diligência, mas nenhum advogado pode garantir resultado."],
        ]),
        Bloco("pequeno", "Este resumo facilita a leitura. Em caso de dúvida, valem as cláusulas abaixo."),
        Bloco("texto", f"**CONTRATANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**CONTRATADO:** {_qualif_escritorio()}."),
        Bloco("texto", "As partes acima identificadas têm, entre si, justo e acertado o presente Contrato de "
                       "Honorários Advocatícios, que se regerá pelas cláusulas e condições a seguir descritas."),
        Bloco("subtitulo", "DO OBJETO DO CONTRATO"),
        Bloco("texto", f"**Cláusula 1ª.** O presente contrato tem como objeto a prestação de serviços advocatícios "
                       f"visando à propositura de **AÇÃO REVISIONAL DE CONTRATO BANCÁRIO** a ser movida em desfavor "
                       f"de **{_v(banco).upper().rstrip(".")}**."),
        Bloco("texto", "**Parágrafo único.** O objeto específico desta prestação de serviços é ajuizar a demanda, "
                       "acompanhar a parte contratante em eventual audiência designada e proceder ao acompanhamento "
                       "do processo, inclusive na interposição dos recursos cabíveis."),
        Bloco("subtitulo", "DAS ATIVIDADES"),
        Bloco("texto", "**Cláusula 2ª.** O CONTRATADO deverá praticar todos os atos relacionados ao exercício da "
                       "advocacia, obrigações tipicamente de meio, particularmente aqueles constantes no Estatuto da "
                       "Ordem dos Advogados do Brasil, assim como o que for especificado na outorga da procuração, "
                       "com a diligência habitual que se presume da atuação profissional."),
        Bloco("subtitulo", "DOS ATOS PROCESSUAIS"),
        Bloco("texto", "**Cláusula 3ª.** A gestão do processo correrá por conta e responsabilidade do CONTRATADO, "
                       "podendo, se necessário, substabelecer os poderes que lhe foram conferidos pelo CONTRATANTE a "
                       "outro advogado."),
        Bloco("subtitulo", "DAS DESPESAS"),
        Bloco("texto", "**Cláusula 4ª.** Caberá ao CONTRATANTE, se necessário, o pagamento das custas e despesas "
                       "judiciais, em caso de indeferimento do benefício da gratuidade da justiça."),
        Bloco("subtitulo", "DOS HONORÁRIOS"),
        Bloco("texto", f"**Cláusula 5ª.** O CONTRATANTE, como contraprestação aos serviços jurídicos prestados, "
                       f"pagará ao CONTRATADO honorários iniciais de **{brl(fixo)} ({extenso_reais(fixo)})**, "
                       f"{pagamento}, mediante boleto, PIX ou cartão de crédito, conforme cobrança emitida pelo "
                       f"CONTRATADO, {venc}."),
        Bloco("texto", f"**Subcláusula 1ª.** Consigna-se que, nesta data, o valor nominal da dívida do CONTRATANTE "
                       f"perante a instituição financeira adversa corresponde a **{brl(valor_divida)}** "
                       f"({extenso_reais(valor_divida) if valor_divida else PREENCHER})."),
        Bloco("texto", f"**Subcláusula 2ª.** Ao final, havendo acordo entre as partes litigantes ou sentença, "
                       f"caberá ainda ao CONTRATANTE o pagamento de **{s.honorarios_exito_pct:g}% "
                       f"({_ate_mil(int(s.honorarios_exito_pct))} por cento)** sobre a vantagem econômica auferida, "
                       f"assim entendida a diferença entre o valor nominal da dívida indicado na Subcláusula 1ª e o "
                       f"valor efetivamente pago para a quitação da dívida, por acordo ou liquidação de sentença. "
                       f"Estes honorários são devidos na data da celebração do acordo ou do trânsito em julgado e "
                       f"poderão ser parcelados mediante ajuste entre as partes."),
        Bloco("texto", "**Cláusula 6ª.** Os honorários de sucumbência pertencem ao CONTRATADO e não se confundem com "
                       "os honorários contratuais aqui tratados."),
        Bloco("texto", "**Parágrafo único.** Em caso de morte ou incapacidade civil do CONTRATADO, seus sucessores ou "
                       "representante legal receberão os honorários na proporção do trabalho realizado."),
        Bloco("texto", "**Cláusula 7ª.** Havendo acordo entre o CONTRATANTE e a parte contrária, ou desistência pelo "
                       "CONTRATANTE, este fato não prejudicará o recebimento de todos os honorários contratados e da "
                       "sucumbência, se houver, pelo CONTRATADO."),
        Bloco("texto", "**Cláusula 8ª.** O atraso no pagamento dos honorários ensejará multa de 10% (dez por cento) "
                       "sobre o valor devido, juros de mora de 1% (um por cento) ao mês e correção monetária pelo "
                       "IPCA."),
        Bloco("texto", "**Parágrafo primeiro.** Caso a mora seja superior a 30 (trinta) dias, é facultado ao "
                       "CONTRATADO rescindir este contrato de pleno direito, independentemente de medida judicial ou "
                       "extrajudicial, considerando-se vencidas as obrigações vincendas, que serão exigíveis de "
                       "imediato."),
        Bloco("texto", "**Parágrafo segundo.** Havendo necessidade de ação judicial para cobrança dos honorários aqui "
                       "estabelecidos, o valor principal será corrigido pelo IPCA, com juros de 1% ao mês, multa de "
                       "10% e honorários advocatícios de 20% sobre o valor cobrado."),
        Bloco("subtitulo", "DA VIGÊNCIA E DA RESCISÃO"),
        Bloco("texto", "**Cláusula 9ª.** Este contrato tem vigência até o adimplemento das obrigações ajustadas e pode "
                       "ser rescindido a qualquer tempo por qualquer das partes, mediante aviso prévio de 30 (trinta) "
                       "dias, por escrito e com comprovante de entrega."),
        Bloco("texto", "**Subcláusula 1ª.** Na hipótese de rescisão antecipada pelo CONTRATANTE, este deverá pagar "
                       "todos os valores pactuados neste contrato e, quanto aos honorários de êxito, percentual "
                       "correspondente à parcela do serviço executada pelo CONTRATADO, nunca inferior a 50% "
                       "(cinquenta por cento) do total. Os valores já recebidos pelo CONTRATADO não serão devolvidos."),
        Bloco("texto", "**Subcláusula 2ª.** Na hipótese de rescisão antecipada pelo CONTRATADO, haverá cobrança de "
                       "honorários proporcionais aos serviços prestados."),
        Bloco("subtitulo", "DA RESPONSABILIDADE"),
        Bloco("texto", "**Cláusula 10ª.** O CONTRATADO não será responsabilizado por danos que sobrevierem das "
                       "demandas que patrocinar, cabendo-lhe tão somente o emprego diligente de seus conhecimentos, "
                       "meios e técnicas na defesa dos interesses do CONTRATANTE, **inexistindo qualquer garantia de "
                       "resultado**."),
        Bloco("texto", "**Cláusula 11ª.** O CONTRATADO não será responsabilizado por danos decorrentes do "
                       "desconhecimento de informações e documentos substanciais ou da impossibilidade de contato com "
                       "o CONTRATANTE, que deverá manter atualizadas suas informações cadastrais."),
        Bloco("texto", "**Cláusula 12ª.** É obrigação do CONTRATANTE, sempre que solicitado, entregar ao CONTRATADO "
                       "todos os documentos, provas, informações e subsídios necessários, em tempo hábil. Qualquer "
                       "omissão ou negligência do CONTRATANTE será de sua inteira responsabilidade."),
        Bloco("subtitulo", "DO FORO"),
        Bloco("texto", f"**Cláusula 13ª.** Para dirimir quaisquer controvérsias oriundas deste contrato, as partes "
                       f"elegem o foro da comarca de {cidade}."),
        Bloco("texto", "Por estarem assim justos e contratados, firmam o presente instrumento, inclusive por meio "
                       "de assinatura eletrônica, nos termos do art. 10, § 2º, da MP 2.200-2/2001."),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", f"**CONTRATANTE**<br/>{_v(c.get('nome_completo')).upper()}"),
        Bloco("assinatura", f"**CONTRATADO**<br/>{s.escritorio_razao_social}"),
    ]
    return blocos[1:] if final else blocos


def procuracao(c: dict, banco: str | None, final: bool = False) -> list[Bloco]:
    s = settings()
    outorgados, varios = _qualif_outorgados()
    cidade = _v(s.escritorio_cidade)
    blocos = [
        Bloco("aviso", "MINUTA GERADA AUTOMATICAMENTE - REVISAR ANTES DE ENVIAR PARA ASSINATURA"),
        Bloco("titulo", "PROCURAÇÃO"),
        Bloco("texto", f"**OUTORGANTE:** {_qualif_cliente(c)}."),
        Bloco("texto", f"**OUTORGADO{'S' if varios else ''}:** {outorgados}."),
        Bloco("texto", "**PODERES:** O OUTORGANTE nomeia e constitui "
                       + ("os OUTORGADOS seus procuradores, outorgando-lhes " if varios
                          else "o OUTORGADO seu procurador, outorgando-lhe ") +
                       "os poderes da cláusula *ad judicia et extra* para representá-lo em juízo ou fora dele, "
                       "podendo propor a ação, requerer, assinar, transigir, desistir, discordar, ratificar, "
                       "retificar, receber quantias e intimações, dar quitação, firmar acordos, interpor e acompanhar "
                       "recursos em todas as instâncias, responder perante qualquer repartição pública ou privada, "
                       "autarquia ou órgão federal, estadual ou municipal, e praticar todos os demais atos "
                       "necessários ao integral cumprimento deste mandato, podendo ainda substabelecer, no todo ou em "
                       "parte, com ou sem reserva de poderes, especialmente para a propositura e o acompanhamento de "
                       f"**AÇÃO REVISIONAL DE CONTRATO BANCÁRIO** em face de **{_v(banco).upper().rstrip(".")}**."),
        Bloco("subtitulo", "DECLARAÇÃO DE HIPOSSUFICIÊNCIA ECONÔMICA"),
        Bloco("texto", "Sob as penas da lei, nos termos dos arts. 98 e 99 do Código de Processo Civil, DECLARO que não "
                       "disponho de recursos suficientes para pagar as custas, as despesas processuais e os "
                       "honorários advocatícios sem prejuízo do sustento próprio e de minha família, razão pela qual "
                       "requeiro os benefícios da gratuidade da justiça. Declaro ciência de que a contratação de "
                       "advogado particular não impede a concessão do benefício (art. 99, § 4º, do CPC)."),
        Bloco("texto", "Por ser expressão da verdade, assino a presente."),
        Bloco("centro", f"{cidade}, {data_extenso()}."),
        Bloco("assinatura", f"**OUTORGANTE**<br/>{_v(c.get('nome_completo')).upper()}"),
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
def proposta(lead: dict, valor_divida: float | None) -> list[Bloco]:
    """Proposta de honorários em visual law. Valores vêm só da configuração; nada é estimado pela IA."""
    s = settings()
    fixo, n = s.honorarios_fixo, max(1, s.honorarios_parcelas_max)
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
            ["Ação revisional", f"Entramos com a ação para revisar o seu contrato com {banco}."],
            ["Negociação", "Negociamos com o banco antes e durante o processo, buscando o melhor acordo para você."],
            ["Acompanhamento até o fim", "Audiências, recursos e notícias do caso por aqui mesmo, no WhatsApp."],
        ]),
        Bloco("subtitulo", "Investimento"),
        Bloco("resumo", "HONORÁRIOS", [
            ["Iniciais", f"**{brl(fixo)}** à vista ou em até **{n}x de {brl(fixo / n)}**"
                         if n > 1 else f"**{brl(fixo)}** à vista"],
            ["De êxito", f"**{s.honorarios_exito_pct:g}% sobre a economia** que o caso gerar{exito_parc}. "
                         "Sem economia, não há êxito."],
            ["Custas", "Pedimos a justiça gratuita. Custas só se o pedido for negado."],
        ]),
        Bloco("destaque", "**Como se calcula a economia:** é o valor que o banco cobra hoje menos o valor que você "
                          "efetivamente pagar ao final, por acordo ou por decisão judicial. *Exemplo hipotético, só "
                          "para entender a conta:* se o banco cobra R$ 50.000,00 e ao final o valor a pagar fica em "
                          "R$ 20.000,00, a economia é de R$ 30.000,00 e o êxito, de R$ 6.000,00."),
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


def pre_laudo(lead: dict, r: dict) -> list[Bloco]:
    nome = _v((lead.get("contratante") or {}).get("nome_completo") or lead.get("nome")).upper()
    pct = lambda x: f"{x:.2f}%".replace(".", ",") if x is not None else PREENCHER  # noqa: E731
    significativa = (r["multiplo"] or 0) >= 1.25
    return [
        Bloco("aviso", "MINUTA DE PRÉ-LAUDO GERADA AUTOMATICAMENTE - CONFERIR COM O CONTRATO E A CALCULADORA DO "
                       "CIDADÃO (BACEN) ANTES DE JUNTAR AO PROCESSO"),
        Bloco("texto", f"**Autor(a):** {nome}<br/>**Demandado:** {_v(lead.get('banco')).upper()}<br/>"
                       f"**Objeto:** Analisar a taxa de juros<br/>**Contrato:** {PREENCHER} - contratado em "
                       f"{_v(lead.get('mes_contratacao'))}"),
        Bloco("titulo", "PARECER TÉCNICO PRELIMINAR"),
        Bloco("subtitulo", "1. INTRODUÇÃO"),
        Bloco("texto", "Documento técnico que analisa a taxa de juros remuneratórios do contrato em quatro etapas: "
                       "(i) taxa pactuada; (ii) taxa realmente praticada, calculada a partir do valor financiado, do "
                       "prazo e da parcela; (iii) taxa média de mercado do Banco Central para a modalidade e o mês da "
                       "contratação; e (iv) recálculo da parcela aplicando a taxa média de mercado, referência adotada "
                       "pelo STJ no REsp nº 1.061.530/RS."),
        Bloco("subtitulo", "2. DADOS DO CONTRATO"),
        Bloco("tabela", linhas=[
            ["Valor financiado", brl(r["valor_financiado"])],
            ["Parcela cobrada", brl(r["parcela"])],
            ["Prazo / parcelas pagas", f"{r['n']} meses / {r['pagas']} pagas"],
            ["Taxa pactuada (contrato)", pct(r["taxa_contratada_am"]) + " a.m." if r["taxa_contratada_am"]
             else f"{PREENCHER} (recortar do contrato)"],
        ]),
        Bloco("subtitulo", "3. TAXA REALMENTE PRATICADA"),
        Bloco("texto", f"Com o valor financiado, o prazo e a parcela cobrada (sistema de prestações fixas - Tabela "
                       f"Price), a taxa efetivamente praticada é de **{pct(r['taxa_real_am'])} ao mês**, equivalente a "
                       f"**{pct(r['taxa_real_aa'])} ao ano**. Conferir na Calculadora do Cidadão do BACEN e anexar o "
                       f"recorte da tela."),
        Bloco("subtitulo", "4. TAXA MÉDIA DE MERCADO (BACEN)"),
        Bloco("texto", f"Série SGS nº {r['serie'] or PREENCHER} (taxa média mensal, recursos livres, pessoa física, "
                       f"modalidade {MODALIDADES.get(lead.get('modalidade') or '', PREENCHER)}), referência {r['mes_ref']}: **{pct(r['media_am'])} ao "
                       f"mês**, equivalente a **{pct(r['media_aa'])} ao ano**. Anexar o recorte da consulta ao SGS."),
        Bloco("subtitulo", "5. RECÁLCULO PELA TAXA MÉDIA"),
        Bloco("tabela", linhas=[
            ["Parcela recalculada pela taxa média", brl(r["pmt_media"])],
            ["Excesso por parcela", brl(r["excesso_parcela"])],
            ["Excesso no contrato inteiro", brl(r["excesso_total"])],
            [f"Excesso já pago ({r['pagas']} parcelas)", brl(r["pago_a_maior"])],
            ["Excesso já pago, em dobro (art. 42, p.u., CDC)", brl(r["pago_a_maior_dobro"])],
            [f"Excesso a excluir das {r['n'] - r['pagas']} parcelas restantes", brl(r["a_excluir"])],
        ]),
        Bloco("subtitulo", "6. CONCLUSÃO PRELIMINAR"),
        Bloco("texto", (f"A taxa praticada ({pct(r['taxa_real_aa'])} a.a.) é **{r['multiplo']} vezes** a taxa média de "
                        f"mercado ({pct(r['media_aa'])} a.a.), diferença de "
                        f"{pct(r['taxa_real_aa'] - r['media_aa'])} pontos percentuais ao ano, o que indica "
                        + ("**diferença significativa**, apta a fundamentar o pedido revisional."
                           if significativa else
                           "diferença **pouco expressiva**: avaliar outras teses (tarifas, seguros) antes de ajuizar."))),
        Bloco("texto", "Notas para o advogado: (a) se o valor financiado incluir tarifas, IOF e seguros, a taxa "
                       "calculada se aproxima do CET; (b) a repetição em dobro independe de má-fé apenas para "
                       "cobranças posteriores a 30/03/2021 (STJ, EAREsp 676.608/RS) - ajustar o cálculo conforme as "
                       "datas dos pagamentos; (c) valores sem correção monetária."),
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
    if fechamento:
        c = lead.get("contratante") or {}
        divida = c.get("valor_divida") or lead.get("valor_divida_atual")
        for nome, blocos in (("contrato", contrato(c, lead.get("banco"), divida)),
                             ("procuracao", procuracao(c, lead.get("banco")))):
            pdf, dx = render_pdf(blocos), render_docx(blocos)
            salvar(contact_id, nome, pdf, dx)
            saida += [(f"{nome}-{tag}.pdf", pdf, "application/pdf"),
                      (f"{nome}-{tag}.docx", dx,
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]
    media = None
    if lead.get("modalidade") in bacen.SERIES and lead.get("mes_contratacao"):
        try:
            media = await bacen.taxa_media_bacen(lead["modalidade"], lead["mes_contratacao"])
        except Exception:
            log.exception("BACEN indisponível para o pré-laudo")
    r = calcular_laudo(lead, *(media or (None, None)))
    if r:
        blocos = pre_laudo(lead, r)
        pdf, dx = render_pdf(blocos), render_docx(blocos)
        salvar(contact_id, "pre-laudo", pdf, dx)
        saida += [(f"pre-laudo-{tag}.pdf", pdf, "application/pdf"),
                  (f"pre-laudo-{tag}.docx", dx,
                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]
    return saida
