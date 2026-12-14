"""Ordens do advogado à Dani ("Dani, manda o contrato...") com Claude e Digisac simulados."""
import asyncio
import json

import anthropic
import httpx2

from app import agent, comandos, config, db, digisac, zapsign

ARGS = {"telefone": "(12) 98888-7777", "nome": "João Teste da Silva", "tipo_servico": None, "banco": "Banco Pan S.A.",
        "valor_divida": 15000, "numero_processo": None, "honorario_inicial": None, "parcelas_max": None,
        "exito_pct": None, "forma_pagamento": None, "parcelas": None, "cpf": None, "rg": None, "estado_civil": None,
        "profissao": None, "endereco_com_cep": None, "email": None, "nacionalidade": None, "eu_preencho": False}
COMPLETO = {"cpf": "529.982.247-25", "rg": "12.345.678-9", "estado_civil": "casado", "profissao": "motorista",
            "endereco_com_cep": "Rua Fictícia, 1, Taubaté/SP, CEP 12000-000", "email": "joao@exemplo.com"}


def _cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "c.db"))
    for k, v in {"ADVOGADO_WHATSAPP": "5512900000000", "URL_PUBLICA": "https://robo.exemplo", "WEBHOOK_SECRET": "x",
                 "ZAPSIGN_API_TOKEN": "tk"}.items():
        monkeypatch.setenv(k, v)
    config.settings.cache_clear(); db._conn = None


def _mocks(monkeypatch):
    log = {"numero": [], "contato": []}

    async def numero(n, t):
        log["numero"].append((n, t)); return {"id": f"m{len(log['numero'])}", "contactId": "cli1"}
    async def texto(cid, t, sid=None): log["contato"].append((cid, t)); return {}
    async def nada(*a, **k): return {}
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "transferir_ticket", nada)
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", nada)
    return log


def test_so_responde_quando_chamam_a_dani():
    sim = ["Dani, manda o contrato", "Oi Dani!", "Bom dia, Dani. Preciso de um contrato",
           "[áudio do lead, transcrito]: Dani manda o contrato pro João",
           "[áudio do lead, transcrito]: Daniel, você tá aí?", "Oi, Danny, tudo bem?"]
    nao = ["ok, obrigado", "Danilo ligou?", "Fechou com a Dani?"]
    for t in sim:
        assert comandos.chamou_a_dani([{"type": "text", "text": "[recebido em 14/12]"}, {"type": "text", "text": t}]), t
    for t in nao:
        assert not comandos.chamou_a_dani([{"type": "text", "text": t}]), t


