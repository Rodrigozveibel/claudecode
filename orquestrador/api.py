"""API HTTP para ligar o orquestrador a WhatsApp, e-mail, formulário do site
ou automações (n8n, Make, Zapier).

    pip install -e ".[api]"
    ORQ_TOKEN=um-segredo-longo uvicorn orquestrador.api:app --port 8000

    curl -X POST localhost:8000/demandas \\
      -H "Authorization: Bearer $ORQ_TOKEN" -H "Content-Type: application/json" \\
      -d '{"texto": "Recebi intimação hoje para contestar em 15 dias..."}'
"""

from __future__ import annotations

import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import agentes
from .orquestrador import processar

app = FastAPI(title="Orquestrador central", version="0.1.0")
_cliente = None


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
