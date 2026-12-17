"""Serviço fora do bancário (distrato imobiliário, indenização...): o advogado descreve e o contrato escreve o que
ele disse. Dados fictícios; Digisac e ZapSign simulados."""
import asyncio
import json

from app import agent, assinatura, comandos, config, db, digisac, documentos, zapsign

PESSOA = {"nome_completo": "Rui Exemplo Fictício", "nacionalidade": "brasileiro", "estado_civil": "solteiro",
          "profissao": "vendedor", "rg": "12.345.678-9", "cpf": "529.982.247-25",
          "endereco_com_cep": "Rua Fictícia, 10, Taubaté/SP, CEP 12000-000", "email": "rui@exemplo.com",
          "como_pagar": "PIX à vista ou link do cartão em até 3x"}
DISTRATO = {"acao": "ação de rescisão contratual (distrato) c/c restituição de valores pagos",
            "resumo": "desfazer a compra do lote e buscar a devolução do que você pagou"}
HON = {"fixo": 2400, "entrada_pct": 0, "parcelas": 3, "exito_pct": 15}


def _cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "p.db"))
    for k, v in {"ADVOGADO_WHATSAPP": "5512900000000", "URL_PUBLICA": "https://robo.exemplo", "WEBHOOK_SECRET": "x",
                 "ZAPSIGN_API_TOKEN": "tk", "ADVOGADO_CPF": "000.000.000-00"}.items():
        monkeypatch.setenv(k, v)
    config.settings.cache_clear(); db._conn = None


def _mocks(monkeypatch):
    log = {"numero": [], "contato": [], "docs": []}

    async def numero(n, t):
        log["numero"].append((n, t)); return {"id": f"m{len(log['numero'])}", "contactId": "cli1"}
    async def texto(cid, t, sid=None): log["contato"].append((cid, t)); return {}
    async def nada(*a, **k): return {}
    async def contato(cid): return {"id": cid, "data": {"number": "5512999990000"}}

    async def criar(nome, pdf, sigs, ext):
        log["docs"].append((nome, pdf))
        n = len(log["docs"])
        return {"token": f"d{n}", "signers": [{"name": s["name"], "sign_url": f"https://zap/sign/{n}-{i}"}
                                               for i, s in enumerate(sigs)]}
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "transferir_ticket", nada)
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", nada)
    monkeypatch.setattr(digisac, "get_contato", contato)
    monkeypatch.setattr(zapsign, "criar_documento", criar)
    return log


def _texto(blocos) -> str:
    return " ".join([b.texto or "" for b in blocos] + [str(b.linhas or "") for b in blocos])


