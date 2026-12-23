"""Ordens do advogado à Dani ("Dani, manda o contrato...") com Claude e Digisac simulados."""
import asyncio
import json

import anthropic
import httpx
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


def test_com_trava_do_nome_mensagem_comum_nao_chama_o_claude(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("COMANDOS_SO_COM_NOME", "true"); config.settings.cache_clear()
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
    assert "número do advogado" in asyncio.run(comandos._preparar(ARGS | {"telefone": "12 90000-0000"}))["erro"]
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
        _msg([{"type": "text", "text": "[SEM RESPOSTA]"}], "end_turn"),
        _msg([{"type": "text", "text": "Tiro, sim."}], "end_turn"),
    ]

    def handler(req):
        corpos.append(json.loads(req.content))
        return httpx2.Response(200, json=respostas[len(corpos) - 1])

    agent._client = anthropic.AsyncAnthropic(
        api_key="x", http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)))
    ordem = [{"type": "text", "text": "Dani, manda contrato pro João, 12 98888-7777, Pan, 15 mil"}]
    assert asyncio.run(comandos.processar("adv", ordem)) == "Pronto! Pedi ao João os dados que faltam."
    assert log["contato"] == [("adv", "Pronto! Pedi ao João os dados que faltam.")]
    assert {x["name"] for x in corpos[0]["tools"]} == {"buscar_cliente", "ler_conversa", "preparar_contrato",
                                                          "refazer_contrato", "aprovar_e_enviar",
                                                          "enviar_link_assinatura", "guardar_material",
                                                          "listar_materiais", "apagar_material",
                                                          "declaracao_hipossuficiencia"}
    assert "Dr. Rodrigo" in corpos[0]["system"] and "NUNCA peça o telefone" in corpos[0]["system"]
    assert corpos[1]["messages"][2]["content"][0]["type"] == "tool_result"
    # dentro da sessão, a próxima mensagem continua a conversa mesmo sem "Dani"
    assert asyncio.run(comandos.processar("adv", [{"type": "text", "text": "valeu"}])) == "Combinado."
    hist = corpos[2]["messages"]
    assert hist[0]["content"][0]["text"].startswith("Dani, manda") and hist[-1]["content"][0]["text"] == "valeu"
    assert all(b.get("type") != "thinking" for m in hist for b in m["content"] if isinstance(b, dict))
    # "ok" sem pedido: a Dani não responde nada
    assert asyncio.run(comandos.processar("adv", [{"type": "text", "text": "ok"}])) is None
    assert len(log["contato"]) == 2
    # 24 horas: sem sessão e sem dizer "Dani", ela atende mesmo assim (áudio da meia-noite)
    db.kv_set("admin_sessao", "{}")
    audio = [{"type": "text", "text": "[áudio do lead, transcrito]: e está tudo ok, só tira da minuta aquela parte"}]
    assert asyncio.run(comandos.processar("adv", audio)) == "Tiro, sim."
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


# ------------------------------------------------------------------ cliente achado no Digisac pelo nome
CONTATO_EX = {"id": "cliE", "name": "igreja exemplo central", "data": {"number": "5585900001234"}, "serviceId": "svc1",
             "lastMessageAt": "2026-12-14T21:35:29.537Z", "isGroup": False}


def _lead_exemplo():
    db.get_conversa("cliE")
    db.salvar_lead("cliE", {"nome": "Gervásio Exemplo Fictício", "banco": "Banco Exemplo",
                            "valor_divida_atual": 25000, "observacoes": "Caso fictício de teste."}, 60, "quente")
    db.salvar_conversa("cliE", status="humano", pausado_ate=9e12)


def _digisac_fake(monkeypatch, contatos):
    async def get_contato(cid): return next((c for c in contatos if c["id"] == cid), {})
    async def buscar(termo, n=30, passos=None):
        return [c for c in contatos if any(p in digisac._rotulo(c["name"]) for p in digisac._rotulo(termo).split())]
    monkeypatch.setattr(digisac, "get_contato", get_contato)
    monkeypatch.setattr(digisac, "buscar_contatos", buscar)


