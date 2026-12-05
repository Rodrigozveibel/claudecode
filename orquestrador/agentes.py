"""Registro dos agentes especialistas.

Cada agente = metadados aqui + persona em `agentes/<id>.md`.
Para criar um agente novo: adicione uma entrada em AGENTES e o arquivo .md.
O roteador passa a enxergá-lo automaticamente.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

from . import config

Frente = Literal["hotel", "juridico"]

# Fontes permitidas para busca na web. Restringir domínio é a principal
# defesa contra jurisprudência inventada: só entra o que tem link oficial.
FONTES_JURIDICAS = [
    "stf.jus.br",
    "stj.jus.br",
    "tst.jus.br",
    "cnj.jus.br",
    "tjsp.jus.br",
    "trf3.jus.br",
    "planalto.gov.br",
    "bcb.gov.br",
    "jusbrasil.com.br",
    "conjur.com.br",
    "migalhas.com.br",
]
FONTES_BANCARIAS = ["bcb.gov.br", "stj.jus.br", "planalto.gov.br"]


@dataclass(frozen=True)
class Agente:
    id: str
    nome: str
    frente: Frente
    descricao: str  # o que o roteador lê para decidir
    esforco: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    fontes_web: tuple[str, ...] = field(default_factory=tuple)
    max_buscas: int = 0

    def ferramentas(self) -> list[dict[str, Any]]:
        if not self.fontes_web:
            return []
        return [
            {
                "type": "web_search_20260318",
                "name": "web_search",
                "max_uses": self.max_buscas,
                "allowed_domains": list(self.fontes_web),
                "user_location": {"type": "approximate", "country": "BR"},
            }
        ]


AGENTES: dict[str, Agente] = {
    a.id: a
    for a in [
        # ───────────────────────────── HOTEL ─────────────────────────────
        Agente(
            id="hotel_ceo",
            nome="CEO / Direção Geral do Hotel",
            frente="hotel",
            descricao=(
                "Estratégia do hotel: posicionamento, decisões de investimento "
                "(CAPEX), metas anuais, parcerias, gestão de crise de reputação "
                "e priorização entre áreas. Usa quando a decisão cruza "
                "finanças, operação e marketing."
            ),
            esforco="high",
        ),
        Agente(
            id="hotel_cfo",
            nome="CFO do Hotel",
            frente="hotel",
            descricao=(
                "Finanças do hotel: DRE no padrão USALI, GOP/EBITDA, fluxo de "
                "caixa, budget, forecast, custos (CPOR, folha, CMV de A&B), "
                "viabilidade de reformas (VPL, TIR, payback), taxas de cartão "
                "e comissões."
            ),
            esforco="high",
        ),
        Agente(
            id="hotel_revenue",
            nome="Revenue Manager do Hotel",
            frente="hotel",
            descricao=(
                "Receita e distribuição: tarifas e precificação dinâmica, "
                "restrições (estadia mínima, CTA/CTD), leitura de pickup e "
                "sazonalidade, mix de canais (OTAs vs. reserva direta), "
                "comissões, paridade tarifária, pacotes e upsell."
            ),
            esforco="high",
        ),
        Agente(
            id="hotel_coo",
            nome="COO / Operações do Hotel",
            frente="hotel",
            descricao=(
                "Operação diária: recepção, governança/housekeeping, A&B, "
                "manutenção, escalas de equipe, POPs, auditorias de qualidade, "
                "tratamento de reclamações e incidentes operacionais."
            ),
            esforco="medium",
        ),
        Agente(
            id="hotel_mkt",
            nome="Marketing e Vendas Diretas do Hotel",
            frente="hotel",
            descricao=(
                "Atrair e converter hóspedes: tráfego pago (Google/Meta), "
                "conteúdo orgânico (Instagram/TikTok), Google Perfil da "
                "Empresa, scripts de WhatsApp, CRM, e-mail pré/pós-estadia, "
                "respostas a avaliações e reputação online."
            ),
            esforco="medium",
        ),
        # ──────────────────────────── JURÍDICO ───────────────────────────
        Agente(
            id="jur_bancario",
            nome="Direito Bancário",
            frente="juridico",
            descricao=(
                "Contratos bancários: revisional de juros (taxa média BACEN), "
                "anatocismo, Price/SAC, tarifas, seguro prestamista, fraudes "
                "PIX e golpes, superendividamento (Lei 14.181/21), busca e "
                "apreensão, negativação indevida. Faz cálculos revisionais."
            ),
            esforco="high",
            fontes_web=tuple(FONTES_BANCARIAS),
            max_buscas=5,
        ),
        Agente(
            id="jur_consumidor",
            nome="Direito do Consumidor",
            frente="juridico",
            descricao=(
                "Relações de consumo (CDC + CPC): vício e fato do produto, "
                "cobranças indevidas, repetição em dobro, dano moral, planos "
                "de saúde, aéreo, e-commerce, PROCON. Escolhe rito (JEC ou "
                "comum) e redige iniciais, contestações e recursos."
            ),
            esforco="high",
        ),
        Agente(
            id="jur_execucao_credor",
            nome="Execução (lado do credor)",
            frente="juridico",
            descricao=(
                "Recuperar crédito para o exequente: localizar bens "
                "(SISBAJUD com reiteração, RENAJUD, CNIB, SNIPER, Infojud), "
                "medidas atípicas (art. 139, IV, CPC), IDPJ, fraude à "
                "execução, penhora de salário e combate a impenhorabilidades."
            ),
            esforco="high",
        ),
        Agente(
            id="jur_execucao_defesa",
            nome="Defesa em Execução (lado do devedor)",
            frente="juridico",
            descricao=(
                "Defender executado ou terceiro: embargos à execução, exceção "
                "de pré-executividade, impugnação ao cumprimento de sentença, "
                "excesso de execução, prescrição (inclusive intercorrente), "
                "impenhorabilidades, embargos de terceiro."
            ),
            esforco="high",
        ),
        Agente(
            id="jur_imobiliario",
            nome="Direito Imobiliário",
            frente="juridico",
            descricao=(
                "Imobiliário: compra e venda, promessa, distrato (Lei "
                "13.786/18), locação (Lei 8.245/91), alienação fiduciária, "
                "due diligence de matrícula, condomínio, corretagem, "
                "arrendamento rural; matriz de riscos e cláusulas prontas."
            ),
            esforco="high",
        ),
        Agente(
            id="jur_jurisprudencia",
            nome="Pesquisa de Jurisprudência",
            frente="juridico",
            descricao=(
                "Pesquisa precedentes reais com link (STF, STJ, TJSP, TRF3, "
                "súmulas e temas repetitivos). Use SEMPRE que outra tarefa "
                "jurídica precisar de jurisprudência para fundamentar uma "
                "peça: rode-a na etapa 1 e a peça na etapa 2."
            ),
            esforco="high",
            fontes_web=tuple(FONTES_JURIDICAS),
            max_buscas=10,
        ),
        Agente(
            id="jur_operacao",
            nome="Operação Jurídica (prazos e fluxo)",
            frente="juridico",
            descricao=(
                "Controle de produção do escritório: contagem de prazos "
                "(dias úteis, DJEN, recesso), escada D0 a D-1, triagem "
                "P1/P2/P3, briefing de delegação, organização de pastas e "
                "gargalos da equipe."
            ),
            esforco="medium",
        ),
        Agente(
            id="jur_comercial",
            nome="Comercial e Marketing Jurídico",
            frente="juridico",
            descricao=(
                "Gerar receita para o escritório dentro do Provimento 205/2021 "
                "da OAB: honorários e propostas, contrato de honorários, "
                "funil de atendimento, reativação de carteira, conteúdo e "
                "tráfego pago jurídico, scripts de primeiro atendimento."
            ),
            esforco="medium",
        ),
        Agente(
            id="jur_gestao",
            nome="Gestão do Escritório (CEO/COO)",
            frente="juridico",
            descricao=(
                "Gestão do escritório como empresa: margem por área, "
                "precificação estratégica, metas e KPIs, contratação e "
                "remuneração, processos, tecnologia e automação (LegalOps)."
            ),
            esforco="high",
        ),
    ]
}

ARQUIVO_CONTEXTO = {"hotel": "hotel.md", "juridico": "escritorio.md"}


def ids() -> tuple[str, ...]:
    return tuple(sorted(AGENTES))


@cache
def _ler(caminho: str) -> str:
    from pathlib import Path

    return Path(caminho).read_text(encoding="utf-8").strip()


def persona(agente: Agente) -> str:
    return _ler(str(config.PASTA_AGENTES / f"{agente.id}.md"))


def regras_da_frente(frente: Frente) -> str:
    return _ler(str(config.PASTA_AGENTES / f"_regras_{frente}.md"))


def regras_comuns() -> str:
    return _ler(str(config.PASTA_AGENTES / "_regras_comuns.md"))


def contexto_negocio(frente: Frente) -> str:
    """Contexto do negócio: versionado + privado (não versionado).

    `contexto/<arquivo>` vai para o git; `contexto/privado/<arquivo>` não
    (dados sensíveis: números, clientes, honorários). Os dois são somados.
    """
    nome = ARQUIVO_CONTEXTO[frente]
    partes = []
    for caminho in (config.PASTA_CONTEXTO / nome, config.PASTA_CONTEXTO / "privado" / nome):
        if caminho.exists():
            partes.append(caminho.read_text(encoding="utf-8").strip())
    # Em servidor (Render, Railway) a pasta privado/ não existe: o mesmo
    # conteúdo pode vir de uma variável de ambiente secreta.
    variavel = os.getenv(f"ORQ_CONTEXTO_PRIVADO_{'HOTEL' if frente == 'hotel' else 'ESCRITORIO'}")
    if variavel:
        partes.append(variavel.strip())
    return "\n\n".join(partes) or "(contexto do negócio não preenchido)"


def system_prompt(agente: Agente) -> str:
    """System prompt do especialista. Precisa ser byte-a-byte estável entre
    execuções para o cache funcionar: nada de data, ID ou dado da demanda."""
    return "\n\n".join(
        [
            persona(agente),
            "# Regras da frente\n\n" + regras_da_frente(agente.frente),
            "# Regras comuns a todos os agentes\n\n" + regras_comuns(),
            "# Contexto do negócio\n\n" + contexto_negocio(agente.frente),
        ]
    )


def catalogo() -> str:
    """Catálogo que o roteador lê. Ordenado por id: serialização determinística
    mantém o prompt do roteador idêntico entre execuções (cache)."""
    linhas = []
    for frente in ("hotel", "juridico"):
        linhas.append(f"## Frente: {frente}")
        for agente_id in ids():
            a = AGENTES[agente_id]
            if a.frente == frente:
                linhas.append(f"- `{a.id}` — {a.nome}: {a.descricao}")
        linhas.append("")
    return "\n".join(linhas).strip()
