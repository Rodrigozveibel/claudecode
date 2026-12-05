"""Formata a saída do orquestrador para mensagens de WhatsApp."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from . import agentes
from .orquestrador import Execucao

LIMITE = 3800  # WhatsApp aceita 4096; a margem acomoda cabeçalho e rodapé
MAX_MENSAGENS = 5  # acima disso o texto completo vai só no documento

_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_NEGRITO = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALICO = re.compile(r"(?<![\*\w])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\*\w])")
_SEPARADOR = re.compile(r"^:?-{2,}:?$")


def _inline(texto: str) -> str:
    texto = _LINK.sub(r"\1 (\2)", texto)
    texto = _NEGRITO.sub(lambda m: "\x02" + (m.group(1) or m.group(2)) + "\x02", texto)
    texto = _ITALICO.sub(r"_\1_", texto)
    return texto.replace("\x02", "*")


def markdown_para_whatsapp(md: str) -> str:
    """WhatsApp usa *negrito*, _itálico_, listas com "- " e citações com "> "."""
    saida: list[str] = []
    em_codigo = False
    for linha in md.splitlines():
        s = linha.rstrip()
        if s.strip().startswith("```"):
            em_codigo = not em_codigo
            saida.append("```")
            continue
        if em_codigo:
            saida.append(s)
            continue
        if re.fullmatch(r"\s*</?details>\s*", s):
            continue
        resumo = re.fullmatch(r"\s*<summary>(.*)</summary>\s*", s)
        if resumo:
            saida.append(f"*{resumo.group(1)}*")
            continue
        if re.fullmatch(r"\s*(-{3,}|\*{3,}|_{3,})\s*", s):
            saida.append("")
            continue
        titulo = re.match(r"^\s*#{1,6}\s+(.*)$", s)
        if titulo:
            saida.append(f"*{_inline(titulo.group(1)).replace('*', '')}*")
            continue
        if s.strip().startswith("|"):
            celulas = [c.strip() for c in s.strip().strip("|").split("|")]
            if all(_SEPARADOR.match(c) for c in celulas if c):
                continue
            saida.append(" | ".join(_inline(c) for c in celulas))
            continue
        saida.append(_inline(s))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


def dividir(texto: str, limite: int = LIMITE) -> list[str]:
    """Divide em mensagens sem cortar parágrafos, quando possível."""
    partes: list[str] = []
    atual = ""

    def empurrar(pedaco: str) -> None:
        nonlocal atual
        candidato = f"{atual}\n\n{pedaco}" if atual else pedaco
        if len(candidato) <= limite:
            atual = candidato
            return
        if atual:
            partes.append(atual)
        atual = pedaco

    for paragrafo in texto.split("\n\n"):
        if len(paragrafo) <= limite:
            empurrar(paragrafo)
            continue
        for linha in paragrafo.split("\n"):
            while len(linha) > limite:
                empurrar(linha[:limite])
                linha = linha[limite:]
            empurrar(linha)
    if atual:
        partes.append(atual)
    return partes


def nome_arquivo(ex: Execucao) -> str:
    base = unicodedata.normalize("NFKD", ex.roteamento.resumo).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9]+", "-", base).strip("-").lower()[:50] or "demanda"
    data = datetime.fromisoformat(ex.inicio).strftime("%Y-%m-%d")
    return f"{data}_{base}_{ex.id}.docx"


def montar_resposta(ex: Execucao) -> tuple[list[str], bool]:
    """Devolve (mensagens de texto, se vale anexar o documento .docx)."""
    rt = ex.roteamento
    nomes = ", ".join(agentes.AGENTES[t.agente].nome for t in rt.tarefas) or "nenhum"
    cabecalho = [f"✅ *{rt.resumo}*", f"Prioridade {rt.prioridade} · {nomes}"]
    if rt.exige_revisao_humana:
        cabecalho.append("⚠️ *Revisão humana obrigatória antes de usar.*")
    cabecalho += [f"⚠️ {a}" for a in ex.avisos]
    cabecalho_txt = "\n".join(cabecalho)

    partes = dividir(markdown_para_whatsapp(ex.resposta_final))
    juridico = any(agentes.AGENTES[t.agente].frente == "juridico" for t in rt.tarefas)
    precisa_documento = bool(ex.resultados) and (len(partes) > 1 or juridico or bool(ex.fontes()) or ex.consolidado)

    if len(partes) > MAX_MENSAGENS:
        partes = partes[:MAX_MENSAGENS]
        partes[-1] += "\n\n_(continua no documento anexo)_"

    total = ex.consumo_total()
    rodape = f"💰 US$ {total.custo_usd():.2f} · ⏱ {ex.segundos:.0f}s · ID {ex.id}".replace(".", ",", 1)
    if ex.fontes():
        rodape = "📚 Fontes com link no documento anexo.\n" + rodape

    mensagens = list(partes) or [""]
    primeira = f"{cabecalho_txt}\n\n{mensagens[0]}".strip()
    if len(primeira) <= 4096:
        mensagens[0] = primeira
    else:
        mensagens.insert(0, cabecalho_txt)
    ultima = f"{mensagens[-1]}\n\n{rodape}"
    if len(ultima) <= 4096:
        mensagens[-1] = ultima
    else:
        mensagens.append(rodape)
    return mensagens, precisa_documento
