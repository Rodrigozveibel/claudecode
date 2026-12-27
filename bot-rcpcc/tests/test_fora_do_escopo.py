"""Lead fora do escopo (dívida abaixo do mínimo): a conversa acaba e não volta a pedir o valor da dívida."""
import asyncio
import mimetypes
import time
from pathlib import Path

import pytest

FORA = ("Entendi. Infelizmente o seu caso está fora do nosso escopo de trabalho atual. Se quiser, posso te "
        "cadastrar para receber nossos conteúdos por e-mail.")


@pytest.fixture
def amb(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "fe.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    from app import config, db, digisac, agent, main
    config.settings.cache_clear(); db._conn = None
    r = {"chamadas": [], "enviados": [], "fechados": [], "resposta": FORA}

    async def get_contato(cid):
        return {"name": "Lead Teste", "data": {"number": "5511900000001"}}

    async def enviar_texto(cid, texto, service_id=None):
        r["enviados"].append((cid, texto))

    async def responder(ctx, historico, conteudo):
        r["chamadas"].append(conteudo)
        texto = r["resposta"]
        return texto, historico + [{"role": "user", "content": conteudo},
                                   {"role": "assistant", "content": [{"type": "text", "text": texto}]}]

    async def montar(msgs):
        return [{"type": "text", "text": "[recebido]"}] + [{"type": "text", "text": m["text"]} for m in msgs], False

    async def ticket_atual(cid):
        return {"id": "t1", "userId": None}

    async def encerrar_ticket(cid):
        r["fechados"].append(cid)
    monkeypatch.setattr(digisac, "get_contato", get_contato)
    monkeypatch.setattr(digisac, "enviar_texto", enviar_texto)
    monkeypatch.setattr(digisac, "ticket_atual", ticket_atual)
    monkeypatch.setattr(digisac, "encerrar_ticket", encerrar_ticket)
    monkeypatch.setattr(agent, "responder", responder)
    monkeypatch.setattr(main, "_montar_conteudo", montar)
    dormir = asyncio.sleep
    monkeypatch.setattr(main.asyncio, "sleep", lambda *_: dormir(0))
    yield db, main, agent, r
    config.settings.cache_clear(); db._conn = None


def _txt(conteudo):
    return " ".join(b.get("text") or "" for b in conteudo)


def _novo_lead(db, cid, divida=7_000, **extra):
    db.get_conversa(cid); db.salvar_conversa(cid, fluxo="rcpcc", origem="anuncio")
    db.salvar_lead(cid, {"valor_divida_atual": divida, **extra}, 10, "desqualificado")


def test_dani_diz_fora_do_escopo_e_a_conversa_fecha_mesmo_sem_encerrar(amb):
    db, main, agent, r = amb
    from app import followup
    _novo_lead(db, "e1")
    asyncio.run(main._atender("e1", [{"text": "uns 7.000"}]))
    conv = db.get_conversa("e1")
    assert conv["status"] == "encerrado" and conv["followups"] == followup.TOTAL
    assert r["fechados"] == ["e1"]
    assert db.get_lead("e1")["_fora_do_escopo"]["avisado"] is True


def test_lead_descartado_volta_e_dani_nao_pergunta_a_divida_de_novo(amb):
    db, main, agent, r = amb
    _novo_lead(db, "e2")
    asyncio.run(main._atender("e2", [{"text": "uns 7.000"}]))
    r["resposta"] = "Trabalhamos com revisão de contratos bancários. Obrigada pelo contato!"
    asyncio.run(main._atender("e2", [{"text": "Qual é o escopo de vcs?"}]))
    nota = _txt(r["chamadas"][-1])
    assert "LEAD DESCARTADO" in nota and "JÁ RECEBEU" in nota and "NÃO pergunte de novo o valor" in nota
    assert "20.000" not in nota  # nunca cita o valor mínimo
    assert db.get_conversa("e2")["status"] == "encerrado"
    assert r["fechados"] == ["e2", "e2"]


def test_followup_nao_vai_para_lead_fora_do_escopo(amb, monkeypatch):
    db, main, agent, r = amb
    from app import followup
    agora = time.time()
    # estado antigo (antes da correção): fora do escopo, mas a conversa ficou em triagem com lembretes pendentes
    _novo_lead(db, "e3")
    db.salvar_conversa("e3", status="triagem", ultimo_contato=agora - 30 * 3600, followups=2,
                       mensagens=[{"role": "assistant", "content": [{"type": "text", "text": FORA}]}])
    db.get_conversa("ok1"); db.salvar_conversa("ok1", fluxo="rcpcc", status="triagem",
                                               ultimo_contato=agora - 30 * 3600)
    db.salvar_lead("ok1", {"valor_divida_atual": 60_000}, 60, "quente")
    monkeypatch.setattr(followup, "proximo_envio", lambda *a: 0)

    class Hora:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 10, 14, 0, tzinfo=tz)
    monkeypatch.setattr(main, "datetime", Hora)
    asyncio.run(main._rodar_followups(Path("/nao-existe"), mimetypes))
    assert [c for c, _ in r["enviados"]] == ["ok1"]
    conv = db.get_conversa("e3")
    assert conv["status"] == "encerrado" and conv["followups"] == followup.TOTAL
    assert db.get_lead("e3")["_fora_do_escopo"]["avisado"] is True  # achou a mensagem no histórico
    assert r["fechados"] == ["e3"]


