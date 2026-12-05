"""Trilha de auditoria: um JSON por linha em logs/execucoes.jsonl, e a resposta
final em Markdown em saidas/. As duas pastas ficam fora do git."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import config

if TYPE_CHECKING:
    from .orquestrador import Execucao


def registrar(execucao: Execucao) -> dict[str, Path]:
    config.PASTA_LOGS.mkdir(parents=True, exist_ok=True)
    config.PASTA_SAIDAS.mkdir(parents=True, exist_ok=True)

    carimbo = datetime.fromisoformat(execucao.inicio).strftime("%Y-%m-%d_%H%M%S")
    saida = config.PASTA_SAIDAS / f"{carimbo}_{execucao.id}.md"
    saida.write_text(execucao.markdown(), encoding="utf-8")

    linha: dict[str, Any] = {
        "id": execucao.id,
        "inicio": execucao.inicio,
        "segundos": execucao.segundos,
        "demanda": execucao.demanda if config.LOGAR_DEMANDA else "[omitida]",
        "roteamento": execucao.roteamento.model_dump(),
        "anexos": execucao.anexos,
        "avisos": execucao.avisos,
        "resultados": [
            {
                "agente": r.agente,
                "etapa": r.etapa,
                "status": r.status,
                "erro": r.erro,
                "segundos": r.segundos,
                "fontes": len(r.fontes),
                "consumo": r.consumo.to_dict(),
            }
            for r in execucao.resultados
        ],
        "consolidado": execucao.consolidado,
        "consumo_total": execucao.consumo_total().to_dict(),
        "arquivo_saida": str(saida),
    }
    log = config.PASTA_LOGS / "execucoes.jsonl"
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    return {"log": log, "saida": saida}
