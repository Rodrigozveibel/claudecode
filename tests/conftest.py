"""Cliente falso que imita `AsyncAnthropic().beta.messages` (parse e stream).

Permite testar o fluxo inteiro sem chamar a API. As respostas usam os tipos
reais do SDK para pegar erros de atributo."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from anthropic.types.beta import (
    BetaCitationsWebSearchResultLocation,
    BetaMessage,
    BetaServerToolUsage,
    BetaTextBlock,
    BetaUsage,
)

from orquestrador import agentes, config


def usage(entrada=100, saida=50, cache_leitura=0, cache_escrita=0, buscas=0) -> BetaUsage:
    return BetaUsage.model_construct(
        input_tokens=entrada,
        output_tokens=saida,
        cache_read_input_tokens=cache_leitura,
        cache_creation_input_tokens=cache_escrita,
        server_tool_use=BetaServerToolUsage.model_construct(web_search_requests=buscas, web_fetch_requests=0),
    )


def texto(t: str, url: str | None = None) -> BetaTextBlock:
    citations = None
    if url:
        citations = [
            BetaCitationsWebSearchResultLocation.model_construct(
                type="web_search_result_location", url=url, title=f"Título {url}", cited_text="trecho", encrypted_index="x"
            )
        ]
    return BetaTextBlock.model_construct(type="text", text=t, citations=citations)


def mensagem(*blocos: Any, stop_reason: str = "end_turn", u: BetaUsage | None = None, container_id: str | None = None) -> BetaMessage:
    container = None
    if container_id:
        from types import SimpleNamespace

        container = SimpleNamespace(id=container_id)
    return BetaMessage.model_construct(
        id="msg_teste",
        type="message",
        role="assistant",
        model=config.MODELO,
        content=list(blocos),
        stop_reason=stop_reason,
        stop_details=None,
        container=container,
        usage=u or usage(),
    )


def agente_do_system(system: list[dict[str, Any]]) -> str:
    """Descobre qual especialista foi chamado pelo system prompt."""
    texto_system = system[0]["text"]
    for agente_id, agente in agentes.AGENTES.items():
        if texto_system.startswith(agentes.persona(agente)):
            return agente_id
    return "consolidador"


class _Stream:
    def __init__(self, msg: BetaMessage):
        self._msg = msg

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self) -> BetaMessage:
        return self._msg


class FakeMessages:
    def __init__(self, roteamento: Any, responder: Callable[[str, dict[str, Any]], BetaMessage]):
        self.roteamento = roteamento
        self.responder = responder
        self.parse_calls: list[dict[str, Any]] = []
        self.stream_calls: list[tuple[str, dict[str, Any]]] = []

    async def parse(self, **kwargs: Any):
        self.parse_calls.append(kwargs)
        from types import SimpleNamespace

        return SimpleNamespace(
            parsed_output=self.roteamento,
            stop_reason="end_turn",
            stop_details=None,
            usage=usage(entrada=200, saida=80, cache_leitura=1500),
        )

    def stream(self, **kwargs: Any) -> _Stream:
        quem = agente_do_system(kwargs["system"])
        # copia rasa das mensagens: o código pode anexar à lista depois
        self.stream_calls.append((quem, {**kwargs, "messages": list(kwargs["messages"])}))
        return _Stream(self.responder(quem, kwargs))


class FakeClient:
    def __init__(self, roteamento: Any, responder: Callable[[str, dict[str, Any]], BetaMessage]):
        from types import SimpleNamespace

        self.messages_fake = FakeMessages(roteamento, responder)
        self.beta = SimpleNamespace(messages=self.messages_fake)


@pytest.fixture(autouse=True)
def pastas_temporarias(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PASTA_LOGS", tmp_path / "logs")
    monkeypatch.setattr(config, "PASTA_SAIDAS", tmp_path / "saidas")
    yield tmp_path
