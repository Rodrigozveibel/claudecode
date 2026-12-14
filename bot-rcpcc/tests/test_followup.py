from datetime import datetime
from zoneinfo import ZoneInfo

from app import followup

TZ = "America/Sao_Paulo"


def ts(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(TZ)).timestamp()


def fmt(t):
    return datetime.fromtimestamp(t, ZoneInfo(TZ)).strftime("%Y-%m-%d %H:%M")


def simular(silencio):
    """Envia cada follow-up exatamente na hora prevista e devolve o calendário."""
    datas, ult = [], 0
    for n in range(followup.TOTAL):
        q = followup.proximo_envio(n, silencio, ult, TZ)
        datas.append(fmt(q))
        ult = q
    assert followup.proximo_envio(followup.TOTAL, silencio, ult, TZ) is None
    return datas


def test_regua_padrao():
    # lead some numa terça às 14h
    assert simular(ts("2026-12-01 14:00")) == [
        "2026-12-01 16:00",  # 2h depois
        "2026-12-02 10:00",  # dia seguinte 10h
        "2026-12-02 16:00",  # mesmo dia 16h: despedida e chamado encerrado
    ]


def test_silencio_a_noite_vai_para_8h_e_nao_encavala_com_o_das_10h():
    assert simular(ts("2026-12-01 20:30"))[:3] == ["2026-12-02 08:00", "2026-12-03 10:00", "2026-12-03 16:00"]


def test_silencio_de_madrugada():
    assert simular(ts("2026-12-01 03:00"))[0] == "2026-12-01 08:00"


def test_segundo_atrasado_empurra_o_terceiro():
    # 2º saiu às 15h (servidor fora do ar): o 3º não sai 1h depois, vai para o dia seguinte às 16h
    q = followup.proximo_envio(2, ts("2026-12-01 14:00"), ts("2026-12-02 15:00"), TZ)
    assert fmt(q) == "2026-12-03 16:00"


def test_mensagens_com_e_sem_nome():
    t, _ = followup.mensagem("triagem", 0, "Fulana Teste")
    assert t.startswith("Oi, Fulana!")
    t, _ = followup.mensagem("oferta", 2, "")
    assert t.startswith("Oi!")
    for status, lista in followup.MENSAGENS.items():
        assert len(lista) == followup.TOTAL, status
        assert "encerrar" in lista[-1][0]


def test_loop_envia_so_o_que_venceu(tmp_path, monkeypatch):
    import asyncio, mimetypes, time
    monkeypatch.setenv("DB_PATH", str(tmp_path / "f.db"))
    monkeypatch.setenv("FOLLOWUP_FORA_JANELA_24H", "true")
    from app import config, db, digisac, main
    config.settings.cache_clear(); db._conn = None
    enviados = []

    async def fake_texto(cid, texto, sid=None):
        enviados.append((cid, texto))
        return {}
    monkeypatch.setattr(digisac, "enviar_texto", fake_texto)
    monkeypatch.setattr(main, "datetime", type("D", (), {"now": staticmethod(
        lambda tz=None: datetime(2026, 12, 1, 15, 0, tzinfo=ZoneInfo(TZ)))}))
    agora = datetime(2026, 12, 1, 15, 0, tzinfo=ZoneInfo(TZ)).timestamp()  # relógio fixo: teste não depende da hora
    monkeypatch.setattr(main, "time", type("T", (), {"time": staticmethod(lambda: agora)}))
    db.get_conversa("a"); db.salvar_conversa("a", fluxo="rcpcc", status="triagem", ultimo_contato=agora - 3 * 3600)
    db.get_conversa("b"); db.salvar_conversa("b", fluxo="rcpcc", status="triagem", ultimo_contato=agora - 600)
    db.get_conversa("c"); db.salvar_conversa("c", fluxo="geral", status="triagem", ultimo_contato=agora - 3 * 3600)
    db.get_conversa("d"); db.salvar_conversa("d", fluxo="rcpcc", status="agendar_manual",
                                             ultimo_contato=agora - 3 * 3600)
    n = asyncio.run(main._rodar_followups(tmp_path, mimetypes))
    assert n == 1 and enviados[0][0] == "a"
    assert db.get_conversa("a")["followups"] == 1
    assert asyncio.run(main._rodar_followups(tmp_path, mimetypes)) == 0  # o 2º só no dia seguinte
    config.settings.cache_clear(); db._conn = None


def test_despedida_encerra_o_chamado_e_limpeza_da_fila(tmp_path, monkeypatch):
    import asyncio, mimetypes, time
    from fastapi.testclient import TestClient
    monkeypatch.setenv("DB_PATH", str(tmp_path / "e.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    monkeypatch.setenv("ADVOGADO_WHATSAPP", "5512900000000")
    from app import config, db, digisac, main
    config.settings.cache_clear(); db._conn = None
    enviados, fechados, avisos = [], [], []
    donos = {"a": {"userId": None}, "b": {"userId": "DANI"}, "h": {"userId": "HUMANO"}, "s": None, "cd": {}}

    async def texto(cid, t, sid=None): enviados.append(cid); return {}
    async def ticket(cid): return donos[cid]
    async def fechar(cid): fechados.append(cid)
    async def aviso(n, t): avisos.append(t); return {}
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "ticket_atual", ticket)
    monkeypatch.setattr(digisac, "encerrar_ticket", fechar)
    monkeypatch.setattr(digisac, "enviar_texto_numero", aviso)
    monkeypatch.setattr(main, "datetime", type("D", (), {"now": staticmethod(
        lambda tz=None: datetime(2026, 12, 2, 17, 0, tzinfo=ZoneInfo(TZ)))}))
    agora = datetime(2026, 12, 2, 17, 0, tzinfo=ZoneInfo(TZ)).timestamp()
    monkeypatch.setattr(main, "time", type("T", (), {"time": staticmethod(lambda: agora)}))
    db.kv_set("dani_user_id", "DANI")
    # 2 lembretes já enviados; o 3º (despedida) venceu
    for cid, st in (("a", "oferta"), ("cd", "coleta_dados")):
        db.get_conversa(cid)
        db.salvar_conversa(cid, fluxo="rcpcc", status=st, ultimo_contato=agora - 30 * 3600, followups=2,
                           followup_em=agora - 8 * 3600)
    assert asyncio.run(main._rodar_followups(tmp_path, mimetypes)) == 2
    assert db.get_conversa("a")["status"] == "encerrado" and "a" in fechados
    assert db.get_conversa("cd")["status"] == "coleta_dados" and "cd" in fechados
    assert "não mandou os dados" in avisos[0]
    # limpeza da fila: conta sem mexer; executando, não toca chamado de atendente
    for cid, st in (("b", "triagem"), ("h", "triagem"), ("s", "reuniao")):
        db.get_conversa(cid)
        db.salvar_conversa(cid, fluxo="rcpcc", status=st, ultimo_contato=agora - 5 * 86400)
    c = TestClient(main.app)
    r = c.get("/limpar-fila?secret=x&dias=2").json()
    assert r["total"] == 3 and r["executado"] is False and db.get_conversa("b")["status"] == "triagem"
    r = c.get("/limpar-fila?secret=x&dias=2&executar=true").json()
    assert r["resultado"] == {"encerrado": 1, "com_atendente": 1, "sem_chamado": 1}
    assert db.get_conversa("b")["status"] == "encerrado" and db.get_conversa("h")["status"] == "triagem"
    assert c.get("/limpar-fila?secret=errado").status_code == 403
    config.settings.cache_clear(); db._conn = None
