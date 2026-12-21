import asyncio
import json
from datetime import date

import pytest


@pytest.fixture
def amb(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "as.db"))
    monkeypatch.setenv("ASAAS_API_KEY", "chave-de-teste")
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "tok")
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    from app import asaas, config, db, digisac
    config.settings.cache_clear(); db._conn = None
    r = {"reqs": [], "msgs": [], "status": "PENDING"}

    async def req(metodo, caminho, **kw):
        r["reqs"].append((metodo, caminho, kw.get("json")))
        if caminho == "/customers":
            return {"id": "cus_1"}
        if caminho == "/payments":
            n = sum(1 for x in r["reqs"] if x[1] == "/payments")
            return {"id": f"pay_{n}", "invoiceUrl": f"https://asaas/i/{n}"}
        return {"status": r["status"]}

    async def get_contato(cid):
        return {"data": {"number": "5512988887777"}}

    async def enviar(cid, texto, service_id=None):
        r["msgs"].append(texto)
    monkeypatch.setattr(asaas, "_req", req)
    monkeypatch.setattr(digisac, "get_contato", get_contato)
    monkeypatch.setattr(digisac, "enviar_texto", enviar)
    yield asaas, db, r
    config.settings.cache_clear(); db._conn = None


LEAD = {"contratante": {"nome_completo": "Fulano de Tal", "cpf": "52998224725", "email": "f@x.com",
                        "forma_pagamento": "parcelado", "parcelas": 5, "valor_divida": 15000}}
A = {"cid": "c1", "nome": "Fulano de Tal", "vencimento": "10/01/2027", "pagamento": "entrada + 5x"}


def test_calendario_entrada_mais_parcelas_mensais(amb):
    asaas, db, r = amb
    from app import honorarios
    itens = asaas.calendario(honorarios.plano(15000), "parcelado", 5, "10/01/2027")
    assert [i[0] for i in itens] == ["2027-01-10", "2027-02-10", "2027-03-10", "2027-04-10", "2027-05-10",
                                     "2027-06-10"]
    assert round(sum(i[1] for i in itens), 2) == honorarios.plano(15000)["fixo"]


def test_lancar_cria_cliente_e_cobrancas_uma_vez_so(amb):
    asaas, db, r = amb
    res = asyncio.run(asaas.lancar("tk", A, LEAD))
    assert len(res["cobrancas"]) == 6
    cli = next(x for x in r["reqs"] if x[1] == "/customers")[2]
    assert cli["cpfCnpj"] == "52998224725" and cli["mobilePhone"] == "12988887777"
    assert all(x[2]["billingType"] == "PIX" for x in r["reqs"] if x[1] == "/payments")
    n = len(r["reqs"])
    assert asyncio.run(asaas.lancar("tk", A, LEAD))["ja_lancado"] and len(r["reqs"]) == n


def test_lembretes_nao_repetem_e_param_ao_pagar(amb, monkeypatch):
    asaas, db, r = amb
    from app import agent
    avisos = []

    async def avisar(ctx, t, c):
        avisos.append(t)
    monkeypatch.setattr(agent, "_avisar_advogado", avisar)
    asaas._salvar({"p1": {"cid": "c1", "nome": "Fulano de Tal", "valor": 500.0, "venc": "2026-12-01", "link": "L",
                          "n": 1, "de": 1, "status": "PENDING", "enviados": []}})

    class Hoje:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 5, 14, 0, tzinfo=tz)   # 4 dias de atraso
    monkeypatch.setattr(asaas, "datetime", Hoje)
    assert asyncio.run(asaas.conferir_cobrancas()) == 1 and "identifiquei o pagamento" in r["msgs"][0]
    assert asyncio.run(asaas.conferir_cobrancas()) == 0       # não repete
    r["status"] = "RECEIVED"
    asaas._salvar({"p1": {**asaas._cobrancas()["p1"], "enviados": [], "status": "PENDING"}})
    assert asyncio.run(asaas.conferir_cobrancas()) == 0 and asaas._cobrancas()["p1"]["status"] == "PAGO"
    assert len(r["msgs"]) == 1


def test_atraso_longo_avisa_o_advogado_e_para(amb, monkeypatch):
    asaas, db, r = amb
    from app import agent
    avisos = []

    async def avisar(ctx, t, c):
        avisos.append(t)
    monkeypatch.setattr(agent, "_avisar_advogado", avisar)
    asaas._salvar({"p1": {"cid": "c1", "nome": "Fulano", "valor": 500.0, "venc": "2026-11-01", "link": "L",
                          "n": 1, "de": 1, "status": "PENDING", "enviados": []}})

    class Hoje:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 5, 14, 0, tzinfo=tz)
    monkeypatch.setattr(asaas, "datetime", Hoje)
    asyncio.run(asaas.conferir_cobrancas()); asyncio.run(asaas.conferir_cobrancas())
    assert avisos == ["PAGAMENTO ATRASADO"] and r["msgs"] == []


def test_webhook_exige_token_e_avisa_pagamento(amb, monkeypatch):
    asaas, db, r = amb
    from fastapi.testclient import TestClient
    from app import agent
    from app.main import app
    avisos = []

    async def avisar(ctx, t, c):
        avisos.append((t, c))
    monkeypatch.setattr(agent, "_avisar_advogado", avisar)
    asaas._salvar({"pay_9": {"cid": "c1", "nome": "Fulano", "valor": 500.0, "venc": "2027-01-10", "link": "L",
                             "n": 1, "de": 2, "status": "PENDING", "enviados": []}})
    c = TestClient(app)
    ev = {"event": "PAYMENT_RECEIVED", "payment": {"id": "pay_9"}}
    assert c.post("/webhook/asaas", json=ev).status_code == 403
    assert c.post("/webhook/asaas", json=ev, headers={"asaas-access-token": "tok"}).status_code == 200
    assert avisos[0][0] == "PAGAMENTO RECEBIDO" and asaas._cobrancas()["pay_9"]["status"] == "PAGO"
