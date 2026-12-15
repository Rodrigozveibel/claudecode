"""Regra dos 20 minutos: se ninguém da equipe responder o contato, a Dani assume."""
import asyncio

from fastapi.testclient import TestClient


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "a.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    from app import config, db, main
    config.settings.cache_clear(); db._conn = None
    db.kv_set("dani_user_id", "DANI")
    return db, main


def _fim():
    from app import config, db
    config.settings.cache_clear(); db._conn = None


def test_relogio_comeca_quando_o_contato_fala_e_para_quando_a_equipe_responde(tmp_path, monkeypatch):
    db, main = _setup(tmp_path, monkeypatch)
    from app import digisac
    db.get_conversa("c")
    db.salvar_conversa("c", status="humano", fluxo="rcpcc", pausado_ate=main.time.time() + 3600)
    asyncio.run(main._atender("c", [{"id": "1", "type": "chat", "text": "e aí?"}]))
    inicio = db.get_conversa("c")["aguardando_desde"]
    assert inicio > 0
    asyncio.run(main._atender("c", [{"id": "2", "type": "chat", "text": "alguém?"}]))
    assert db.get_conversa("c")["aguardando_desde"] == inicio  # conta da 1ª mensagem sem resposta
    # alguém da equipe escreveu: relógio zera
    monkeypatch.setattr(digisac, "listar_mensagens", None)
    c = TestClient(main.app)
    c.post("/webhook/digisac?secret=x", json={"event": "message.created", "data": {
        "id": "eq1", "contactId": "c", "isFromMe": True, "userId": "HUMANO", "type": "chat", "text": "oi"}})
    assert db.get_conversa("c")["aguardando_desde"] == 0
    # chamado com atendente no Digisac: a Dani fica calada, mas o relógio corre
    c.post("/webhook/digisac?secret=x", json={"event": "message.created", "data": {
        "id": "l3", "contactId": "c", "isFromMe": False, "ticketUserId": "HUMANO", "type": "chat", "text": "?"}})
    assert db.get_conversa("c")["aguardando_desde"] > 0
    _fim()


def test_dani_assume_depois_de_20_min(tmp_path, monkeypatch):
    db, main = _setup(tmp_path, monkeypatch)
    from app import digisac
    agora = main.time.time()
    chamadas = []

    async def atender(cid, msgs, nota_extra=None):
        chamadas.append((cid, [m["id"] for m in msgs], nota_extra))
    conversas = {
        # a equipe falou, o contato perguntou e ninguém respondeu
        "a": [{"id": "a3", "type": "chat", "text": "e o valor?", "isFromMe": False},
              {"id": "a2", "type": "ticket"},
              {"id": "a1", "type": "chat", "text": "Vou ver e te falo", "isFromMe": True, "userId": "HUMANO"}],
        # só agradeceu: não precisa da Dani
        "b": [{"id": "b2", "type": "chat", "text": "ok obrigado", "isFromMe": False},
              {"id": "b1", "type": "chat", "text": "Seu processo andou", "isFromMe": True, "userId": "HUMANO"}],
        # a equipe respondeu e o aviso se perdeu
        "c": [{"id": "c2", "type": "chat", "text": "Respondido", "isFromMe": True, "userId": "HUMANO"},
              {"id": "c1", "type": "chat", "text": "?", "isFromMe": False}],
        # a Dani transferiu e ninguém apareceu (resposta automática do Digisac não conta como resposta)
        "d": [{"id": "d2", "type": "chat", "text": "Em breve um atendente", "isFromMe": True, "isFromBot": True},
              {"id": "d1", "type": "chat", "text": "Vou chamar a equipe", "isFromMe": True, "userId": "DANI"}],
        # ainda dentro dos 20 min
        "e": [{"id": "e1", "type": "chat", "text": "?", "isFromMe": False}],
    }

    async def listar(cid, n=10):
        return conversas[cid]
    monkeypatch.setattr(main, "_atender", atender)
    monkeypatch.setattr(digisac, "listar_mensagens", listar)
    for cid, st, min_ in (("a", "humano", 25), ("b", "humano", 30), ("c", "humano", 40), ("d", "humano", 21),
                          ("e", "humano", 5)):
        db.get_conversa(cid)
        db.salvar_conversa(cid, status=st, fluxo="rcpcc", followups=3, pausado_ate=agora + 3600,
                           aguardando_desde=agora - min_ * 60)
    db.salvar_lead("a", {"_perfil": "cliente"}, None, None)
    assert asyncio.run(main._rodar_assumir()) == 2
    assert [c[:2] for c in chamadas] == [("a", ["a3"]), ("d", [])]
    nota = chamadas[0][2]
    assert "25 min" in nota and "equipe: Vou ver e te falo" in nota and "contato: e o valor?" in nota
    assert "responda o que o contato mandou por último" in nota and "retome de onde parou" in chamadas[1][2]
    assert db.get_conversa("a")["status"] == "cliente" and db.get_conversa("d")["status"] == "triagem"
    assert db.get_conversa("a")["pausado_ate"] == 0 and db.get_conversa("a")["followups"] == 0
    assert db.kv_get("dani_assumiu:a")
    for cid in "bc":
        assert db.get_conversa(cid)["status"] == "humano" and db.get_conversa(cid)["aguardando_desde"] == 0
    assert db.get_conversa("e")["aguardando_desde"] > 0  # continua contando
    # a Dani transferiu de novo e ninguém apareceu: sem o contato escrever, ela não insiste no mesmo dia
    db.salvar_conversa("d", status="humano", aguardando_desde=agora - 30 * 60)
    assert asyncio.run(main._rodar_assumir()) == 0 and len(chamadas) == 2
    _fim()


def test_depois_que_a_dani_assume_o_chamado_do_atendente_nao_cala_mais(tmp_path, monkeypatch):
    db, main = _setup(tmp_path, monkeypatch)
    from app import origem
    db.get_conversa("z"); db.salvar_conversa("z", status="triagem", fluxo="rcpcc")
    db.kv_set("dani_assumiu:z", "1")
    fila = []
    monkeypatch.setattr(main, "_processar_depois", lambda cid: asyncio.sleep(0))
    monkeypatch.setattr(origem, "detectar", lambda ev, m: ("rcpcc", "teste"))
    c = TestClient(main.app)
    c.post("/webhook/digisac?secret=x", json={"event": "message.created", "data": {
        "id": "z1", "contactId": "z", "isFromMe": False, "ticketUserId": "HUMANO", "type": "chat", "text": "e aí"}})
    assert [m["id"] for m in main._pendentes.get("z", [])] == ["z1"]  # foi para a Dani responder
    assert db.get_conversa("z")["aguardando_desde"] == 0
    main._pendentes.pop("z", None)
    _fim()
