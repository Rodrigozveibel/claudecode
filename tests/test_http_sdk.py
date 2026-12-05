"""Teste no nível HTTP: o SDK real monta e envia as requisições; um transporte
falso responde. Garante que os parâmetros que usamos (fallbacks, betas,
output_format + effort, tools, streaming) são aceitos pelo SDK instalado e
saem no formato certo, sem precisar de credencial nem gastar créditos."""

from __future__ import annotations

import json
from datetime import date

import anthropic
import httpx2
from anthropic import DefaultAsyncHttpxClient

from orquestrador import processar

ROTEAMENTO = {
    "frente": "juridico",
    "resumo": "Cobrança indevida em conta",
    "prioridade": "P2",
    "tarefas": [
        {"agente": "jur_jurisprudencia", "etapa": 1, "instrucao": "pesquise repetição em dobro"},
        {"agente": "jur_consumidor", "etapa": 2, "instrucao": "redija a inicial pelo consumidor"},
    ],
    "informacoes_faltantes": [],
    "exige_revisao_humana": True,
    "justificativa": "peça precisa de precedentes",
}


def _uso():
    return {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}


def _sse(texto: str) -> bytes:
    eventos = [
        ("message_start", {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [], "stop_reason": None, "stop_sequence": None, "usage": _uso()}}),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "", "citations": None}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": texto}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 7}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in eventos).encode()


async def test_requisicoes_reais_do_sdk():
    capturadas: list[tuple[dict, dict]] = []

    def responder(request: httpx2.Request) -> httpx2.Response:
        corpo = json.loads(request.content)
        capturadas.append((dict(request.headers), corpo))
        if corpo.get("stream"):
            n = sum(1 for _, c in capturadas if c.get("stream"))
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_sse(f"saida {n}"))
        mensagem = {
            "id": "msg_r",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(ROTEAMENTO)}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": _uso(),
        }
        return httpx2.Response(200, json=mensagem)

    client = anthropic.AsyncAnthropic(
        api_key="teste",
        base_url="https://api.exemplo.test",
        http_client=DefaultAsyncHttpxClient(transport=httpx2.MockTransport(responder)),
        max_retries=0,
    )
    ex = await processar("cobraram tarifa indevida", client=client, hoje=date(2026, 12, 5), registrar=False)

    assert len(capturadas) == 3  # roteador + 2 especialistas
    for headers, corpo in capturadas:
        assert "server-side-fallback-2026-07-01" in headers.get("anthropic-beta", "")
        assert corpo["model"] == "claude-opus-5-5"
        assert corpo["fallbacks"] == "default"
        assert "output_format" not in corpo  # forma antiga e obsoleta
        assert "thinking" not in corpo  # Opus 5.5: adaptativo por padrão
        assert "temperature" not in corpo

    _, roteador = capturadas[0]
    assert roteador["output_config"]["effort"] == "low"
    assert roteador["output_config"]["format"]["type"] == "json_schema"
    assert "stream" not in roteador or roteador["stream"] is False

    _, pesquisa = capturadas[1]
    assert pesquisa["stream"] is True
    assert pesquisa["tools"][0]["type"] == "web_search_20260318"
    assert "stj.jus.br" in pesquisa["tools"][0]["allowed_domains"]

    _, peca = capturadas[2]
    assert "tools" not in peca
    assert "saida 1" in peca["messages"][0]["content"]  # resultado da etapa 1 chegou

    assert ex.roteamento.tarefas[1].agente == "jur_consumidor"
    assert ex.resposta_final == "saida 2"
