"""Consolidador: junta o trabalho de vários especialistas em um entregável."""

from __future__ import annotations

from typing import Any

from . import config
from .custos import Consumo
from .especialista import Resultado

SYSTEM_CONSOLIDADOR = """Você é o consolidador de um sistema de agentes especialistas que atende um hotel e um escritório de advocacia do mesmo dono. Recebe a demanda original e os resultados de vários especialistas, e entrega UMA resposta final para o dono do negócio.

Regras:
- Não repita os especialistas. Integre: elimine redundância, mantenha o que é acionável.
- Se os especialistas divergirem, mostre a divergência em uma linha cada e recomende um lado, com o motivo.
- Preserve integralmente minutas, cálculos e tabelas que forem o entregável; não resuma uma peça jurídica.
- Preserve as marcas [VERIFICAR] e os links de fontes exatamente como vieram. Não acrescente precedentes, números de processo ou leis que não estejam nos resultados.
- Seja direto, sem elogios. Português do Brasil.

Formato:
1. **Resposta executiva** — até 6 linhas: o que fazer e por quê.
2. **Entregável consolidado** — o conteúdo pronto para uso.
3. **Divergências e riscos** — só se houver.
4. **Plano de ação unificado** — tabela Ação | Responsável | Prazo | Prioridade, sem duplicatas, ordenada por prioridade e prazo.
5. **Informações faltantes** — lista única."""


def montar_mensagem(demanda: str, resultados: list[Resultado]) -> str:
    partes = [f"<demanda_original>\n{demanda.strip()}\n</demanda_original>"]
    for r in resultados:
        partes.append(
            f'<resultado agente="{r.agente}" nome="{r.nome}" etapa="{r.etapa}">\n{r.texto}\n</resultado>'
        )
    return "\n\n".join(partes)


async def consolidar(client: Any, demanda: str, resultados: list[Resultado]) -> tuple[str, Consumo]:
    consumo = Consumo()
    async with client.beta.messages.stream(
        model=config.MODELO,
        max_tokens=config.MAX_TOKENS_CONSOLIDADOR,
        betas=config.BETAS,
        fallbacks=config.FALLBACKS,
        system=[{"type": "text", "text": SYSTEM_CONSOLIDADOR, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": montar_mensagem(demanda, resultados)}],
        output_config={"effort": config.ESFORCO_CONSOLIDADOR},
    ) as stream:
        msg = await stream.get_final_message()
    consumo.somar_usage(msg.usage)

    if msg.stop_reason == "refusal":
        raise RuntimeError("Consolidação recusada pelo modelo.")
    texto = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text").strip()
    if msg.stop_reason == "max_tokens":
        texto += "\n\n> ⚠️ Consolidação cortada no limite de tokens. Veja os resultados individuais nos anexos."
    return texto, consumo
