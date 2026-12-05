"""API HTTP: webhook do WhatsApp e endpoint genérico para e-mail, formulário
do site ou automações (n8n, Make, Zapier).

    pip install -e ".[api]"
    ORQ_TOKEN=um-segredo-longo uvicorn orquestrador.api:app --port 8000 --workers 1

Use um único worker: o agrupamento de mensagens do WhatsApp fica em memória.

    curl -X POST localhost:8000/demandas \\
      -H "Authorization: Bearer $ORQ_TOKEN" -H "Content-Type: application/json" \\
      -d '{"texto": "Recebi intimação hoje para contestar em 15 dias..."}'
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from functools import partial

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import agentes
from .orquestrador import processar
from .whatsapp_api import ClienteWhatsApp, ConfigWhatsApp
from .whatsapp_canal import CanalWhatsApp, assinatura_valida

logging.basicConfig(level=os.getenv("ORQ_LOG_NIVEL", "INFO"))

app = FastAPI(title="Orquestrador central", version="0.2.0")
_cliente = None
_canal: CanalWhatsApp | None = None


def _client():
    """Um cliente por processo: reaproveita conexões HTTP entre demandas."""
    global _cliente
    if _cliente is None:
        import anthropic

        _cliente = anthropic.AsyncAnthropic()
    return _cliente


def _autenticar(authorization: str = Header(default="")) -> None:
    token = os.getenv("ORQ_TOKEN")
    if not token:
        raise HTTPException(503, "Defina ORQ_TOKEN antes de expor a API.")
    enviado = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(enviado, token):
        raise HTTPException(401, "Token inválido.")


class PedidoDemanda(BaseModel):
    texto: str = Field(min_length=3, max_length=200_000)
    agente: str | None = None
    so_rotear: bool = False


@app.get("/agentes")
def listar(_: None = Depends(_autenticar)) -> list[dict[str, str]]:
    return [
        {"id": a.id, "nome": a.nome, "frente": a.frente, "descricao": a.descricao}
        for a in (agentes.AGENTES[i] for i in agentes.ids())
    ]


@app.post("/demandas")
async def criar(pedido: PedidoDemanda, _: None = Depends(_autenticar)) -> dict:
    if pedido.agente and pedido.agente not in agentes.AGENTES:
        raise HTTPException(422, f"Agente desconhecido: {pedido.agente}")
    ex = await processar(pedido.texto, client=_client(), agente=pedido.agente, so_rotear=pedido.so_rotear)
    return {
        "id": ex.id,
        "roteamento": ex.roteamento.model_dump(),
        "avisos": ex.avisos,
        "resposta": ex.resposta_final,
        "markdown": ex.markdown(),
        "fontes": [{"titulo": f.titulo, "url": f.url} for f in ex.fontes()],
        "consumo": ex.consumo_total().to_dict(),
    }


@app.get("/")
def saude() -> dict[str, object]:
    """Verificação de saúde para a plataforma de hospedagem."""
    return {"status": "ok", "whatsapp_configurado": ConfigWhatsApp.do_ambiente() is not None}


# ─────────────────────────────── WhatsApp ───────────────────────────────


def _canal_whatsapp() -> CanalWhatsApp:
    global _canal
    if _canal is None:
        cfg = ConfigWhatsApp.do_ambiente()
        if cfg is None:
            raise HTTPException(503, "WhatsApp não configurado: defina as variáveis WHATSAPP_*.")
        if not cfg.numeros_autorizados:
            logging.getLogger(__name__).warning(
                "WHATSAPP_NUMEROS_AUTORIZADOS vazio: todas as mensagens serão ignoradas."
            )
        _canal = CanalWhatsApp(cfg, ClienteWhatsApp(cfg), partial(processar, client=_client()))
    return _canal


@app.get("/whatsapp/webhook")
def whatsapp_verificar(
    modo: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    desafio: str = Query("", alias="hub.challenge"),
) -> PlainTextResponse:
    """A Meta chama esta URL uma vez, ao configurar o webhook."""
    cfg = ConfigWhatsApp.do_ambiente()
    if cfg and modo == "subscribe" and secrets.compare_digest(token, cfg.verify_token):
        return PlainTextResponse(desafio)
    raise HTTPException(403, "Token de verificação inválido.")


@app.post("/whatsapp/webhook")
async def whatsapp_receber(request: Request) -> dict[str, bool]:
    canal = _canal_whatsapp()
    corpo = await request.body()
    if not assinatura_valida(canal.cfg.app_secret, corpo, request.headers.get("x-hub-signature-256")):
        raise HTTPException(401, "Assinatura inválida.")
    try:
        payload = json.loads(corpo)
    except json.JSONDecodeError as e:
        raise HTTPException(400, "JSON inválido.") from e
    canal.agendar(payload)  # responde já; o trabalho segue em segundo plano
    return {"ok": True}