def test_busca_acha_pelo_nome_do_lead_ou_do_contato(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    _lead_exemplo()
    outro = {"id": "cliX", "name": "Gervásia Teste", "data": {"number": "5512999990000"}, "serviceId": "svc1",
             "lastMessageAt": "2026-12-01T10:00:00Z"}
    _digisac_fake(monkeypatch, [CONTATO_EX, outro, {"id": "grp", "name": "Gervásio grupo", "isGroup": True}])
    r = asyncio.run(comandos._buscar({"nome": "Gervásio"}))
    assert r["ok"] and r["resultados"][0]["contact_id"] == "cliE"  # nome do lead bate; o contato é "ministério"
    f = r["resultados"][0]
    assert f["banco"] == "Banco Exemplo" and f["divida"] == 25000 and f["telefone"] == "(85) 90000-1234"
    assert f["nome_no_digisac"] == "igreja exemplo central" and f["ultima_mensagem"].startswith("14/12/2026")
    assert "grp" not in {x["contact_id"] for x in r["resultados"]}
    assert asyncio.run(comandos._buscar({"nome": "Igreja Exemplo"}))["resultados"][0]["contact_id"] == "cliE"
    assert asyncio.run(comandos._buscar({"nome": "Zé Ninguém"}))["resultados"] == []
    assert not asyncio.run(comandos._buscar({"nome": "da"}))["ok"]


def test_contrato_na_mesma_conversa_e_dani_responde_mesmo_com_chamado_do_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("DIGISAC_SERVICE_ID", "svc1"); config.settings.cache_clear()
    from app import main
    log = _mocks(monkeypatch)
    _lead_exemplo()
    _digisac_fake(monkeypatch, [CONTATO_EX])
    assert not main._coleta_pedida_pelo_advogado("cliE")  # antes da ordem, chamado com o advogado = Dani calada
    r = asyncio.run(comandos._preparar({"contact_id": "cliE", "nome": "Gervásio Exemplo Fictício"}))
    assert r["ok"] and log["numero"] == [] and log["contato"][0][0] == "cliE"  # escreveu na mesma conversa
    assert "Dr. Rodrigo me pediu" in log["contato"][0][1]
    lead, conv = db.get_lead("cliE"), db.get_conversa("cliE")
    assert lead["banco"] == "Banco Exemplo" and lead["proposta"]["inicial"]["valor_fmt"] == "R$ 2.470,00"  # da busca
    assert conv["status"] == "coleta_dados" and conv["pausado_ate"] == 0 and conv["service_id"] == "svc1"
    assert main._coleta_pedida_pelo_advogado("cliE")
    assert not main._coleta_pedida_pelo_advogado("desconhecido") and db.status_conversa("desconhecido") is None

    # corrigir os honorários sem escrever ao cliente: "1.970 em até 10x e 20%"
    r = asyncio.run(comandos._preparar({"contact_id": "cliE", "nome": "Gervásio Exemplo Fictício",
                                        "honorario_inicial": 1970, "honorario_parcelas": 10, "exito_pct": 20,
                                        "so_corrigir": True}))
    assert r["ok"] and len(log["contato"]) == 1 and log["numero"] == []
    lead = db.get_lead("cliE")
    assert lead["honorarios"]["entrada_pct"] == 0 and lead["honorarios"]["parcelas"] == 10
    assert lead["proposta"]["inicial"]["texto"] == "R$ 1.970,00 à vista ou em até 10x de R$ 197,00"
    assert lead["proposta"]["exito"]["pct_sobre_economia"] == 20
    assert lead["_nota_advogado"]["abertura"] and db.get_conversa("cliE")["status"] == "coleta_dados"
    # corrigir só um dado mantém os honorários combinados
    asyncio.run(comandos._preparar({"contact_id": "cliE", "nome": "Gervásio Exemplo Fictício",
                                    "email": "f@exemplo.com", "so_corrigir": True}))
    lead = db.get_lead("cliE")
    assert lead["contratante"]["email"] == "f@exemplo.com" and lead["honorarios"]["parcelas"] == 10
    assert lead["proposta"]["inicial"]["texto"] == "R$ 1.970,00 à vista ou em até 10x de R$ 197,00"
    assert not asyncio.run(comandos._preparar({"nome": "Fulano", "so_corrigir": True}))["ok"]
    # o advogado escreveu ao cliente (Dani saiu); "volta a cuidar dele" devolve a coleta sem escrever ao cliente
    db.salvar_conversa("cliE", status="humano", pausado_ate=9e12)
    asyncio.run(comandos._preparar({"contact_id": "cliE", "nome": "Gervásio Exemplo Fictício", "so_corrigir": True}))
    conv = db.get_conversa("cliE")
    assert conv["status"] == "coleta_dados" and conv["pausado_ate"] == 0 and len(log["contato"]) == 1


def test_contato_de_outro_numero_do_digisac_recebe_pelo_whatsapp_do_escritorio(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    monkeypatch.setenv("DIGISAC_SERVICE_ID", "svc1"); config.settings.cache_clear()
    log = _mocks(monkeypatch)
    _digisac_fake(monkeypatch, [CONTATO_EX | {"id": "cliP", "serviceId": "particular"}])
    r = asyncio.run(comandos._preparar({"contact_id": "cliP", "nome": "Gervásio Exemplo"}))
    assert r["ok"] and log["contato"] == [] and log["numero"][0][0] == "5585900001234"
    assert db.get_conversa("cli1")["status"] == "coleta_dados"  # o contato no número do escritório


def test_entrada_padrao_so_no_parcelamento_padrao(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    assert comandos._honorarios({}, 15000) is None
    h = comandos._honorarios({"honorario_inicial": 3000}, 15000)
    assert h["entrada_pct"] == 30 and h["parcelas"] == 5 and h["exito_pct"] == 30
    assert comandos._honorarios({"honorario_parcelas": 10}, 15000) | {"validado_em": 0} == \
        {"fixo": 1970.0, "entrada_pct": 0, "parcelas": 10, "exito_pct": 30, "validado_em": 0}
    assert comandos._honorarios({"honorario_parcelas": 10, "entrada_pct": 20}, 25000)["entrada_pct"] == 20


def test_ler_conversa_traz_texto_e_fotos_do_cliente(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    db.kv_set("dani_user_id", "dani")
    msgs = [{"id": "3", "type": "image", "isFromMe": False, "timestamp": "2026-12-14T20:59:00Z", "text": "meu RG"},
            {"id": "2", "type": "chat", "isFromMe": True, "userId": "adv", "timestamp": "2026-12-14T20:58:19Z",
             "text": "confirma o telefone"},
            {"id": "1", "type": "chat", "isFromMe": False, "timestamp": "2026-12-14T20:54:08Z", "text": "OK"}]
    async def listar(cid, n=10): return msgs
    async def baixar(m, tentativas=6): return (b"\x89PNG\r\n\x1a\n" + b"0" * 20, "image/png")
    monkeypatch.setattr(digisac, "listar_mensagens", listar)
    monkeypatch.setattr(digisac, "baixar_arquivo", baixar)
    blocos = asyncio.run(comandos._ler_conversa({"contact_id": "cliE"}))
    linhas = blocos[0]["text"].splitlines()
    assert linhas[1] == "14/12/2026 17:54 cliente: OK" and linhas[2].endswith("escritório: confirma o telefone")
    assert linhas[3].endswith("cliente: [foto] meu RG")
    assert [b["type"] for b in blocos] == ["text", "text", "image"]
    # na sessão guardada, a foto sai de dentro do resultado da ferramenta
    hist = [{"role": "user", "content": [{"type": "text", "text": "Dani"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "1", "name": "ler_conversa", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "1", "content": blocos}]},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    guardado = comandos._guardar(hist)
    assert [b["type"] for b in guardado[2]["content"][0]["content"]] == ["text", "text"]


def test_busca_no_digisac_descobre_o_filtro_que_funciona(monkeypatch):
    import httpx
    pedidos = []

    def handler(req):
        q = dict(req.url.params)
        pedidos.append(q)
        if "where[$or][0][name][$iLike]" in q:
            return httpx.Response(400, json={"erro": "operador"})
        if "where[name][$iLike]" in q:
            alvo = q["where[name][$iLike]"].strip("%")
            todos = [{"id": "a", "name": "Igreja Exemplo"}, {"id": "b", "name": "Maria"}]
            return httpx.Response(200, json={"data": [c for c in todos if alvo in digisac._rotulo(c["name"])]})
        return httpx.Response(200, json={"data": [{"id": "z", "name": "qualquer"}]})  # filtro ignorado

    monkeypatch.setattr(digisac, "_client", lambda: httpx.AsyncClient(base_url="https://d.exemplo",
                                                                     transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(digisac, "_FILTRO_OK", [])
    passos = []
    achados = asyncio.run(digisac.buscar_contatos("exemplo", passos=passos))
    assert [c["id"] for c in achados] == ["a"] and digisac._FILTRO_OK == ["name"]
    assert asyncio.run(digisac.buscar_contatos("ninguem")) == []
    assert digisac.numero_do_contato({"idFromService": "5585900001234@c.us"}) == "5585900001234"


def test_ordem_com_curador_dani_fala_com_quem_assina(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = asyncio.run(comandos._preparar(ARGS | {"nome": "Marcos Titular Fictício", "tipo_servico": "extrajudicial",
                                               "representante": {"tipo": "curador",
                                                                 "nome_completo": "Pedro Curador Fictício"}}))
    assert r["ok"]
    abertura = log["numero"][0][1]
    assert abertura.startswith("Oi, Pedro!") and "contrato de honorários de Marcos Titular Fictício" in abertura
    assert "que você vai assinar como curador(a)" in abertura
    do_titular = abertura.split("Do(a) Marcos:")[1].split("Seus (de quem assina):")[0]
    assert "- CPF" in do_titular and "- endereço com CEP" in do_titular and "- RG" not in do_titular
    seus = abertura.split("Seus (de quem assina):")[1]
    assert "- CPF" in seus and "- e-mail" in seus and "- foto do termo de curatela" in seus
    assert "nome completo" not in seus  # o nome de quem assina já veio na ordem
    lead = db.get_lead("cli1")
    assert lead["contratante"]["representante"]["tipo"] == "curador"
    nota = comandos.nota_para_dani(lead)
    assert "TITULAR da dívida, Marcos Titular Fictício" in nota and "representante (tipo curador)" in nota
    assert "curador" in comandos._system()


def test_fechamento_da_dani_com_representante(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    asyncio.run(comandos._preparar(ARGS | {"nome": "Marcos Titular Fictício",
                                           "representante": {"tipo": "pai_mae"}}))
    ctx = agent.Contexto(contact_id="cli1")
    base = {"nome_completo": "Marcos Titular Fictício", "cpf": "52998224725", "valor_divida": 15000,
            "endereco_com_cep": "Rua Fictícia, 1, Taubaté/SP, CEP 12000-000", "forma_pagamento": "avista",
            "documentos_recebidos": True, "tipo_servico": "revisional",
            "representante": {"tipo": "pai_mae", "nome_completo": "Ana Mãe Fictícia", "cpf": "123"}}
    out = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", base)))
    assert not out["ok"] and "representante" in out["erro"]
    base["representante"] |= {"cpf": "111.444.777-35", "email": "ana@exemplo.com"}
    out = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", base)))
    assert out["ok"]
    assert "rg" not in out["faltando"] and "email" not in out["faltando"]  # do titular, opcionais
    assert "rg do representante" in out["faltando"] and "cpf do representante" not in out["faltando"]
    rep = db.get_lead("cli1")["contratante"]["representante"]
    assert rep["nome_completo"] == "Ana Mãe Fictícia" and rep["tipo"] == "pai_mae"
    aviso = next(t for n, t in log["numero"] if "CONTRATO FECHADO" in t)
    assert "Assina por ele: genitor(a) Ana Mãe Fictícia" in aviso and "procuração" in aviso


def test_refazer_contrato_manda_minutas_novas_e_link_novo(monkeypatch, tmp_path):
    from datetime import date, timedelta
    from app import assinatura, documentos
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    arquivos = []
    async def arquivo(n, dados, mime, nome, legenda=""): arquivos.append((n, nome, legenda, dados)); return {}
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", arquivo)
    _lead_exemplo()
    _digisac_fake(monkeypatch, [CONTATO_EX])
    assert not asyncio.run(comandos._refazer({"contact_id": "cliE"}))["ok"]  # sem contrato em andamento
    amanha = date.today() + timedelta(days=1)
    r = asyncio.run(comandos._preparar({"contact_id": "cliE", "nome": "Gervásio Exemplo Fictício",
                                        "tipo_servico": "extrajudicial", "honorario_inicial": 1970,
                                        "honorario_parcelas": 10, "exito_pct": 20, "eu_preencho": True,
                                        "forma_pagamento": "parcelado",
                                        "primeiro_vencimento": amanha.strftime("%d/%m/%Y"), **COMPLETO}))
    assert r["ok"] and db.get_lead("cliE")["primeiro_vencimento"] == amanha.isoformat()
    primeiro = r["link_aprovacao"].rsplit("/", 1)[1]
    assert assinatura.valores_iniciais("cliE")["vencimento"] == amanha.isoformat()  # data combinada já na página

    log["numero"].clear(); log["contato"].clear()
    r = asyncio.run(comandos._refazer({"contact_id": "cliE"}))
    assert r["ok"] and r["primeiro_vencimento"] == amanha.strftime("%d/%m/%Y")
    assert [a[1] for a in arquivos] == ["contrato-gervásio.pdf", "contrato-gervásio.docx",
                                        "procuracao-gervásio.pdf", "procuracao-gervásio.docx"]  # sem laudo
    assert all(a[0] == "5512900000000" for a in arquivos) and arquivos[0][2] == "Minutas refeitas no modelo atual"
    import io
    from pypdf import PdfReader
    txt = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(arquivos[0][3])).pages).split())
    assert "ESTE CONTRATO EM 1 MINUTO" in txt and "NEGOCIAÇÃO EXTRAJUDICIAL" in txt and "PIX" in txt
    assert f"10 parcelas de R$ 197,00, a primeira em {amanha.strftime('%d/%m/%Y')}" in txt  # data combinada
    (adv, msg), = log["numero"]
    assert adv == "5512900000000" and "refeito" in msg and "https://robo.exemplo/aprovar/" in msg
    assert assinatura.situacao("cliE") == "pendente" and assinatura._carregar(primeiro)["status"] == "substituido"
    assert log["contato"] == []  # não escreveu ao cliente

    # já foi ao ZapSign: refaz, mas avisa para cancelar o envelope anterior
    token = db.kv_get("aprov_cid:cliE")
    a = assinatura._carregar(token); a["status"] = "enviado"; assinatura._salvar(token, a)
    r = asyncio.run(comandos._refazer({"contact_id": "cliE", "primeiro_vencimento": "01/01/2000"}))
    assert not r["ok"] and "já passou" in r["erro"]
    r = asyncio.run(comandos._refazer({"contact_id": "cliE"}))
    assert r["ok"] and "cancelar o anterior no ZapSign" in r["instrucao"]


def test_data_combinada():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    assert comandos._data((hoje + timedelta(days=1)).strftime("%d/%m/%Y")) == (hoje + timedelta(days=1)).isoformat()
    assert comandos._data(hoje.isoformat()) == hoje.isoformat()
    assert comandos._data("01/01/2000") is None and comandos._data("32/13/2027") is None and comandos._data("") is None
    ontem = hoje - timedelta(days=1)
    assert comandos._data(ontem.strftime("%d/%m")) == ontem.replace(year=ontem.year + 1).isoformat()  # sem ano: próximo
    assert "Hoje é " + hoje.strftime("%d/%m/%Y") in comandos._system() and "refazer_contrato" in comandos._system()


def test_numero_de_fora_do_brasil_e_nono_digito():
    tel = comandos._telefone
    assert tel("+41 70 000 00 01") == "41700000001" == tel("0041 70 000 00 01") == tel("41 70 000 00 01")
    assert tel("+351 912 345 678") == "351912345678" and tel("+55 12 98888-7777") == "5512988887777"
    assert tel("(12) 98888-7777") == "5512988887777" and tel("12 3456-7890") == "551234567890"
    assert tel("123") is None and tel("") is None
    assert comandos._fmt_tel("41700000001") == "+41700000001"
    assert comandos._fmt_tel("5512988887777") == "(12) 98888-7777"
    assert comandos._variantes("5541988887777") == ["5541988887777", "554188887777"]
    assert comandos._variantes("554188887777") == ["554188887777", "5541988887777"]
    assert comandos._variantes("41700000001") == ["41700000001"]
    assert "phone_number" not in zapsign.signatario("X", "41700000001")
    assert zapsign.signatario("X", "5512988887777")["phone_number"] == "12988887777"


def test_cliente_fora_da_base_recebe_pelo_numero(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    tentativas = []

    async def numero(n, t):
        tentativas.append(n)
        if n == "5541988887777":  # conta antiga do WhatsApp, sem o 9
            req = httpx.Request("POST", "https://d.exemplo/messages")
            raise httpx.HTTPStatusError("400", request=req, response=httpx.Response(
                400, request=req, text='{"message":"WhatsApp contact (5541988887777@c.us) does not exist."}'))
        log["numero"].append((n, t)); return {"contactId": f"novo-{n}"}
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    base = {"nome": "Jairo Exemplo Fictício", "banco": "Banco Exemplo", "valor_divida": 15000}
    r = asyncio.run(comandos._preparar(base | {"telefone": "+41 70 000 00 01"}))
    assert r["ok"] and tentativas == ["41700000001"] and r["telefone"] == "+41700000001"
    assert db.get_lead("novo-41700000001")["nome"] == "Jairo Exemplo Fictício"
    r = asyncio.run(comandos._preparar(base | {"telefone": "(41) 98888-7777"}))
    assert r["ok"] and tentativas[1:] == ["5541988887777", "554188887777"]  # tentou sem o 9
    async def nunca(n, t):
        req = httpx.Request("POST", "https://d.exemplo/messages")
        raise httpx.HTTPStatusError("400", request=req, response=httpx.Response(400, request=req,
                                                                                text="does not exist"))
    monkeypatch.setattr(digisac, "enviar_texto_numero", nunca)
    r = asyncio.run(comandos._preparar(base | {"telefone": "+41 70 000 00 02"}))
    assert not r["ok"] and "+41700000002 não tem WhatsApp" in r["erro"] and "código do país" in r["erro"]


def test_equipe_autorizada_da_ordens_como_o_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import main
    monkeypatch.setenv("EQUIPE_WHATSAPP", "(12) 97777-1111"); config.settings.cache_clear()
    db.kv_set("contato_advogado", "adv1")
    # ao subir o servidor, a Dani se apresenta uma vez ao número novo e guarda o contato
    assert asyncio.run(main._apresentar_equipe()) == 1
    assert asyncio.run(main._apresentar_equipe()) == 0  # não repete
    numero, texto = log["numero"][0]
    assert numero == "(12) 97777-1111" and "liberou este número" in texto
    assert comandos.eh_comandante("cli1") and comandos.eh_comandante("adv1") and not comandos.eh_comandante("x")
    assert db.get_conversa("cli1")["status"] == "ignorado"
    # o que ela pede volta para o WhatsApp dela; a conversa dela é separada da do advogado
    tok = comandos._quem.set("cli1")
    try:
        assert comandos._destino() == "(12) 97777-1111" and comandos._chave_sessao() == "admin_sessao:cli1"
        assert "da equipe do escritório" in comandos._quem_fala()
    finally:
        comandos._quem.reset(tok)
    assert comandos._destino() == "5512900000000" and comandos._chave_sessao() == "admin_sessao"
    # número da equipe nunca vira cliente de contrato
    r = asyncio.run(comandos._preparar(ARGS | {"telefone": "12977771111"}))
    assert not r["ok"] and "equipe" in r["erro"]
    # tirou o número do Railway: deixa de mandar
    monkeypatch.setenv("EQUIPE_WHATSAPP", ""); config.settings.cache_clear()
    assert not comandos.eh_comandante("cli1") and comandos.eh_comandante("adv1")


def test_equipe_cadastrada_pelo_servidor(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from fastapi.testclient import TestClient
    from app import main
    c = TestClient(main.app)
    assert c.get("/equipe?secret=errado&adicionar=12977771111").status_code == 403
    assert c.get("/equipe?secret=x&adicionar=123").status_code == 400
    r = c.get("/equipe?secret=x&adicionar=5512977771111").json()
    assert r["apresentados"] == 1 and r["numeros"] == ["*********1111"] and "cli1" in r["contatos"]
    assert "liberou este número" in log["numero"][0][1] and comandos.eh_comandante("cli1")
    assert c.get("/equipe?secret=x&adicionar=12977771111").json()["apresentados"] == 0  # já conhecido
    r = c.get("/equipe?secret=x&remover=12977771111").json()
    assert r["numeros"] == [] and r["contatos"] == {} and not comandos.eh_comandante("cli1")


def test_aviso_de_cobranca_tambem_vai_para_a_equipe(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("DB_PATH", str(tmp_path / "eq.db"))
    monkeypatch.setenv("ADVOGADO_WHATSAPP", "5512911110000")
    monkeypatch.setenv("EQUIPE_WHATSAPP", "5512922220000")
    from app import agent, config, db, digisac
    config.settings.cache_clear(); db._conn = None
    enviados = []

    async def envia(numero, texto):
        enviados.append(numero)
    monkeypatch.setattr(digisac, "enviar_texto_numero", envia)
    ctx = agent.Contexto(contact_id="q1", nome="Fulano")
    asyncio.run(agent._avisar_advogado(ctx, "PAGAMENTO ATRASADO", "x"))
    asyncio.run(agent._avisar_advogado(ctx, "Transferência para humano", "y"))
    assert enviados == ["5512911110000", "5512922220000", "5512911110000"]
