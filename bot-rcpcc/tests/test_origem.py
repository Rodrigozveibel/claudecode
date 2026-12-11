import asyncio

from app import config, db, origem


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "o.db"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.settings.cache_clear(); db._conn = None


def test_gatilho_texto_do_anuncio(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    assert origem.detectar({}, {"text": "Olá! Quero REVISAR MEU CONTRATO"})[0] == "rcpcc"
    assert origem.detectar({}, {"text": "Oi, fui demitido sem receber"})[0] == "geral"


def test_conexao_dedicada_e_ad_id(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, RCPCC_SERVICE_IDS="svc-campanha", RCPCC_AD_IDS="120210000")
    assert origem.detectar({}, {"serviceId": "svc-campanha", "text": "oi"})[0] == "rcpcc"
    ev = {"data": {"text": "oi", "data": {"referral": {"source_id": "120210000"}}}}
    assert origem.detectar(ev, ev["data"])[0] == "rcpcc"


def test_modo_silencio_nao_responde_outras_areas(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, OUTRAS_AREAS_MODO="silencio")
    from app import main
    chamado = []

    async def fake_responder(*a, **k):
        chamado.append(1); return "x", []
    monkeypatch.setattr(main.agent, "responder", fake_responder)
    db.get_conversa("g1"); db.salvar_conversa("g1", fluxo="geral", origem="sem marca")
    asyncio.run(main._atender("g1", [{"id": "1", "type": "chat", "text": "oi"}]))
    assert chamado == []


def test_lead_geral_vira_rcpcc_quando_cita_o_criativo(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, WEBHOOK_SECRET="x", DEBOUNCE_SEGUNDOS="999")
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    def ev(i, t):
        return {"event": "message.created", "data": {"id": i, "type": "chat", "text": t, "contactId": "c2"}}
    c.post("/webhook/digisac?secret=x", json=ev("a", "boa tarde"))
    assert db.get_conversa("c2")["fluxo"] == "geral"
    c.post("/webhook/digisac?secret=x", json=ev("b", "vi o anúncio, juros abusivos no carro"))
    assert db.get_conversa("c2")["fluxo"] == "rcpcc"


def test_transferir_atendimento_usa_departamento_geral(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, DIGISAC_DEPARTAMENTO_ATENDIMENTO_ID="dep-geral")
    from app import agent, digisac
    chamadas = []

    async def fake_transfer(cid, comentario, depto=None):
        chamadas.append((cid, depto))
    monkeypatch.setattr(digisac, "transferir_ticket", fake_transfer)
    ctx = agent.Contexto(contact_id="t1")
    asyncio.run(agent.executar_tool(ctx, "transferir_atendimento", {"resumo": "dúvida trabalhista"}))
    assert chamadas == [("t1", "dep-geral")] and ctx.status_novo == "humano"
    assert "transferir_atendimento" in [t["name"] for t in agent.TOOLS]


# ---- anúncio patrocinado (Click-to-WhatsApp): o Digisac manda o criativo em data.ctwaContext ----
def _msg_anuncio(titulo, texto, mid="a1"):
    return {"id": mid, "type": "chat", "isFromMe": False, "text": "Olá! Posso ter mais informações sobre isso?",
            "data": {"isFirst": True, "ctwaContext": {"title": titulo, "description": texto,
                                                       "sourceUrl": "https://fb.me/x", "conversionSource": "FB_Ads"}}}


BANCARIO = ("Análise do seu contrato bancário",
            "Dívida com banco pode ter cobrança irregular. Envie uma mensagem para entender se o seu caso pode ser analisado.")


def test_anuncio_bancario_vira_rcpcc(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    m = _msg_anuncio(*BANCARIO)
    fluxo, motivo = origem.detectar({"data": m}, m)
    assert fluxo == "rcpcc" and "Análise do seu contrato bancário" in motivo


def test_anuncio_de_outra_area_fica_na_triagem_com_o_assunto(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    m = _msg_anuncio("Seu imóvel atrasou?", "Atraso na entrega da obra pode gerar indenização.")
    fluxo, motivo = origem.detectar({"data": m}, m)
    assert fluxo == "geral" and motivo.startswith("anúncio patrocinado") and "obra" in motivo
    m = _msg_anuncio("Tem alguém te devendo?", "Recupere a dívida com segurança.")
    assert origem.detectar({"data": m}, m)[0] == "geral"  # "dívida" sozinha não é bancário


def test_mensagem_sem_anuncio_nao_tem_contexto():
    assert origem.contexto_anuncio({"text": "oi", "data": {"ack": 1}}) is None
    assert origem.contexto_anuncio({"text": "oi"}) is None


def test_webhook_com_anuncio_marca_fluxo_rcpcc(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, WEBHOOK_SECRET="x", DEBOUNCE_SEGUNDOS="999")
    from fastapi.testclient import TestClient
    from app import main
    c = TestClient(main.app)
    m = _msg_anuncio(*BANCARIO) | {"contactId": "ad1"}
    c.post("/webhook/digisac?secret=x", json={"event": "message.created", "data": m})
    conv = db.get_conversa("ad1")
    assert conv["fluxo"] == "rcpcc" and "contrato bancário" in conv["origem"]


def test_conteudo_mostra_o_anuncio_para_a_dani(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import main
    blocos, _ = asyncio.run(main._montar_conteudo([_msg_anuncio(*BANCARIO)]))
    textos = " ".join(b.get("text", "") for b in blocos)
    assert "Análise do seu contrato bancário" in textos and "Não pergunte de qual anúncio" in textos


def test_anuncio_achado_no_historico_corrige_o_fluxo_uma_vez(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, DIGISAC_TOKEN="t")
    from app import digisac, main
    chamadas = []

    async def historico(cid, n=10):
        chamadas.append(cid)
        return [{"id": "z", "type": "chat", "isFromMe": True, "text": "qual anúncio?", "data": {}},
                {"id": "y", "type": "chat", "isFromMe": False, "text": "Sobre o anúncio", "data": {}},
                _msg_anuncio(*BANCARIO, mid="x")]
    monkeypatch.setattr(digisac, "listar_mensagens", historico)
    db.get_conversa("h1"); db.salvar_conversa("h1", fluxo="geral", origem="sem marca do criativo")
    ad = asyncio.run(main._anuncio_tardio("h1", db.get_conversa("h1")))
    assert ad and db.get_conversa("h1")["fluxo"] == "rcpcc"
    db.get_conversa("h2"); db.salvar_conversa("h2", fluxo="geral", origem="sem marca do criativo")

    async def vazio(cid, n=10):
        chamadas.append(cid); return []
    monkeypatch.setattr(digisac, "listar_mensagens", vazio)
    assert asyncio.run(main._anuncio_tardio("h2", db.get_conversa("h2"))) is None
    assert asyncio.run(main._anuncio_tardio("h2", db.get_conversa("h2"))) is None  # só consulta uma vez
    assert chamadas == ["h1", "h2"]


def test_etiqueta_soma_sem_apagar_as_da_equipe(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, DIGISAC_TOKEN="t")
    from app import digisac, main
    estado = {"tags": [{"id": "equipe-1"}]}
    puts = []

    class Resp:
        def __init__(self, code, body): self.status_code, self._b, self.text = code, body, ""
        def json(self): return self._b

    class Cli:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, path, params=None):
            if path == "/tags":
                return Resp(200, {"data": [{"id": "tag-ig", "label": "Lead Bancário Instagram"}]})
            return Resp(200, {"id": "x", "tags": list(estado["tags"])})
        async def put(self, path, json=None):
            puts.append(json); estado["tags"] = [{"id": i} for i in json["tagIds"]]; return Resp(200, {})
        async def post(self, *a, **k): raise AssertionError("não deveria criar etiqueta")
    monkeypatch.setattr(digisac, "_client", lambda: Cli())
    digisac._TAGS.clear()
    r = asyncio.run(main._etiquetar_lead_anuncio("x"))
    assert r["ok"] and puts == [{"tagIds": ["equipe-1", "tag-ig"]}]
    assert asyncio.run(main._etiquetar_lead_anuncio("x"))["pulado"]  # só uma vez por contato


def test_etiqueta_nao_grava_se_nao_ler_as_atuais(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, DIGISAC_TOKEN="t")
    from app import digisac

    class Resp:
        def __init__(self, code, body): self.status_code, self._b, self.text = code, body, ""
        def json(self): return self._b

    class Cli:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, path, params=None):
            return Resp(200, {"data": [{"id": "tag-ig", "label": "lead bancario instagram"}]}) if path == "/tags" \
                else Resp(200, {"id": "x"})
        async def put(self, *a, **k): raise AssertionError("não pode gravar sem ler as etiquetas atuais")
    monkeypatch.setattr(digisac, "_client", lambda: Cli())
    digisac._TAGS.clear()
    assert asyncio.run(digisac.etiquetar("x", "Lead Bancário Instagram"))["ok"] is False
