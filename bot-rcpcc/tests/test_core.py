import asyncio
import json

import pytest

from app import bacen, score


def test_taxa_implicita_price():
    # R$ 50.000 em 48x de R$ 1.623,57 ~= 2,00% a.m.
    assert abs(bacen.taxa_implicita_mensal(50_000, 1_630.09, 48) - 2.0) < 0.01


def test_anual():
    assert bacen.mensal_para_anual(2.0) == pytest.approx(26.82, 0.01)


def test_score_quente():
    pts, classe, _ = score.pontuar({"valor_financiado": 60_000, "potencial_juros": "forte",
                                    "modalidade": "veiculo", "tem_contrato_em_maos": True,
                                    "parcelas_restantes": 30})
    assert classe == "quente" and pts >= 55


def test_score_frio():
    _, classe, _ = score.pontuar({"valor_financiado": 25_000, "potencial_juros": "fraco"})
    assert classe == "frio"


def test_prescricao_desqualifica():
    _, classe, _ = score.pontuar({"valor_financiado": 90_000, "potencial_juros": "forte", "ano_contrato": 2010})
    assert classe == "desqualificado"


def test_busca_apreensao_sempre_quente():
    _, classe, _ = score.pontuar({"risco_busca_apreensao": True})
    assert classe == "quente"


def test_tools_schema_strict_valido():
    from app.agent import TOOLS
    for t in TOOLS:
        s = t["input_schema"]
        if t.get("strict"):  # strict exige todos os campos em required
            assert set(s["required"]) == set(s["properties"])
        json.dumps(t)


def test_webhook_ignora_eco_e_deduplica(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    monkeypatch.setenv("DEBOUNCE_SEGUNDOS", "999")
    from app import config, db
    config.settings.cache_clear(); db._conn = None
    from fastapi.testclient import TestClient
    from app.main import app, _pendentes
    c = TestClient(app)
    ev = {"event": "message.created", "data": {"id": "m1", "type": "chat", "text": "oi",
                                              "contactId": "c1", "isFromMe": False}}
    assert c.post("/webhook/digisac?secret=errado", json=ev).status_code == 403
    c.post("/webhook/digisac?secret=x", json=ev)
    c.post("/webhook/digisac?secret=x", json=ev)  # repetido
    assert len(_pendentes["c1"]) == 1
    # atendente humano responde -> robô pausa
    c.post("/webhook/digisac?secret=x", json={"event": "message.created", "data": {
        "id": "m2", "type": "chat", "text": "assumi", "contactId": "c1", "isFromMe": True}})
    assert db.get_conversa("c1")["pausado_ate"] > 0


def test_bacen_ao_vivo():
    r = asyncio.run(bacen.comparar("veiculo", "03/2022", taxa_contrato_mensal=3.5))
    if "erro" in r:
        pytest.skip("BACEN indisponível")
    assert r["media_bacen_am"] == pytest.approx(2.02) and r["potencial_juros"] == "forte"


def test_dani_nao_entra_em_conversa_da_equipe(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "h.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    monkeypatch.setenv("DEBOUNCE_SEGUNDOS", "999")
    from app import config, db
    config.settings.cache_clear(); db._conn = None
    from fastapi.testclient import TestClient
    from app.main import app, _pendentes
    _pendentes.clear()
    db.kv_set("dani_user_id", "DANI")
    c = TestClient(app)

    def ev(**d):
        base = {"id": d.pop("id"), "contactId": d.pop("cid"), "type": "chat", "text": "Quero revisar meu contrato"}
        return {"event": "message.created", "data": {**base, **d}}

    # 1) chamado atribuído a um atendente humano: Dani não pega
    c.post("/webhook/digisac?secret=x", json=ev(id="m1", cid="eq1", ticketUserId="RODRIGO"))
    assert "eq1" not in _pendentes
    # 2) chamado atribuído à própria Dani: ela atende
    c.post("/webhook/digisac?secret=x", json=ev(id="m2", cid="eq2", ticketUserId="DANI"))
    assert "eq2" in _pendentes
    # 3) eco da própria Dani (mesmo antes de marcar 'enviados') não cala a conversa
    c.post("/webhook/digisac?secret=x", json=ev(id="m3", cid="eq2", isFromMe=True, userId="DANI"))
    assert db.get_conversa("eq2")["status"] != "humano"
    # 4) alguém da equipe escreveu: Dani sai da conversa de vez
    c.post("/webhook/digisac?secret=x", json=ev(id="m4", cid="eq3", isFromMe=True, userId="RODRIGO"))
    assert db.get_conversa("eq3")["status"] == "humano"
    # 5) número dos avisos ao advogado: nunca entra no funil; só vai para as ordens ("Dani, ...")
    db.kv_set("contato_advogado", "eq4")
    c.post("/webhook/digisac?secret=x", json=ev(id="m5", cid="eq4"))
    assert db.get_conversa("eq4")["status"] == "triagem" and db.get_lead("eq4") == {}
    monkeypatch.setenv("COMANDOS_ADVOGADO", "false"); config.settings.cache_clear()
    _pendentes.pop("eq4", None)
    c.post("/webhook/digisac?secret=x", json=ev(id="m6", cid="eq4"))
    assert "eq4" not in _pendentes
    _pendentes.clear()
    config.settings.cache_clear(); db._conn = None


def test_grupos_nunca_sao_atendidos():
    from app.main import _eh_grupo
    assert _eh_grupo({"isGroup": True})
    assert _eh_grupo({"contact": {"isGroup": True}})
    assert _eh_grupo({"idFromService": "120363025555555555@g.us"})
    assert _eh_grupo({"number": "5512999999999-1600000000"})
    assert not _eh_grupo({"number": "5511900000001", "isGroup": False})
    assert not _eh_grupo({})


def test_grupo_com_numero_de_18_digitos():
    from app.main import _eh_grupo
    assert _eh_grupo({"number": "120363160216837872", "isGroup": None})
    assert not _eh_grupo({"number": "5522998831140"})


def test_grupo_pelo_formato_real_do_digisac():
    from app.main import _eh_grupo
    assert _eh_grupo({"isGroup": None, "data": {"number": "120363160216837872", "groupSettings": {}}})
    assert not _eh_grupo({"data": {"number": "5522998831140", "botIsRunning": True}})


def test_contato_conhecido():
    from app.main import _contato_conhecido
    assert _contato_conhecido({"internalName": "Bruno - Filho da Sandra"})
    assert _contato_conhecido({"isMyContact": True})
    assert _contato_conhecido({"defaultUserId": "abc"})
    assert not _contato_conhecido({"name": "~€", "internalName": None, "isMyContact": False, "personId": None})


def test_levantamento_verbal_basta_para_produto_de_conta_corrente():
    # cartão de R$ 35 mil, sem foto do contrato e sem análise de taxa: dá para seguir (antes ficava "frio")
    _, classe, motivos = score.pontuar({"valor_divida_atual": 35_000, "modalidade": "cartao_rotativo"})
    assert classe == "quente" and any("levantamento verbal" in m for m in motivos)
    # taxa já conferida e dentro da média: não ganha o bônus
    _, classe, _ = score.pontuar({"valor_divida_atual": 35_000, "modalidade": "cartao_rotativo",
                                  "potencial_juros": "fraco"})
    assert classe != "quente"
    # consignado não é produto de conta corrente
    _, classe, _ = score.pontuar({"valor_divida_atual": 35_000, "modalidade": "consignado_inss"})
    assert classe != "quente"