def test_repescagem_ignora_lead_fora_do_escopo(amb):
    db, main, agent, r = amb
    antigo = time.time() - 10 * 86400
    for cid, divida in (("e4", 7_000), ("ok2", 60_000)):
        _novo_lead(db, cid, divida)
        db.salvar_conversa(cid, status="triagem", ultimo_contato=antigo)
    assert [c["contact_id"] for c in main._candidatos_repescagem(3)] == ["ok2"]


def test_lead_que_informa_total_maior_volta_ao_funil(amb):
    db, main, agent, r = amb
    _novo_lead(db, "e5")
    asyncio.run(main._atender("e5", [{"text": "uns 7.000"}]))

    async def responder(ctx, historico, conteudo):
        lead = db.get_lead("e5"); lead["valor_divida_atual"] = 45_000
        db.salvar_lead("e5", lead, 60, "quente")
        return "Entendi, com o consignado o total muda. Qual o banco?", historico
    main.agent.responder = responder
    asyncio.run(main._atender("e5", [{"text": "esqueci, tenho mais 38 mil de consignado"}]))
    assert db.get_conversa("e5")["status"] == "triagem"
    assert "_fora_do_escopo" not in db.get_lead("e5")


def test_caso_pequeno_que_o_advogado_fechou_nao_e_descartado(amb):
    db, main, agent, r = amb
    assert agent.fora_do_escopo({"valor_divida_atual": 7_000}) == 7_000
    assert not agent.fora_do_escopo({"valor_divida_atual": 7_000, "fechado_pelo_advogado": True})
    assert not agent.fora_do_escopo({"valor_divida_atual": 7_000, "_perfil": "cliente"})
    assert not agent.fora_do_escopo({"valor_divida_atual": 7_000, "area": "imobiliario"})
    assert not agent.fora_do_escopo({"valor_divida_atual": 25_000})
    assert not agent.fora_do_escopo({})


def test_lead_encerrado_que_volta_fica_em_triagem(amb):
    """Quem responde à repescagem (ou volta depois da despedida) não pode continuar marcado como encerrado."""
    db, main, agent, r = amb
    from app import followup
    _novo_lead(db, "v1", 60_000)
    db.salvar_conversa("v1", status="encerrado", followups=followup.TOTAL)
    r["resposta"] = "Que bom que voltou! Qual o banco do contrato?"
    asyncio.run(main._atender("v1", [{"text": "oi, ainda tenho interesse"}]))
    conv = db.get_conversa("v1")
    assert conv["status"] == "triagem" and conv["followups"] == 0
    assert r["fechados"] == []


