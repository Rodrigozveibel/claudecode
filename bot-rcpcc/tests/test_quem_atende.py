"""Dani não cita nome de advogado; acima do limite transfere para a equipe da área; cobrança é com a responsável."""
import asyncio
import json

from app import config, db, followup, prompts


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "q.db"))
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    config.settings.cache_clear(); db._conn = None


def _sem_nome(texto: str) -> bool:
    t = texto.replace("instagram.com/rodrigozveibel", "")
    return "Rodrigo" not in t and "347.600" not in t


def test_prompt_nao_cita_nome_de_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    for audio in (True, False):
        for agenda in (True, False):
            p = prompts.system_prompt(audio, agenda)
            assert _sem_nome(p)
            assert "a Regiane, responsável pela nossa área de cobrança" in p
            assert "área bancária" in p and "área imobiliária" in p


def test_followups_nao_citam_nome():
    for msgs in followup.MENSAGENS.values():
        for texto, _ in msgs:
            assert _sem_nome(texto)
    for lead in ({}, {"em_dia": False}, {"proposta": {"x": 1}}):
        assert _sem_nome(followup.despedida(lead, "triagem", "")[0])


def test_quem_continua_por_area(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, RESPONSAVEL_COBRANCA="Regiane")
    from app.agent import _quem_continua
    assert "Regiane" in _quem_continua({"area": "cobranca"})
    assert "área imobiliária" in _quem_continua({"area": "imobiliario"})
    assert "área bancária" in _quem_continua({"banco": "Itaú", "valor_divida_atual": 50_000})
    assert "área bancária" in _quem_continua({}, "bancario")
    assert _quem_continua({"_perfil": "cliente", "banco": "Itaú"}) == "a nossa equipe"
    assert _quem_continua({}) == "a nossa equipe"
    assert _quem_continua({"area": "atendimento"}) == "a nossa equipe"


def _mock_digisac(monkeypatch):
    from app import digisac
    chamadas = []
    async def transferir(cid, comentario, depto=None): chamadas.append((cid, comentario, depto))
    async def nada(*a, **k): return {}
    monkeypatch.setattr(digisac, "transferir_ticket", transferir)
    monkeypatch.setattr(digisac, "enviar_texto_numero", nada)
    monkeypatch.setattr(digisac, "enviar_texto", nada, raising=False)
    return chamadas


def test_divida_grande_transfere_para_advogado_bancario(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent
    chamadas = _mock_digisac(monkeypatch)
    db.salvar_lead("g1", {"valor_divida_atual": 80_000, "banco": "Bradesco"}, None, None)
    ctx = agent.Contexto(contact_id="g1")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "calcular_honorarios", {"valor_divida": 80_000})))
    assert r["transferir_para_advogado"] is True and "inicial" not in r and ctx.status_novo is None
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "transferir_humano", {
        "categoria": "comercial", "motivo": "dívida acima de R$ 30.000", "urgente": False,
        "resumo_caso": "Bradesco, cheque especial, R$ 80 mil"})))
    assert ctx.status_novo == "humano" and chamadas
    assert "um advogado da nossa área bancária" in r["instrucao"] and _sem_nome(r["instrucao"])


def test_fechamento_acima_do_limite_manda_transferir(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent
    _mock_digisac(monkeypatch)
    db.salvar_lead("g2", {"valor_divida_atual": 45_000}, None, None)
    ctx = agent.Contexto(contact_id="g2")
    base = {"nome_completo": "Maria Silva", "profissao": None, "estado_civil": None, "rg": None,
            "endereco_com_cep": None, "email": None, "telefone": None, "valor_divida": 45_000,
            "forma_pagamento": "avista", "parcelas": None, "documentos_recebidos": False,
            "cpf": "529.982.247-25"}
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", base)))
    assert r["ok"] is False and "transferir_humano" in r["erro"] and ctx.status_novo is None


def test_cobranca_transfere_citando_a_responsavel(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent
    chamadas = _mock_digisac(monkeypatch)
    ctx = agent.Contexto(contact_id="c1")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "transferir_atendimento", {
        "area": "cobranca", "resumo": "João, credor de R$ 15 mil com cheque"})))
    assert "a Regiane, responsável pela nossa área de cobrança" in r["instrucao"]
    assert ctx.status_novo == "humano" and chamadas[0][1].startswith("Cobrança")


def test_imobiliario_transfere_citando_area(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import agent
    _mock_digisac(monkeypatch)
    ctx = agent.Contexto(contact_id="i1")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "transferir_atendimento", {
        "area": "imobiliario", "resumo": "Ana, atraso na obra"})))
    assert "um advogado da nossa área imobiliária" in r["instrucao"]
