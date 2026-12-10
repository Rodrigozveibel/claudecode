import asyncio
import json
import time

from app import config, db


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "m.db"))
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    config.settings.cache_clear(); db._conn = None


def _tool(agent, ctx, nome, args):
    return json.loads(asyncio.run(agent.executar_tool(ctx, nome, args)))


def test_abaixo_de_20_mil_nao_avanca_por_nenhum_caminho(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent, digisac
    chamadas = []

    async def espiao(*a, **k):
        chamadas.append(a)
    monkeypatch.setattr(digisac, "transferir_ticket", espiao)
    monkeypatch.setattr(digisac, "enviar_texto_numero", espiao)
    db.salvar_lead("p1", {"valor_divida_atual": 15_000, "_classificacao": "quente"}, 60, "quente")
    ctx = agent.Contexto(contact_id="p1")
    assert _tool(agent, ctx, "calcular_honorarios", {"valor_divida": 15_000})["abaixo_do_minimo"]
    assert _tool(agent, ctx, "agendar_reuniao", {"inicio_iso": None, "preferencia": "amanhã",
                                                 "resumo_caso": "x", "email": None})["abaixo_do_minimo"]
    for cat in ("comercial", "urgente"):
        r = _tool(agent, ctx, "transferir_humano", {"categoria": cat, "motivo": "superendividamento",
                                                    "urgente": False, "resumo_caso": "x"})
        assert r["abaixo_do_minimo"]
    assert chamadas == [] and ctx.status_novo is None
    # pedido explícito de humano continua passando
    r = _tool(agent, ctx, "transferir_humano", {"categoria": "pedido_do_lead", "motivo": "quer falar com alguém",
                                                "urgente": False, "resumo_caso": "x"})
    assert r["ok"] and ctx.status_novo == "humano"


def test_valor_desconhecido_obriga_perguntar(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent
    r = _tool(agent, agent.Contexto(contact_id="p2"), "transferir_humano",
              {"categoria": "comercial", "motivo": "proposta", "urgente": False, "resumo_caso": "x"})
    assert r["ok"] is False and "desconhecido" in r["erro"]


def test_score_desqualifica_abaixo_do_minimo():
    from app.score import pontuar
    assert pontuar({"valor_divida_atual": 12_000, "potencial_juros": "forte"})[1] == "desqualificado"
    assert pontuar({"valor_divida_atual": 25_000, "potencial_juros": "forte"})[1] != "desqualificado"


def test_lead_que_entra_no_funil_bancario_recebe_followup(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent, followup, main
    db.get_conversa("g1"); db.salvar_conversa("g1", fluxo="geral")
    _tool(agent, agent.Contexto(contact_id="g1"), "registrar_lead", {k: None for k in agent.LEAD_FIELDS})
    assert db.get_conversa("g1")["fluxo"] == "rcpcc"


def test_regua_passa_de_24h_e_erro_nao_trava_a_fila(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import followup, main
    agora = time.time()
    # g1: silêncio há 30h (passos 2 a 5 caem depois de 24h) -> antes era sempre pulado
    # erro_recente: Digisac falha, silêncio recente -> tenta de novo depois, sem travar os outros
    # erro_24h: Digisac recusa e já passou de 24h (API oficial) -> régua encerrada
    for cid, horas in (("erro_recente", 3), ("g1", 30), ("erro_24h", 30)):
        db.get_conversa(cid)
        db.salvar_conversa(cid, fluxo="rcpcc", status="triagem", ultimo_contato=agora - horas * 3600)
    enviados = []

    async def envio(cid, texto, sid=None):
        if cid.startswith("erro"):
            raise RuntimeError("Digisac recusou")
        enviados.append(cid)
    monkeypatch.setattr(main.digisac, "enviar_texto", envio)
    monkeypatch.setattr(followup, "proximo_envio", lambda *a: 0)  # todos vencidos

    class Hora:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 12, 10, 14, 0, tzinfo=tz)
    monkeypatch.setattr(main, "datetime", Hora)
    import mimetypes
    from pathlib import Path
    asyncio.run(main._rodar_followups(Path("/nao-existe"), mimetypes))
    assert enviados == ["g1"] and db.get_conversa("g1")["followups"] == 1
    assert db.get_conversa("erro_recente")["followups"] == 0
    assert db.get_conversa("erro_24h")["followups"] == followup.TOTAL
