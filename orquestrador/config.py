"""Configuração central do orquestrador.

Tudo que muda entre ambientes (modelo, limites, pastas) fica aqui, com
override por variável de ambiente. Nada aqui entra no prompt: mudar um valor
não invalida o cache de prompt.
"""

from __future__ import annotations

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PASTA_AGENTES = Path(__file__).resolve().parent / "agentes"
PASTA_CONTEXTO = Path(os.getenv("ORQ_CONTEXTO", RAIZ / "contexto"))
PASTA_LOGS = Path(os.getenv("ORQ_LOGS", RAIZ / "logs"))
PASTA_SAIDAS = Path(os.getenv("ORQ_SAIDAS", RAIZ / "saidas"))

# Modelo único para todas as etapas: um modelo = um cache compartilhado.
# O custo é controlado pelo `effort` de cada etapa, não trocando de modelo.
MODELO = os.getenv("ORQ_MODELO", "claude-opus-5-5")

# Refusal fallback do lado do servidor: se o classificador de segurança
# recusar um pedido legítimo, a API refaz no modelo recomendado.
BETAS = ["server-side-fallback-2026-07-01"]
FALLBACKS = "default"

ESFORCO_ROTEADOR = "low"
ESFORCO_CONSOLIDADOR = "medium"

MAX_TOKENS_ROTEADOR = 4_000
MAX_TOKENS_ESPECIALISTA = 64_000  # streaming: sem risco de timeout HTTP
MAX_TOKENS_CONSOLIDADOR = 64_000

# Teto de especialistas por demanda (controle de custo).
MAX_TAREFAS = int(os.getenv("ORQ_MAX_TAREFAS", "4"))
# Teto de retomadas quando a busca na web pausa o turno (pause_turn).
MAX_RETOMADAS = 5

# Guardar o texto da demanda no log de auditoria? Desligue se a demanda
# tiver dados de clientes e o log não estiver em local protegido (LGPD).
LOGAR_DEMANDA = os.getenv("ORQ_LOGAR_DEMANDA", "1") == "1"

# Preços em US$ por milhão de tokens (tabela de 2026-11; confira em
# https://platform.claude.com/docs/en/about-claude/pricing antes de orçar).
PRECOS = {
    "claude-opus-5-5": {
        "entrada": 4.00,
        "saida": 20.00,
        "cache_leitura": 0.20,
        "cache_escrita": 5.00,  # 1,25x a entrada (TTL de 5 min)
    },
}
PRECO_BUSCA_WEB = 10.00 / 1000  # US$ por busca
