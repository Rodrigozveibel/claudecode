"""Execução de um especialista.

Cada especialista é uma chamada em streaming com o system prompt dele
(estável, em cache). Quem tem busca na web pode pausar o turno no servidor
(`pause_turn`): nesse caso reenviamos a resposta e o servidor continua.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import anthropic

from . import agentes, config
from .anexos import Anexo, conteudo, descrever
from .custos import Consumo

Status = Literal["ok", "recusado", "truncado", "pausado", "erro"]


@dataclass
class Fonte:
    titulo: str
    url: str


@dataclass
class Resultado:
    agente: str
    etapa: int
    status: Status
    texto: str
    fontes: list[Fonte] = field(default_factory=list)
    consumo: Consumo = field(default_factory=Consumo)
    segundos: float = 0.0
    erro: str | None = None

    @property
    def nome(self) -> str:
        return agentes.AGENTES[self.agente].nome


def montar_mensagem(
    demanda: str,
    instrucao: str,
    anteriores: list[Resultado],
    hoje: date | None = None,
    anexos: list[Anexo] | None = None,
) -> str:
    """Conteúdo volátil vai na mensagem do usuário, nunca no system prompt."""
    hoje = hoje or date.today()
    partes = [f"Data de hoje: {hoje.isoformat()}"]
    if anexos:
        partes.append(f"Anexos enviados com a demanda (acima): {descrever(anexos)}")
    partes += [
        f"<demanda_original>\n{demanda.strip()}\n</demanda_original>",
        f"<sua_tarefa>\n{instrucao.strip()}\n</sua_tarefa>",
    ]
    for r in anteriores:
        if r.status in ("ok", "truncado") and r.texto:
            partes.append(
                f'<resultado_de_outro_especialista agente="{r.agente}" nome="{r.nome}">\n'
                f"{r.texto}\n</resultado_de_outro_especialista>"
            )
    return "\n\n".join(partes)


def _extrair(conteudo: list[Any]) -> tuple[list[str], list[Fonte]]:
    textos: list[str] = []
    fontes: list[Fonte] = []
    for bloco in conteudo:
        tipo = getattr(bloco, "type", None)
        if tipo == "fallback":
            # O modelo original recusou no meio e o de fallback refez a
            # resposta do zero: o texto parcial anterior é descartado.
            textos, fontes = [], []
            continue
        if tipo != "text":
            continue
        textos.append(bloco.text)
        for c in getattr(bloco, "citations", None) or []:
            url = getattr(c, "url", None)
            if url:
                fontes.append(Fonte(titulo=getattr(c, "title", None) or url, url=url))
    return textos, fontes


def _dedup(fontes: list[Fonte]) -> list[Fonte]:
    vistas: set[str] = set()
    unicas = []
    for f in fontes:
        if f.url not in vistas:
            vistas.add(f.url)
            unicas.append(f)
    return unicas


async def executar(
    client: Any,
    agente_id: str,
    etapa: int,
    demanda: str,
    instrucao: str,
    anteriores: list[Resultado] | None = None,
    hoje: date | None = None,
    anexos: list[Anexo] | None = None,
) -> Resultado:
    agente = agentes.AGENTES[agente_id]
    inicio = time.monotonic()
    consumo = Consumo()
    textos: list[str] = []
    fontes: list[Fonte] = []

    system = [
        {
            "type": "text",
            "text": agentes.system_prompt(agente),
            "cache_control": {"type": "ephemeral"},
        }
    ]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": conteudo(montar_mensagem(demanda, instrucao, anteriores or [], hoje, anexos), anexos)}
    ]
    ferramentas = agente.ferramentas()
    container_id: str | None = None
    status: Status = "erro"

    try:
        for _ in range(config.MAX_RETOMADAS + 1):
            extra: dict[str, Any] = {}
            if ferramentas:
                extra["tools"] = ferramentas
            if container_id:
                extra["container"] = container_id

            async with client.beta.messages.stream(
                model=config.MODELO,
                max_tokens=config.MAX_TOKENS_ESPECIALISTA,
                betas=config.BETAS,
                fallbacks=config.FALLBACKS,
                system=system,
                messages=messages,
                output_config={"effort": agente.esforco},
                **extra,
            ) as stream:
                msg = await stream.get_final_message()

            consumo.somar_usage(msg.usage)
            if getattr(msg, "container", None) is not None:
                container_id = msg.container.id

            if msg.stop_reason == "refusal":
                status = "recusado"
                textos = []  # conteúdo parcial de uma recusa é descartado
                break

            t, f = _extrair(msg.content)
            textos.extend(t)
            fontes.extend(f)

            if msg.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": msg.content})
                status = "pausado"
                continue
            status = "truncado" if msg.stop_reason == "max_tokens" else "ok"
            break

        erro = None
        if status == "recusado":
            erro = "O modelo recusou a tarefa mesmo após o fallback."
        elif status == "pausado":
            erro = f"Busca na web não terminou após {config.MAX_RETOMADAS} retomadas."
        elif status == "truncado":
            erro = "Resposta cortada no limite de tokens; o texto está incompleto."
    except anthropic.APIStatusError as e:
        status, erro = "erro", f"API {e.status_code}: {e.message}"
    except anthropic.APIConnectionError as e:
        status, erro = "erro", f"Falha de conexão com a API: {e}"

    return Resultado(
        agente=agente_id,
        etapa=etapa,
        status=status,
        texto="".join(textos).strip(),
        fontes=_dedup(fontes),
        consumo=consumo,
        segundos=round(time.monotonic() - inicio, 1),
        erro=erro,
    )
