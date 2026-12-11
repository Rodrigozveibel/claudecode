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
        "2026-12-02 16:00",  # mesmo dia 16h
        "2026-12-04 16:00",  # 2 dias depois, 16h
        "2026-12-09 16:00",  # 5 dias depois, 16h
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
    t, _ = followup.mensagem("oferta", 4, "")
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
