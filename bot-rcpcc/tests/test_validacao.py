"""Honorários validados pelo advogado para dívida acima do limite (Digisac simulado)."""
import asyncio
import json

from fastapi.testclient import TestClient

from app import config, db, digisac, documentos, honorarios, validacao

FORM = {"content-type": "application/x-www-form-urlencoded"}


def _cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "v.db"))
    for k, v in {"ADVOGADO_WHATSAPP": "5512900000000", "URL_PUBLICA": "https://robo.exemplo",
                 "WEBHOOK_SECRET": "x"}.items():
        monkeypatch.setenv(k, v)
    config.settings.cache_clear(); db._conn = None


def _mocks(monkeypatch):
    log = {"cliente": [], "arquivos": [], "advogado": []}

    async def texto(cid, t, sid=None): log["cliente"].append(t); return {}
    async def arquivo(cid, dados, mime, nome, sid=None, legenda=""): log["arquivos"].append((nome, dados[:4])); return {}
    async def numero(n, t): log["advogado"].append(t); return {}
    async def nada(*a, **k): return {}
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "enviar_arquivo", arquivo)
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    monkeypatch.setattr(digisac, "transferir_ticket", nada)
    return log


def _lead_grande(cid="g1"):
    db.salvar_lead(cid, {"nome": "Carlos Teste", "banco": "Banco Fictício S.A.", "modalidade": "credito_pessoal",
                         "valor_divida_atual": 80_000, "em_dia": False}, 70, "quente")
    db.get_conversa(cid)