def test_contrato_e_procuracao_escrevem_a_acao_que_o_advogado_disse(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    c = {**PESSOA, "forma_pagamento": "cartao", "parcelas": 3, "servico": DISTRATO}
    t = _texto(documentos.contrato(c, "Loteadora Fictícia Ltda.", None, "10/01/2099", final=True,
                                   tipo="personalizado", hon=HON))
    assert "**AÇÃO DE RESCISÃO CONTRATUAL (DISTRATO) C/C RESTITUIÇÃO DE VALORES PAGOS**, em face de " \
           "**LOTEADORA FICTÍCIA LTDA.**" in t
    assert "Desfazer a compra do lote" in t and "proveito econômico" in t
    assert "banco" not in t.lower().replace("boleto bancário", "") and "instituição financeira" not in t
    assert "REVISIONAL" not in t.upper()
    # 3x no cartão, sem entrada e sem quadro de parcelas mensais
    assert "à vista, por PIX, com vencimento em 10/01/2099, ou no cartão de crédito, em até 3 (três) parcelas de " \
           "R$ 800,00" in t and "entrada" not in t
    p = documentos.procuracao(c, "Loteadora Fictícia Ltda.", final=True, tipo="personalizado")
    tp = _texto(p)
    assert "no seguinte caso: **AÇÃO DE RESCISÃO CONTRATUAL" in tp and "neste caso" in tp
    assert not any("HIPOSSUFICIÊNCIA" in (b.texto or "") for b in p)  # declaração só quando o advogado pede
    # sem processo: procuração para atuar fora da Justiça, sem gratuidade, e o contrato sem cláusulas de processo
    ext = {**c, "servico": {**DISTRATO, "judicial": False}}
    pe = documentos.procuracao(ext, "Loteadora Fictícia Ltda.", final=True, tipo="personalizado")
    assert "extrajudicialmente perante **LOTEADORA FICTÍCIA LTDA.**" in _texto(pe)
    assert not any("HIPOSSUFICIÊNCIA" in (b.texto or "") for b in pe)
    te = _texto(documentos.contrato(ext, "Loteadora Fictícia Ltda.", None, "10/01/2099", final=True,
                                    tipo="personalizado", hon=HON))
    assert "assessoria jurídica" in te and "sucumbência" not in te and "Poder Judiciário" not in te
    # sem a ação descrita, o contrato não sai (fica [PREENCHER] e a aprovação recusa)
    assert documentos.pendentes(documentos.contrato({**PESSOA, "servico": {}}, None, None, "10/01/2099",
                                                    tipo="personalizado", hon=HON))
    assert documentos.descricao_servico({"tipo_servico": "personalizado", "banco": "Loteadora Fictícia Ltda.",
                                         "contratante": {"servico": DISTRATO}}) == \
        "ação de rescisão contratual (distrato) c/c restituição de valores pagos contra Loteadora Fictícia Ltda."


def test_ordem_de_distrato_pelo_whatsapp_e_correcao_nao_volta_para_revisional(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    base = {"telefone": "(12) 98888-7777", "nome": PESSOA["nome_completo"], "tipo_servico": "personalizado",
            "banco": "Loteadora Fictícia Ltda.", "forma_pagamento": "cartao"}
    # sem a ação ou sem honorário, a Dani pergunta ao advogado em vez de inventar
    r = asyncio.run(comandos._preparar(base | {"honorario_inicial": 2400, "exito_pct": 15}))
    assert not r["ok"] and "ação" in r["erro"]
    r = asyncio.run(comandos._preparar(base | {"acao": DISTRATO["acao"]}))
    assert not r["ok"] and "honorário inicial" in r["erro"]
    assert log["numero"] == []  # nada foi ao cliente
    r = asyncio.run(comandos._preparar(base | {"acao": DISTRATO["acao"], "resumo_servico": DISTRATO["resumo"],
                                               "honorario_inicial": 2400, "honorario_parcelas": 3, "exito_pct": 15}))
    assert r["ok"] and "distrato" in r["tipo_servico"] and "Loteadora" in r["tipo_servico"]
    lead = db.get_lead("cli1")
    assert lead["tipo_servico"] == "personalizado" and lead["contratante"]["servico"]["acao"] == DISTRATO["acao"]
    assert lead["honorarios"] | {"validado_em": 0} == HON | {"validado_em": 0}
    assert lead["contratante"]["forma_pagamento"] == "cartao" and lead["contratante"]["parcelas"] == 3
    nota = comandos.nota_para_dani(lead)
    assert "personalizado" in nota and "NÃO troque por revisional" in nota and "cartão" in nota
    # corrigir só o êxito mantém o serviço, o inicial e o cartão
    asyncio.run(comandos._preparar({"contact_id": "cli1", "nome": PESSOA["nome_completo"], "exito_pct": 20,
                                    "so_corrigir": True}))
    lead = db.get_lead("cli1")
    assert lead["tipo_servico"] == "personalizado" and lead["contratante"]["servico"]["acao"] == DISTRATO["acao"]
    assert lead["honorarios"]["fixo"] == 2400 and lead["honorarios"]["parcelas"] == 3
    assert lead["honorarios"]["exito_pct"] == 20 and lead["honorarios"]["entrada_pct"] == 0
    # a Dani coleta os dados com o cliente; o fechamento dela não troca o serviço por revisional
    ctx = agent.Contexto(contact_id="cli1")
    fech = {**PESSOA, "cpf": "52998224725", "valor_divida": None, "forma_pagamento": "avista",
            "documentos_recebidos": False, "tipo_servico": "revisional", "banco": None}
    out = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", fech)))
    assert out["ok"] and "valor_divida" not in out["faltando"]
    lead = db.get_lead("cli1")
    assert lead["tipo_servico"] == "personalizado" and lead["contratante"]["tipo_servico"] == "personalizado"
    assert lead["contratante"]["forma_pagamento"] == "cartao"
    aviso = next(t for n, t in log["numero"] if "CONTRATO FECHADO" in t)
    assert "distrato" in aviso and "proveito econômico" in aviso and "3x no cartão" in aviso
    pacote = asyncio.run(documentos.gerar_pacote("cli1", lead, True))
    assert [p[0] for p in pacote if p[0].endswith(".pdf")] == ["contrato-rui.pdf", "procuracao-rui.pdf"]  # sem laudo


def test_aprovacao_de_servico_personalizado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("c9", {"tipo_servico": "personalizado", "banco": "Loteadora Fictícia Ltda.", "honorarios": HON,
                          "contratante": {**PESSOA, "tipo_servico": "personalizado", "servico": DISTRATO,
                                          "forma_pagamento": "cartao", "parcelas": 3}}, None, None)
    db.get_conversa("c9")
    token = assinatura.criar_aprovacao("c9")
    pagina = assinatura.pagina_aprovacao(token)
    assert "Outro serviço" in pagina and DISTRATO["acao"] in pagina and "parcelado no cartão" in pagina
    f = assinatura.valores_iniciais("c9")
    assert f["tipo_servico"] == "personalizado" and f["servico_acao"] == DISTRATO["acao"] and f["valor_divida"] == ""
    assert f["forma_pagamento"] == "cartao" and f["parcelas"] == "3"
    f["vencimento"] = "2099-01-10"
    assert assinatura.validar({**f, "servico_acao": ""}, HON) == ["Preencha: ação ou serviço (como vai no contrato)"]
    r = asyncio.run(assinatura.aprovar(token, f))
    assert r.get("ok"), r
    assert [d[0] for d in log["docs"]] == ["Contrato de honorários - Rui Exemplo Fictício",
                                           "Procuração - Rui Exemplo Fictício"]
    lead = db.get_lead("c9")
    assert lead["contratante"]["servico"]["acao"] == DISTRATO["acao"] and lead["contratante"]["parcelas"] == 3
    docs = assinatura.lista_documentos(lead)
    assert "Extrato da conta dos últimos 6 meses" not in docs and any("Comprovantes de pagamento" in d for d in docs)


def test_trocar_revisional_por_distrato_reenvia_minutas_ao_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    arquivos = []

    async def arquivo(n, dados, mime, nome, legenda=""):
        arquivos.append((nome, dados)); return {}
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", arquivo)
    # o contrato saiu errado como revisional, com os dados do cliente completos
    db.salvar_lead("c7", {"tipo_servico": "revisional", "banco": "Loteadora Fictícia Ltda.", "honorarios": HON,
                          "contratante": {**PESSOA, "tipo_servico": "revisional"}}, None, None)
    r = asyncio.run(comandos._preparar({"contact_id": "c7", "nome": PESSOA["nome_completo"], "so_corrigir": True,
                                        "tipo_servico": "personalizado", "acao": DISTRATO["acao"],
                                        "forma_pagamento": "cartao", "honorario_parcelas": 3}))
    assert r["ok"] and "refazer_contrato" in r["instrucao"] and log["contato"] == []  # nada ao cliente
    assert [a[0] for a in arquivos if a[0].endswith(".pdf")] == ["contrato-rui.pdf", "procuracao-rui.pdf"]
    assert any("Aprovar contrato de Rui Exemplo Fictício" in t for _, t in log["numero"])
    lead = db.get_lead("c7")
    assert lead["contratante"]["tipo_servico"] == "personalizado" and lead["honorarios"]["fixo"] == 2400
    assert assinatura.situacao("c7") == "pendente"


def test_advogado_diz_como_pagar_e_a_dani_refaz_as_minutas(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    arquivos = []

    async def arquivo(n, dados, mime, nome, legenda=""):
        arquivos.append(nome); return {}
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", arquivo)
    sem = {k: v for k, v in PESSOA.items() if k != "como_pagar"}
    db.salvar_lead("c8", {"tipo_servico": "revisional", "banco": "Banco Fictício S.A.", "valor_divida_atual": 15000,
                          "contratante": sem}, None, None)
    r = asyncio.run(comandos._preparar({"contact_id": "c8", "nome": PESSOA["nome_completo"], "so_corrigir": True,
                                        "como_pagar": "  boleto  bancário em 5x "}))
    assert r["ok"] and log["contato"] == [] and "contrato-rui.pdf" in arquivos
    assert db.get_lead("c8")["contratante"]["como_pagar"] == "boleto bancário em 5x"
    assert assinatura.valores_iniciais("c8")["como_pagar"] == "boleto bancário em 5x"


def test_declaracao_so_quando_pedida_e_so_a_procuracao(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    arquivos = []

    async def arquivo(n, dados, mime, nome, legenda=""):
        arquivos.append(nome); return {}
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", arquivo)
    db.salvar_lead("c6", {"tipo_servico": "personalizado", "banco": "Loteadora Fictícia Ltda.", "honorarios": HON,
                          "contratante": {**PESSOA, "tipo_servico": "personalizado", "servico": DISTRATO,
                                          "forma_pagamento": "cartao", "parcelas": 3}}, None, None)
    db.get_conversa("c6")
    # "me manda só a procuração": só ela, sem declaração e sem link de aprovação novo
    r = asyncio.run(comandos._refazer({"contact_id": "c6", "so": "procuracao"}))
    assert r["ok"] and arquivos == ["procuracao-rui.pdf", "procuracao-rui.docx"] and log["numero"] == []
    assert not asyncio.run(comandos._refazer({"contact_id": "c6", "so": "declaracao"}))["ok"]  # não foi pedida
    # "faz a declaração de hipossuficiência do Rui": documento à parte, vai ao ZapSign com o contrato e a procuração
    arquivos.clear()
    r = asyncio.run(comandos._declaracao({"contact_id": "c6"}))
    assert r["ok"] and arquivos == ["declaracao-hipossuficiencia-rui.pdf", "declaracao-hipossuficiencia-rui.docx"]
    token = assinatura.criar_aprovacao("c6")
    f = assinatura.valores_iniciais("c6") | {"vencimento": "2099-01-10"}
    assert asyncio.run(assinatura.aprovar(token, f)).get("ok")
    assert [d[0] for d in log["docs"]] == ["Contrato de honorários - Rui Exemplo Fictício",
                                           "Procuração - Rui Exemplo Fictício",
                                           "Declaração de hipossuficiência - Rui Exemplo Fictício"]
    cliente = log["contato"][-1][1]
    assert "Procuração: https://zap/sign/2-0" in cliente and "Declaração de hipossuficiência: https://zap" in cliente
    # tirar: não vai mais
    asyncio.run(comandos._declaracao({"contact_id": "c6", "tirar": True}))
    assert not db.get_lead("c6")["contratante"]["hipossuficiencia"]
