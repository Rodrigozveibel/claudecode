"""Decide se a conversa veio do criativo RCPCC (fluxo completo) ou não (filtro rápido de uma pergunta).

Ordem de confiabilidade:
1. Conexão dedicada à campanha (serviceId) - 100% confiável.
2. ID do anúncio no referral do Click-to-WhatsApp, se o Digisac repassar no webhook.
3. Anúncio patrocinado clicado (data.ctwaContext do Digisac: título e texto do criativo).
4. Texto pré-preenchido do link do anúncio (ex.: "Quero revisar meu contrato #RCPCC") ou palavra-chave.
"""
from __future__ import annotations

import json
import unicodedata

from .config import settings


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


# Palavras que marcam um anúncio de dívida/contrato BANCÁRIO (sem "dívida" sozinha: o anúncio de cobrança também usa)
_BANCARIO = ("banc", "juros", "emprestimo", "financiamento", "cheque especial", "consignado", "cartao de credito",
             "revisional", "revisao de contrato", "revisar contrato")


def contexto_anuncio(msg: dict) -> dict | None:
    """Título e texto do anúncio patrocinado que o lead clicou (Click-to-WhatsApp), se o Digisac repassou."""
    d = msg.get("data") if isinstance(msg.get("data"), dict) else {}
    c = d.get("ctwaContext") or d.get("referral") or d.get("externalAdReply")
    if not isinstance(c, dict):
        return None
    titulo = " ".join(str(c.get("title") or c.get("headline") or "").split())
    texto = " ".join(str(c.get("description") or c.get("body") or "").split())
    if not (titulo or texto or c.get("sourceUrl") or c.get("source_url")):
        return None
    return {"titulo": titulo, "texto": texto}


def anuncio_bancario(ad: dict) -> bool:
    t = _norm(f"{ad.get('titulo', '')} {ad.get('texto', '')}")
    return any(p in t for p in _BANCARIO) or any(_norm(g) in t for g in settings().lista("rcpcc_gatilhos") if g)


def rotulo_anuncio(ad: dict) -> str:
    return f"anúncio patrocinado \"{ad['titulo'] or ad['texto'][:70]}\""


def detectar(evento: dict, msg: dict) -> tuple[str, str]:
    """Retorna (fluxo, motivo). fluxo: 'rcpcc' ou 'geral'."""
    s = settings()
    if msg.get("serviceId") and msg["serviceId"] in s.lista("rcpcc_service_ids"):
        return "rcpcc", "conexão dedicada à campanha"
    bruto = json.dumps(evento, ensure_ascii=False)
    for ad in s.lista("rcpcc_ad_ids"):
        if ad and ad in bruto:
            return "rcpcc", f"anúncio {ad}"
    ad = contexto_anuncio(msg)
    if ad:
        if anuncio_bancario(ad):
            return "rcpcc", rotulo_anuncio(ad)
        return "geral", f"{rotulo_anuncio(ad)}, sobre: {ad['texto'][:160]}"
    texto = _norm(msg.get("text") or "")
    for g in s.lista("rcpcc_gatilhos"):
        if g and _norm(g) in texto:
            return "rcpcc", f"gatilho '{g}'"
    return "geral", "sem marca do criativo"