def test_calcular_com_valores_validados_ignora_o_limite(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    assert honorarios.calcular(80_000)["transferir_para_advogado"] is True
    r = honorarios.calcular(80_000, {"fixo": 6000, "entrada_pct": 30, "parcelas": 5, "exito_pct": 15})
    assert r["validado_pelo_advogado"] and r["inicial"]["valor_fmt"] == "R$ 6.000,00"
    assert r["inicial"]["texto"] == "R$ 6.000,00 à vista ou 30% de entrada (R$ 1.800,00) + 5x de R$ 840,00"
    assert r["exito"]["pct_sobre_economia"] == 15
    # êxito zero validado é respeitado (não volta ao padrão); validação antiga sem entrada: parcelas iguais
    p = honorarios.plano(80_000, {"fixo": 5000, "parcelas_max": 5, "exito_pct": 0})
    assert p == {"fixo": 5000, "entrada_pct": 0, "parcelas": 5, "exito_pct": 0}
    assert honorarios.texto_inicial(p) == "R$ 5.000,00 à vista ou em até 5x de R$ 1.000,00"


def test_transferencia_acima_do_limite_manda_link_de_validacao(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import agent
    _lead_grande()
    ctx = agent.Contexto(contact_id="g1")
    asyncio.run(agent.executar_tool(ctx, "transferir_humano", {
        "categoria": "comercial", "motivo": "dívida acima de R$ 30.000", "urgente": False,
        "resumo_caso": "Banco Fictício, crédito pessoal, 80 mil, atrasado"}))
    assert ctx.status_novo == "humano"
    aviso = log["advogado"][0]
    assert "Validar honorários" in aviso and "https://robo.exemplo/validar/" in aviso
    # abaixo do limite não manda link
    db.salvar_lead("p1", {"nome": "Ana", "valor_divida_atual": 25_000}, 50, "morno")
    asyncio.run(agent.executar_tool(agent.Contexto(contact_id="p1"), "transferir_humano", {
        "categoria": "comercial", "motivo": "quer falar com advogado", "urgente": False, "resumo_caso": "-"}))
    assert "Validar honorários" not in log["advogado"][1]


def test_validar_envia_proposta_e_devolve_conversa_a_dani(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import main
    _lead_grande()
    db.salvar_conversa("g1", status="humano", pausado_ate=9e12)
    token = validacao.criar("g1", "resumo do caso")
    c = TestClient(main.app)
    r = c.get(f"/validar/{token}")
    assert r.status_code == 200 and "Carlos Teste" in r.text and "R$ 80.000,00" in r.text
    assert log["cliente"] == [] and log["arquivos"] == []  # abrir não envia nada
    r = c.post(f"/validar/{token}", content=b"fixo=abc&entrada_pct=30&parcelas=5&exito_pct=20&tipo_servico=revisional",
               headers=FORM)
    assert "Honorário inicial" in r.text and log["cliente"] == []  # erro de valor, nada enviado
    r = c.post(f"/validar/{token}", content=b"fixo=6.000,00&entrada_pct=30&parcelas=5&exito_pct=15&tipo_servico=revisional",
               headers=FORM)
    assert "Proposta enviada" in r.text
    assert log["arquivos"] == [("proposta-carlos.pdf", b"%PDF")]
    assert "30% de entrada (R$ 1.800,00) + 5x de R$ 840,00" in log["cliente"][0]
    assert "15% só sobre a economia" in log["cliente"][0] and "Vamos começar?" in log["cliente"][0]
    conv, lead = db.get_conversa("g1"), db.get_lead("g1")
    assert conv["status"] == "oferta" and conv["pausado_ate"] == 0
    assert lead["honorarios"]["fixo"] == 6000 and lead["proposta"]["inicial"]["valor"] == 6000
    # segundo clique não manda de novo
    r = c.post(f"/validar/{token}", content=b"fixo=6.000,00&entrada_pct=30&parcelas=5&exito_pct=15&tipo_servico=revisional",
               headers=FORM)
    assert "já foi enviada" in r.text and len(log["arquivos"]) == 1
    # a Dani é avisada uma vez só
    nota = validacao.nota_para_dani(lead)
    assert "VALIDOU" in nota and "R$ 6.000,00" in nota and "15%" in nota


def test_nao_mandar_nao_envia_nada(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import main
    _lead_grande()
    token = validacao.criar("g1")
    r = TestClient(main.app).post(f"/validar/{token}/nao")
    assert "Você vai cuidar" in r.text and log["cliente"] == [] and log["arquivos"] == []
    assert "honorarios" not in db.get_lead("g1")


def test_link_novo_substitui_o_anterior(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    _lead_grande()
    t1 = validacao.criar("g1")
    validacao.criar("g1")
    assert "substituído" in validacao.pagina(t1)


def test_documentos_e_fechamento_usam_valores_validados(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    _mocks(monkeypatch)
    from app import agent
    hon = {"fixo": 6000, "entrada_pct": 30, "parcelas": 5, "exito_pct": 15}
    c = {"nome_completo": "Carlos Teste", "cpf": "529.982.247-25", "forma_pagamento": "parcelado", "parcelas": 5}
    txt = " ".join(b.texto + " " + json.dumps(b.linhas or [], ensure_ascii=False)
                   for b in documentos.contrato(c, "Banco X", 80_000, hon=hon))
    assert "R$ 6.000,00" in txt and "R$ 1.800,00" in txt and "R$ 840,00" in txt and "êxito de 15%** (quinze por cento)" in txt
    prop = " ".join(json.dumps(b.linhas or [], ensure_ascii=False)
                    for b in documentos.proposta({"honorarios": hon}, 80_000))
    assert "30% de entrada (R$ 1.800,00) + 5x de R$ 840,00" in prop and "15% sobre a economia" in prop
    # com honorários validados, a Dani pode apresentar e fechar acima do limite
    _lead_grande()
    lead = db.get_lead("g1"); lead["honorarios"] = hon
    db.salvar_lead("g1", lead, 70, "quente")
    ctx = agent.Contexto(contact_id="g1")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "calcular_honorarios", {"valor_divida": 80_000})))
    assert r["inicial"]["valor"] == 6000 and "VALIDADOS" in r["instrucao"]
    base = {"nome_completo": "Carlos Teste", "cpf": "52998224725", "profissao": None, "estado_civil": None,
            "rg": None, "endereco_com_cep": None, "email": None, "telefone": None, "valor_divida": 80_000,
            "forma_pagamento": "parcelado", "parcelas": 5, "documentos_recebidos": False,
            "tipo_servico": "revisional"}
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", base)))
    assert r["ok"] and ctx.status_novo == "fechado"
