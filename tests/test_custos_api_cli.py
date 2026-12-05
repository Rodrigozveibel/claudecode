import pytest
from conftest import usage

from orquestrador.custos import Consumo


def test_custo_opus_5_5():
    c = Consumo()
    c.somar_usage(usage(entrada=1_000_000, saida=1_000_000, cache_leitura=1_000_000, cache_escrita=1_000_000, buscas=10))
    # 4 + 20 + 0,20 + 5 + 10 buscas × 0,01
    assert c.custo_usd() == pytest.approx(29.30)
    assert c.taxa_cache() == pytest.approx(0.333, abs=0.001)


def test_soma_de_consumos():
    a = Consumo(entrada=10, saida=5)
    b = Consumo(entrada=1, cache_leitura=7, buscas_web=2)
    assert (a + b).to_dict()["entrada"] == 11
    assert (a + b).buscas_web == 2


def test_cli_listar(capsys):
    from orquestrador.__main__ import main

    assert main(["--listar"]) == 0
    saida = capsys.readouterr().out
    assert "jur_jurisprudencia" in saida and "hotel_revenue" in saida


def test_api_exige_token(monkeypatch):
    fastapi = pytest.importorskip("fastapi")  # noqa: F841
    from fastapi.testclient import TestClient

    from orquestrador import api

    client = TestClient(api.app)
    monkeypatch.delenv("ORQ_TOKEN", raising=False)
    assert client.get("/agentes").status_code == 503

    monkeypatch.setenv("ORQ_TOKEN", "segredo")
    assert client.get("/agentes", headers={"Authorization": "Bearer errado"}).status_code == 401
    r = client.get("/agentes", headers={"Authorization": "Bearer segredo"})
    assert r.status_code == 200 and len(r.json()) == 14

    r = client.post(
        "/demandas",
        json={"texto": "abc", "agente": "nao_existe"},
        headers={"Authorization": "Bearer segredo"},
    )
    assert r.status_code == 422
