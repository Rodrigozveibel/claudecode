"""Fluxo central: rotear → executar etapa 1 em paralelo → executar etapa 2 com
os resultados da 1 → consolidar (se preciso) → registrar."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from . import auditoria
from .anexos import Anexo, descrever, validar
from .consolidador import consolidar
from .custos import Consumo
from .especialista import Fonte, Resultado, executar
from .roteador import Roteamento, roteamento_forcado, rotear


@dataclass
class Execucao:
    id: str
    inicio: str
    demanda: str
    roteamento: Roteamento
    avisos: list[str] = field(default_factory=list)
    resultados: list[Resultado] = field(default_factory=list)
    resposta_final: str = ""
    consolidado: bool = False
    consumo_roteador: Consumo = field(default_factory=Consumo)
    consumo_consolidador: Consumo = field(default_factory=Consumo)
    segundos: float = 0.0
    arquivos: dict[str, str] = field(default_factory=dict)
    anexos: list[str] = field(default_factory=list)

    def consumo_total(self) -> Consumo:
        total = self.consumo_roteador + self.consumo_consolidador
        for r in self.resultados:
            total = total + r.consumo
        return total

    def fontes(self) -> list[Fonte]:
        vistas: set[str] = set()
        todas = []
        for r in self.resultados:
            for f in r.fontes:
                if f.url not in vistas:
                    vistas.add(f.url)
                    todas.append(f)
        return todas

    def markdown(self) -> str:
        rt = self.roteamento
        especialistas = ", ".join(f"`{t.agente}` (etapa {t.etapa})" for t in rt.tarefas) or "nenhum"
        linhas = [
            f"# {rt.resumo}",
            "",
            f"**Frente:** {rt.frente} · **Prioridade:** {rt.prioridade} · "
            f"**Especialistas:** {especialistas} · **ID:** `{self.id}`",
        ]
        if self.anexos:
            linhas += ["", f"**Anexos recebidos:** {', '.join(self.anexos)}"]
        if rt.exige_revisao_humana:
            linhas += ["", "> ⚠️ **Revisão humana obrigatória** antes de qualquer uso externo (protocolo, envio ao cliente, publicação)."]
        for aviso in self.avisos:
            linhas += ["", f"> ⚠️ {aviso}"]
        if rt.informacoes_faltantes:
            linhas += ["", "**Informações que faltam (apontadas na triagem):**"]
            linhas += [f"- {i}" for i in rt.informacoes_faltantes]

        linhas += ["", "---", "", self.resposta_final or "_(sem resposta)_"]

        fontes = self.fontes()
        if fontes:
            linhas += ["", "---", "", "## Fontes consultadas", ""]
            linhas += [f"- [{f.titulo}]({f.url})" for f in fontes]

        anexos = [r for r in self.resultados if r.texto and (self.consolidado or r.texto != self.resposta_final)]
        if anexos:
            linhas += ["", "## Anexos: resultados individuais", ""]
            for r in anexos:
                linhas += [
                    "<details>",
                    f"<summary>{r.nome}, etapa {r.etapa} ({r.status})</summary>",
                    "",
                    r.texto,
                    "",
                    "</details>",
                    "",
                ]

        linhas += ["", "## Custo desta demanda", "", "| Etapa | Entrada | Saída | Cache lido | Cache gravado | Buscas | US$ |", "|---|---:|---:|---:|---:|---:|---:|"]

        def linha(nome: str, c: Consumo) -> str:
            return f"| {nome} | {c.entrada:,} | {c.saida:,} | {c.cache_leitura:,} | {c.cache_escrita:,} | {c.buscas_web} | {c.custo_usd():.4f} |"

        linhas.append(linha("Roteador", self.consumo_roteador))
        for r in self.resultados:
            linhas.append(linha(f"{r.agente} ({r.status})", r.consumo))
        if self.consolidado:
            linhas.append(linha("Consolidador", self.consumo_consolidador))
        total = self.consumo_total()
        linhas.append(
            f"| **Total** | {total.entrada:,} | {total.saida:,} | {total.cache_leitura:,} | "
            f"{total.cache_escrita:,} | {total.buscas_web} | **{total.custo_usd():.4f}** |"
        )
        linhas += ["", f"_Tempo total: {self.segundos:.1f}s · cache: {total.taxa_cache():.0%} da entrada_"]
        return "\n".join(linhas).strip() + "\n"


async def _executar_etapa(
    client: Any,
    roteamento: Roteamento,
    etapa: int,
    demanda: str,
    anteriores: list[Resultado],
    hoje: date | None,
    anexos: list[Anexo] | None,
) -> list[Resultado]:
    tarefas = [t for t in roteamento.tarefas if t.etapa == etapa]
    if not tarefas:
        return []
    return list(
        await asyncio.gather(
            *(executar(client, t.agente, etapa, demanda, t.instrucao, anteriores, hoje, anexos) for t in tarefas)
        )
    )


async def processar(
    demanda: str,
    client: Any = None,
    agente: str | None = None,
    so_rotear: bool = False,
    hoje: date | None = None,
    registrar: bool = True,
    anexos: list[Anexo] | None = None,
) -> Execucao:
    if not demanda or not demanda.strip():
        raise ValueError("Demanda vazia.")
    anexos = anexos or []
    validar(anexos)
    if client is None:
        import anthropic

        client = anthropic.AsyncAnthropic()

    inicio_relogio = time.monotonic()
    inicio = datetime.now().isoformat(timespec="seconds")
    execucao_id = uuid.uuid4().hex[:8]

    if agente:
        roteamento, consumo_rot, avisos = roteamento_forcado(agente, demanda), Consumo(), []
    else:
        roteamento, consumo_rot, avisos = await rotear(client, demanda, hoje, anexos)

    ex = Execucao(
        id=execucao_id,
        inicio=inicio,
        demanda=demanda,
        roteamento=roteamento,
        avisos=avisos,
        consumo_roteador=consumo_rot,
        anexos=[descrever([a]) for a in anexos],
    )

    if so_rotear:
        ex.resposta_final = "_Modo somente roteamento: nenhum especialista foi executado._\n\n" + (
            f"**Justificativa:** {roteamento.justificativa}\n\n"
            + "\n".join(f"- `{t.agente}` (etapa {t.etapa}): {t.instrucao}" for t in roteamento.tarefas)
        )
    elif roteamento.frente == "fora_de_escopo" or not roteamento.tarefas:
        ex.resposta_final = (
            "Demanda fora do escopo do hotel e do escritório; nenhum especialista foi acionado.\n\n"
            f"**Justificativa do roteador:** {roteamento.justificativa}"
        )
    else:
        etapa1 = await _executar_etapa(client, roteamento, 1, demanda, [], hoje, anexos)
        etapa2 = await _executar_etapa(client, roteamento, 2, demanda, etapa1, hoje, anexos)
        ex.resultados = etapa1 + etapa2

        for r in ex.resultados:
            if r.status != "ok":
                ex.avisos.append(f"{r.nome}: {r.erro or r.status}")

        finais = [r for r in (etapa2 or etapa1) if r.texto]
        candidatos = finais or [r for r in etapa1 if r.texto]
        if len(candidatos) == 1:
            ex.resposta_final = candidatos[0].texto
        elif len(candidatos) > 1:
            ex.resposta_final, ex.consumo_consolidador = await consolidar(
                client, demanda, [r for r in ex.resultados if r.texto]
            )
            ex.consolidado = True
        else:
            ex.resposta_final = "Nenhum especialista concluiu a tarefa. Veja os avisos acima."

    ex.segundos = round(time.monotonic() - inicio_relogio, 1)
    if registrar:
        ex.arquivos = {k: str(v) for k, v in auditoria.registrar(ex).items()}
    return ex