def test_mensagem_comum_do_advogado_nao_chama_o_claude(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    agent._client = None
    monkeypatch.setattr(agent, "client", lambda: (_ for _ in ()).throw(AssertionError("não devia chamar")))
    assert asyncio.run(comandos.processar("adv", [{"type": "text", "text": "ok, recebido"}])) is None
    assert log["contato"] == []


def test_sem_dados_a_dani_pede_ao_cliente_e_fecha_mesmo_abaixo_do_minimo(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = asyncio.run(comandos._preparar(ARGS))
    assert r["ok"] and "link_aprovacao" not in r and "CPF" in r["faltam"]
    n, abertura = log["numero"][0]
    assert n == "5512988887777" and "Dr. Rodrigo me pediu" in abertura and "- CPF" in abertura
    conv, lead = db.get_conversa("cli1"), db.get_lead("cli1")
    assert conv["status"] == "coleta_dados" and conv["fluxo"] == "rcpcc"
    assert lead["banco"] == "Banco Pan S.A." and lead["tipo_servico"] == "revisional"
    assert lead["proposta"]["inicial"]["valor_fmt"] == "R$ 1.970,00"
    nota = comandos.nota_para_dani(lead)
    assert "JÁ FECHOU" in nota and "registrar_fechamento" in nota and "revisional" in nota
    comandos.marcar_nota_informada("cli1")
    assert comandos.nota_para_dani(db.get_lead("cli1")) is None
    # o cliente manda os dados: o fechamento passa mesmo com dívida abaixo do mínimo (o advogado já fechou)
    ctx = agent.Contexto(contact_id="cli1")
    base = {"nome_completo": "João Teste da Silva", "cpf": "52998224725", "valor_divida": 15000,
            "forma_pagamento": "parcelado", "parcelas": 10, "documentos_recebidos": False, "tipo_servico": "revisional",
            "banco": None, "email": "joao@exemplo.com"}
    out = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", base)))
    assert out["ok"] and ctx.status_novo == "fechado"
    assert db.get_lead("cli1")["contratante"]["email"] == "joao@exemplo.com"


def test_dados_completos_vai_direto_o_link_de_aprovacao(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = asyncio.run(comandos._preparar(ARGS | COMPLETO | {"forma_pagamento": "parcelado", "parcelas": 5}))
    assert r["ok"] and r["link_aprovacao"].startswith("https://robo.exemplo/aprovar/") and r["faltam"] == []
    assert "link para assinar" in log["numero"][0][1] and "preciso destes dados" not in log["numero"][0][1]
    assert db.get_conversa("cli1")["status"] == "fechado"
    c = db.get_lead("cli1")["contratante"]
    assert c["cpf"] == "529.982.247-25" and c["parcelas"] == 5


def test_acima_do_limite_exige_honorario_e_numero_valido(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = asyncio.run(comandos._preparar(ARGS | {"valor_divida": 90000}))
    assert not r["ok"] and "honorário inicial" in r["erro"] and log["numero"] == []
    r = asyncio.run(comandos._preparar(ARGS | {"valor_divida": 90000, "honorario_inicial": 6000, "exito_pct": 15}))
    assert r["ok"] and db.get_lead("cli1")["honorarios"]["fixo"] == 6000
    assert db.get_lead("cli1")["proposta"]["inicial"]["valor_fmt"] == "R$ 6.000,00"
    assert not asyncio.run(comandos._preparar(ARGS | {"telefone": "123"}))["ok"]
    assert "próprio advogado" in asyncio.run(comandos._preparar(ARGS | {"telefone": "12 90000-0000"}))["erro"]
    monkeypatch.setattr(zapsign, "configurado", lambda: False)
    assert "ZapSign" in asyncio.run(comandos._preparar(ARGS))["erro"]


def _msg(content, stop):
    return {"id": "msg_x", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10}}


def test_ordem_completa_pelo_whatsapp(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    corpos = []
    respostas = [
        _msg([{"type": "thinking", "thinking": "", "signature": "sig"},
              {"type": "tool_use", "id": "tu1", "name": "preparar_contrato", "input": ARGS}], "tool_use"),
        _msg([{"type": "text", "text": "Pronto! Pedi ao João os dados que faltam."}], "end_turn"),
        _msg([{"type": "text", "text": "Combinado."}], "end_turn"),
    ]

    def handler(req):
        corpos.append(json.loads(req.content))
        return httpx2.Response(200, json=respostas[len(corpos) - 1])

    agent._client = anthropic.AsyncAnthropic(
        api_key="x", http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)))
    ordem = [{"type": "text", "text": "Dani, manda contrato pro João, 12 98888-7777, Pan, 15 mil"}]
    assert asyncio.run(comandos.processar("adv", ordem)) == "Pronto! Pedi ao João os dados que faltam."
    assert log["contato"] == [("adv", "Pronto! Pedi ao João os dados que faltam.")]
    assert corpos[0]["tools"][0]["name"] == "preparar_contrato" and "Dr. Rodrigo" in corpos[0]["system"]
    assert corpos[1]["messages"][2]["content"][0]["type"] == "tool_result"
    # dentro da sessão, a próxima mensagem continua a conversa mesmo sem "Dani"
    assert asyncio.run(comandos.processar("adv", [{"type": "text", "text": "valeu"}])) == "Combinado."
    hist = corpos[2]["messages"]
    assert hist[0]["content"][0]["text"].startswith("Dani, manda") and hist[-1]["content"][0]["text"] == "valeu"
    assert all(b.get("type") != "thinking" for m in hist for b in m["content"] if isinstance(b, dict))
    agent._client = None


def test_historico_guardado_comeca_e_termina_certo():
    u = {"role": "user", "content": [{"type": "text", "text": "Dani"}, {"type": "image", "source": {}}]}
    tu = {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "x", "input": {}}]}
    tr = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": "{}"}]}
    a = {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}
    g = comandos._guardar([u, tu, tr, a])
    assert g[0]["content"] == [{"type": "text", "text": "Dani"}] and len(g) == 4
    assert comandos._guardar([u, tu, tr, a], maximo=2) == []   # cortaria no meio: recomeça a sessão
    assert comandos._guardar([u, tu, tr]) == []                # terminou sem resposta: recomeça