def test_followup_nao_pergunta_a_divida_quando_ela_ja_e_conhecida():
    from app import followup
    com = followup.mensagem("triagem", 1, "Ana", {"valor_divida_atual": 30_000})[0]
    sem = followup.mensagem("triagem", 1, "Ana", {})[0]
    assert "quanto está" not in com and "quanto está" in sem


def test_dani_diz_que_passou_sem_transferir_e_corrigida(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "g.db"))
    from app import agent, config, db
    config.settings.cache_clear(); db._conn = None
    from types import SimpleNamespace as N
    respostas = ["Já passei o seu caso para a equipe.", "Esse tipo de caso não faz parte do nosso escopo."]
    vistos = []

    class Msgs:
        async def create(self, **kw):
            vistos.append(kw["messages"][-1])
            return N(stop_reason="end_turn", content=[N(type="text", text=respostas.pop(0),
                                                       model_dump=lambda **k: {"type": "text", "text": "x"})])
    monkeypatch.setattr(agent, "client", lambda: N(beta=N(messages=Msgs())))
    texto, _ = asyncio.run(agent.responder(agent.Contexto(contact_id="h1"), [], [{"type": "text", "text": "oi"}]))
    assert "escopo" in texto and "passei" not in texto and len(vistos) == 2


def test_dispensa_sem_valor_tambem_descarta_e_fecha(amb):
    """Dani diz "caso fora do escopo" (ex.: desconto pequeno, consignado) sem dívida registrada: encerra e não volta."""
    db, main, agent, r = amb
    from app import followup
    db.get_conversa("d1"); db.salvar_conversa("d1", fluxo="rcpcc", origem="anuncio")
    asyncio.run(main._atender("d1", [{"text": "o picpay desconta 18 reais"}]))
    assert db.get_lead("d1").get("_descartado") and db.get_conversa("d1")["status"] == "encerrado"
    assert r["fechados"] == ["d1"]
    assert agent.descartado(db.get_lead("d1"))
    db.salvar_conversa("d1", status="triagem", ultimo_contato=time.time() - 30 * 3600, followups=0)
    assert [c["contact_id"] for c in db.conversas_em_silencio(followup.STATUS_COM_FOLLOWUP, 3)] == ["d1"]
    asyncio.run(main._rodar_followups(Path("/x"), mimetypes))
    assert r["enviados"] == [("d1", FORA)] or all(c != "d1" for c, _ in r["enviados"][1:])


def test_followup_nao_vai_depois_de_cordialidade(amb, monkeypatch):
    db, main, agent, r = amb
    from app import followup
    _novo = lambda cid: (db.get_conversa(cid), db.salvar_conversa(cid, fluxo="rcpcc", status="triagem",
                         ultimo_contato=time.time() - 30 * 3600, mensagens=[{"role": "assistant", "content": [
                             {"type": "text", "text": "Amém! 🙏" if cid == "k1" else "Qual o valor da dívida?"}]}]))
    _novo("k1"); _novo("k2")
    monkeypatch.setattr(followup, "proximo_envio", lambda *a: 0)

    class Hora:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 10, 14, 0, tzinfo=tz)
    monkeypatch.setattr(main, "datetime", Hora)
    asyncio.run(main._rodar_followups(Path("/x"), mimetypes))
    assert [c for c, _ in r["enviados"]] == ["k2"]


def test_regua_acabada_sem_fechar_chamado_fecha_depois(amb, monkeypatch):
    db, main, agent, r = amb
    from app import followup
    agora = time.time()
    # cordialidade: sem lembrete, mas o chamado fecha
    db.get_conversa("z1"); db.salvar_conversa("z1", fluxo="rcpcc", status="triagem", ultimo_contato=agora - 30 * 3600,
                                              mensagens=[{"role": "assistant", "content": "Amém! 🙏"}])
    # régua marcada como acabada (ex.: Digisac recusou o 3º) mas o chamado ficou aberto
    db.get_conversa("z2"); db.salvar_conversa("z2", fluxo="rcpcc", status="triagem", ultimo_contato=agora - 30 * 3600,
                                              followups=followup.TOTAL, followup_em=agora - 5 * 3600)
    monkeypatch.setattr(followup, "proximo_envio", lambda *a: 0)

    class Hora:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 10, 14, 0, tzinfo=tz)
    monkeypatch.setattr(main, "datetime", Hora)
    asyncio.run(main._rodar_followups(Path("/x"), mimetypes))
    assert sorted(r["fechados"]) == ["z1", "z2"] and r["enviados"] == []
    assert db.get_conversa("z1")["status"] == db.get_conversa("z2")["status"] == "encerrado"


def test_followup_outras_areas_e_sumido_ha_dias_vai_direto_a_despedida(amb, monkeypatch):
    db, main, agent, r = amb
    from app import followup
    agora = time.time()
    for cid, horas in (("g1", 30), ("g2", 24 * 12)):   # g2 sumiu há 12 dias: não recebe
        db.get_conversa(cid); db.salvar_conversa(cid, fluxo="geral", status="triagem",
                                                 ultimo_contato=agora - horas * 3600)
    monkeypatch.setattr(followup, "proximo_envio", lambda *a: 0)

    class Hora:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 10, 14, 0, tzinfo=tz)
    monkeypatch.setattr(main, "datetime", Hora)
    asyncio.run(main._rodar_followups(Path("/x"), mimetypes))
    assert [c for c, _ in r["enviados"]] == ["g1", "g2"]
    assert "banco" not in r["enviados"][0][1].lower()
    assert "protocolo de atendimento" in r["enviados"][1][1] or "encerrar" in r["enviados"][1][1]  # g2: despedida
    assert r["fechados"] == ["g2"] and db.get_conversa("g2")["status"] == "encerrado"


def test_segunda_mensagem_nao_cancela_a_resposta_em_andamento(amb, monkeypatch):
    """Duas mensagens seguidas: a 1ª não pode se perder quando a 2ª chega enquanto a Dani já está respondendo."""
    db, main, agent, r = amb
    monkeypatch.setenv("DEBOUNCE_SEGUNDOS", "0")
    from app import config
    config.settings.cache_clear()
    vistas, terminadas = [], []

    async def cenario():
        comecou, liberar = asyncio.Event(), asyncio.Event()

        async def responder(ctx, historico, conteudo):
            vistas.append(" ".join(b.get("text") or "" for b in conteudo))
            comecou.set()
            await liberar.wait()      # a resposta fica "em andamento" até a 2ª mensagem chegar
            terminadas.append(1)
            return "ok", historico
        monkeypatch.setattr(agent, "responder", responder)
        db.get_conversa("m1"); db.salvar_conversa("m1", fluxo="rcpcc")
        main._timers.clear(); main._atendendo.clear(); main._locks.pop("m1", None)
        main._pendentes["m1"] = [{"id": "1", "type": "chat", "text": "Santander nubank e inter"}]
        main._reagendar("m1")
        primeiro = main._timers["m1"]
        await comecou.wait()
        main._pendentes.setdefault("m1", []).append({"id": "2", "type": "chat", "text": "Parcelei mas nao consegui"})
        main._reagendar("m1")
        segundo = main._timers["m1"]
        liberar.set()
        await asyncio.gather(primeiro, segundo, return_exceptions=True)
    asyncio.run(cenario())
    todo = " ".join(vistas)
    assert "Santander nubank e inter" in todo and "Parcelei" in todo
    assert len(terminadas) == 2   # a 1ª resposta não foi cancelada no meio
