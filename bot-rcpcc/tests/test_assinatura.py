"""Aprovação com um toque e assinatura pelo ZapSign (ZapSign e Digisac simulados)."""
import asyncio
import json

from fastapi.testclient import TestClient

from app import assinatura, config, db, digisac, documentos, zapsign

CONTRATANTE = {"nome_completo": "Maria Teste da Silva", "nacionalidade": "brasileira", "estado_civil": "casada",
               "profissao": "professora", "rg": "12.345.678-9", "cpf": "529.982.247-25",
               "endereco_com_cep": "Rua Fictícia, 100, Taubaté/SP, CEP 12000-000", "email": "maria@exemplo.com",
               "valor_divida": 25000, "forma_pagamento": "parcelado", "parcelas": 10,
               "como_pagar": "PIX na chave CNPJ do escritório"}


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "a.db"))
    base = {"ZAPSIGN_API_TOKEN": "tk", "ADVOGADO_CPF": "000.000.000-00", "ADVOGADO_WHATSAPP": "5512900000000",
            "URL_PUBLICA": "https://robo.exemplo", "WEBHOOK_SECRET": "x"}
    for k, v in {**base, **env}.items():
        monkeypatch.setenv(k, str(v))
    config.settings.cache_clear(); db._conn = None


def _mocks(monkeypatch):
    log = {"cliente": [], "advogado": [], "docs": []}

    async def criar(nome, pdf, sigs, ext):
        log["docs"].append((nome, sigs, pdf[:4]))
        n = len(log["docs"])
        return {"token": f"d{n}", "signers": [{"name": s["name"], "sign_url": f"https://zap/sign/{n}-{i}"}
                                               for i, s in enumerate(sigs)]}

    async def texto(cid, t, sid=None): log["cliente"].append(t); return {}
    async def numero(n, t): log["advogado"].append(t); return {}
    async def contato(cid): return {"data": {"number": "5512999990000"}}
    monkeypatch.setattr(zapsign, "criar_documento", criar)
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    monkeypatch.setattr(digisac, "get_contato", contato)
    return log


def _form(**mud):
    f = {k: str(CONTRATANTE.get(k, "")) for k, _ in assinatura.CAMPOS}
    f.update(banco="Banco Fictício S.A.", valor_divida="25.000,00", forma_pagamento="parcelado", parcelas="10",
             vencimento="2099-01-10", como_pagar="PIX na chave CNPJ do escritório")
    f.update(mud)
    return "&".join(f"{k}={v}" for k, v in f.items()).encode()


def test_versao_final_sem_aviso_de_minuta_e_com_vencimento(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    blocos = documentos.contrato(CONTRATANTE, "Banco X", 25000, vencimento="10/01/2099", final=True)
    textos = " ".join(b.texto for b in blocos)
    assert "MINUTA" not in textos and "entrada, com vencimento em 10/01/2099" in textos
    assert "vencimento da primeira em 10/02/2099 e o da última em 10/06/2099" in textos
    assert not documentos.pendentes(blocos)
    assert documentos.pendentes(documentos.contrato(CONTRATANTE, "Banco X", 25000))  # minuta: sem vencimento
    assert "MINUTA" not in " ".join(b.texto for b in documentos.procuracao(CONTRATANTE, "Banco X", final=True))
    for minuta in (documentos.contrato(CONTRATANTE, "Banco X", 25000), documentos.procuracao(CONTRATANTE, "Banco X"),
                   documentos.procuracao(CONTRATANTE, "Banco X", tipo="extrajudicial")):
        assert "MINUTA" not in " ".join(b.texto for b in minuta) and all(b.tipo != "aviso" for b in minuta)


def test_abrir_o_link_nao_envia_nada_e_aprovar_envia(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import main
    db.salvar_lead("c1", {"contratante": CONTRATANTE, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("c1")
    token = assinatura.criar_aprovacao("c1")
    c = TestClient(main.app)
    r = c.get(f"/aprovar/{token}")
    assert r.status_code == 200 and "Maria Teste da Silva" in r.text and log["docs"] == []
    r = c.post(f"/aprovar/{token}", content=_form(),
               headers={"content-type": "application/x-www-form-urlencoded"})
    assert "Enviado para assinatura" in r.text
    # contrato e procuração são documentos separados; a procuração só o outorgante assina
    assert [d[0] for d in log["docs"]] == ["Contrato de honorários - Maria Teste da Silva",
                                           "Procuração - Maria Teste da Silva"]
    assert [x["name"] for x in log["docs"][1][1]] == ["Maria Teste da Silva"]
    assert log["docs"][0][1][0]["phone_number"] == "12999990000" and log["docs"][0][2] == b"%PDF"
    assert "Contrato: https://zap/sign/1-0" in log["cliente"][0] and "Procuração: https://zap/sign/2-0" in log["cliente"][0]
    assert "Prontinho, Maria" in log["cliente"][0]
    sigs = log["docs"][0][1]
    assert [x["name"] for x in sigs] == ["Maria Teste da Silva", "Rodrigo Zveibel Gonçalves"]  # o advogado assina
    assert "phone_number" not in sigs[1] and not sigs[1]["send_automatic_email"]
    aviso = next(t for t in log["advogado"] if "Assine o contrato de Maria Teste da Silva" in t)
    assert "https://zap/sign/1-1" in aviso and "https://zap/sign/1-0" not in aviso  # o link dele, não o do cliente
    r = c.post(f"/aprovar/{token}", content=_form(), headers={"content-type": "application/x-www-form-urlencoded"})
    assert "Já enviado" in r.text and len(log["docs"]) == 2  # clique duplo não manda de novo


def test_dados_invalidos_voltam_com_erro_sem_enviar(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("c2", {"contratante": CONTRATANTE}, None, None)
    token = assinatura.criar_aprovacao("c2")
    f = assinatura.ler_formulario(_form(cpf="123", vencimento="2000-01-01", banco=""))
    r = asyncio.run(assinatura.aprovar(token, f))
    assert "CPF inválido" in r["erros"] and any("vencimento" in e for e in r["erros"])
    assert any("Parte contrária" in e for e in r["erros"]) and log["docs"] == []
    assert json.loads(db.kv_get(f"aprov:{token}"))["status"] == "pendente"


def test_link_novo_substitui_o_anterior(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    t1 = assinatura.criar_aprovacao("c3")
    t2 = assinatura.criar_aprovacao("c3")
    assert "Link substituído" in assinatura.pagina_aprovacao(t1)
    assert "Aprovar contrato" in assinatura.pagina_aprovacao(t2)


def test_assinou_avisa_advogado_e_cliente(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("c4", {"contratante": CONTRATANTE}, None, None)
    db.get_conversa("c4")
    token = assinatura.criar_aprovacao("c4")
    assert asyncio.run(assinatura.aprovar(token, assinatura.ler_formulario(_form())))["ok"]
    estados = {"Maria Teste da Silva": "new", "Rodrigo Zveibel Gonçalves": "new"}

    async def detalhe(tok):
        return {"status": "pending", "signers": [{"name": n, "status": s} for n, s in estados.items()]}
    monkeypatch.setattr(zapsign, "detalhe", detalhe)
    assert asyncio.run(assinatura.verificar_assinaturas()) == 0
    estados["Maria Teste da Silva"] = "signed"  # o cliente assinou; o advogado ainda não
    assert asyncio.run(assinatura.verificar_assinaturas()) == 1
    assert any("CONTRATO ASSINADO" in t and "entrada + 5x" in t and "R$ 2.470,00" in t
               and "Falta a sua assinatura: https://zap/sign/1-1" in t for t in log["advogado"])
    assert "Recebemos a sua assinatura, Maria" in log["cliente"][-1]
    assert "- Foto do RG ou da CNH" in log["cliente"][-1]  # documentos só agora, depois da assinatura
    assert "citação" not in log["cliente"][-1]  # revisional: sem processo contra o cliente
    assert asyncio.run(assinatura.verificar_assinaturas()) == 0  # não avisa duas vezes


def test_fechamento_manda_link_de_aprovacao_ao_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import agent

    async def nada(*a, **k): return {}
    monkeypatch.setattr(digisac, "transferir_ticket", nada)
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", nada)
    db.salvar_lead("c5", {"valor_divida_atual": 25000, "proposta": {}}, None, None)
    ctx = agent.Contexto(contact_id="c5")
    args = {k: v for k, v in CONTRATANTE.items() if k != "nacionalidade"} | {"banco": "Banco X", "telefone": None,
                                                                             "documentos_recebidos": False}
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_fechamento", args)))
    assert r["ok"] and "link para assinar" in r["instrucao"]
    assert any("https://robo.exemplo/aprovar/" in t for t in log["advogado"])


# ------------------------------------------------------------------ contratante com representante
TITULAR = {"nome_completo": "Marcos Titular Fictício", "cpf": "529.982.247-25",
           "endereco_com_cep": "Rua Fictícia, 100, Taubaté/SP, CEP 12000-000", "valor_divida": 25000,
           "forma_pagamento": "avista", "como_pagar": "PIX na chave CNPJ do escritório"}
REP = {"tipo": "curador", "nome_completo": "Pedro Curador Fictício", "cpf": "111.444.777-35", "rg": "11.111.111-1",
       "estado_civil": "casado", "profissao": "comerciante", "email": "pedro@exemplo.com",
       "endereco_com_cep": "Rua Fictícia, 200, Taubaté/SP, CEP 12000-000",
       "documento": "termo de curatela do processo nº 0000001-00.2020.8.26.0625"}


def test_contrato_e_procuracao_com_curador(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    c = TITULAR | {"representante": REP}
    contrato = documentos.contrato(c, "Banco X", 25000, vencimento="10/01/2099", final=True)
    txt = " ".join(b.texto for b in contrato)
    assert ("**MARCOS TITULAR FICTÍCIO**, brasileiro(a), inscrito(a) no CPF sob o nº 529.982.247-25, residente e "
            "domiciliado(a) em Rua Fictícia, 100") in txt  # do titular, RG/estado civil/profissão/e-mail são opcionais
    assert ("neste ato representado(a) por seu(sua) curador(a), **PEDRO CURADOR FICTÍCIO**, brasileiro(a), casado, "
            "comerciante, portador(a) da cédula de identidade nº 11.111.111-1, inscrito(a) no CPF sob o nº "
            "111.444.777-35") in txt
    assert "conforme termo de curatela do processo nº 0000001-00.2020.8.26.0625." in txt
    assert "**MARCOS TITULAR FICTÍCIO**<br/>representado(a) por curador(a) PEDRO CURADOR FICTÍCIO" in txt
    assert not documentos.pendentes(contrato)
    for tipo in ("revisional", "extrajudicial"):
        proc = documentos.procuracao(c, "Banco X", final=True, tipo=tipo)
        ptxt = " ".join(b.texto for b in proc)
        assert "representado(a) por seu(sua) curador(a)" in ptxt and not documentos.pendentes(proc)
    assert "HIPOSSUFICIÊNCIA" not in " ".join(b.texto for b in documentos.procuracao(c, "X"))
    assert "na qualidade de curador(a) do DECLARANTE" in " ".join(b.texto for b in
                                                                 documentos.declaracao_hipossuficiencia(c))
    sem = " ".join(b.texto for b in documentos.contrato(TITULAR, "Banco X", 25000, vencimento="10/01/2099"))
    assert "representado" not in sem and documentos.PREENCHER in sem  # sem representante, tudo do titular é exigido


def test_aprovacao_com_curador_quem_assina_e_o_curador(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    from app import main
    db.salvar_lead("r1", {"contratante": TITULAR | {"representante": REP}, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("r1")
    token = assinatura.criar_aprovacao("r1")
    c = TestClient(main.app)
    pagina = c.get(f"/aprovar/{token}").text
    assert "Pedro Curador Fictício" in pagina and "value='curador' selected" in pagina
    v = assinatura.valores_iniciais("r1")
    form = {k: str(v.get(k) or "") for k in v} | {"vencimento": "2099-01-10"}
    corpo = "&".join(f"{k}={val}" for k, val in form.items()).encode()
    falta = asyncio.run(assinatura.aprovar(token, assinatura.ler_formulario(corpo.replace(b"rep_cpf=111.444.777-35",
                                                                                          b"rep_cpf="))))
    assert "Preencha (representante): CPF" in falta["erros"] and log["docs"] == []
    r = c.post(f"/aprovar/{token}", content=corpo, headers={"content-type": "application/x-www-form-urlencoded"})
    assert "Enviado para assinatura" in r.text
    nome_doc, sigs, _ = log["docs"][0]
    assert nome_doc == "Contrato de honorários - Marcos Titular Fictício"
    assert sigs[0]["name"] == "Pedro Curador Fictício" and sigs[0]["email"] == "pedro@exemplo.com"
    assert sigs[1]["name"] == "Rodrigo Zveibel Gonçalves"
    assert log["docs"][1][0] == "Procuração - Marcos Titular Fictício"
    assert [x["name"] for x in log["docs"][1][1]] == ["Pedro Curador Fictício"]  # só o outorgante (representante)
    assert "Prontinho, Pedro" in log["cliente"][0]
    rep = db.get_lead("r1")["contratante"]["representante"]
    assert rep["tipo"] == "curador" and rep["documento"].startswith("termo de curatela")
    assert json.loads(db.kv_get(f"aprov:{token}"))["signatario"] == "Pedro Curador Fictício"


def test_extrajudicial_tambem_leva_procuracao_ao_zapsign(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("e1", {"contratante": CONTRATANTE, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("e1")
    token = assinatura.criar_aprovacao("e1")
    r = asyncio.run(assinatura.aprovar(token, assinatura.ler_formulario(_form(tipo_servico="extrajudicial"))))
    assert r.get("ok") and log["docs"][1][0] == "Procuração - Maria Teste da Silva"
    assert len(log["docs"][1][1]) == 1 and "Procuração: " in log["cliente"][0]


def test_sem_plano_de_api_vai_o_pdf_final_ao_advogado_e_o_link_a_mao(monkeypatch, tmp_path):
    import io
    from pypdf import PdfReader
    from app import comandos
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    arquivos = []

    async def sem_plano(*a): raise zapsign.SemPlanoAPI("HTTP 402")
    async def arquivo(n, dados, mime, nome, legenda=""): arquivos.append((n, nome, dados)); return {}
    monkeypatch.setattr(zapsign, "criar_documento", sem_plano)
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", arquivo)
    db.salvar_lead("m1", {"contratante": CONTRATANTE, "banco": "Banco Fictício S.A.", "tipo_servico": "extrajudicial"},
                   None, None)
    db.get_conversa("m1")
    # "Dani, pode mandar pra Maria": aprova pelo WhatsApp com os dados da página
    r = asyncio.run(comandos._aprovar({"contact_id": "m1", "primeiro_vencimento": "10/01/2099"}))
    assert not r["ok"] and "Plano de API" in r["erro"]
    (n, nome, pdf), (_, nome_p, pdf_p) = arquivos  # documentos separados
    assert n == "5512900000000" and (nome, nome_p) == ("contrato-maria.pdf", "procuracao-maria.pdf")
    txt = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).split())
    assert "CONTRATO DE PRESTAÇÃO" in txt and "PROCURAÇÃO" not in txt and "MINUTA" not in txt
    assert "entrada, com vencimento em 10/01/2099" in txt  # a data dada na ordem
    assert "PROCURAÇÃO" in PdfReader(io.BytesIO(pdf_p)).pages[0].extract_text()
    aviso = next(t for t in log["advogado"] if "Contrato de Maria Teste da Silva pronto para assinar" in t)
    assert "signatário só Maria Teste da Silva" in aviso and "Dani, manda estes links pro Maria" in aviso
    assert log["cliente"] == [] and assinatura.situacao("m1") == "pendente"  # nada foi ao cliente
    # o advogado sobe no ZapSign e manda o link: a Dani entrega ao cliente
    assert not asyncio.run(comandos._enviar_link({"contact_id": "m1", "link": "zapsign.com/x"}))["ok"]
    r = asyncio.run(comandos._enviar_link({"contact_id": "m1", "link": "https://app.zapsign.com.br/verificar/abc "
                                                                       "https://app.zapsign.com.br/verificar/def"}))
    assert r["ok"] and "Contrato: https://app.zapsign.com.br/verificar/abc" in log["cliente"][0]
    assert "Procuração: https://app.zapsign.com.br/verificar/def" in log["cliente"][0]
    assert log["cliente"][0].startswith("Prontinho, Maria!") and assinatura.situacao("m1") == "enviado_manual"
    assert "já foi enviado" in asyncio.run(comandos._aprovar({"contact_id": "m1"}))["erro"]


def test_aprovar_pelo_whatsapp_com_plano_envia(monkeypatch, tmp_path):
    from app import comandos
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("w1", {"contratante": CONTRATANTE, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("w1")
    assert not asyncio.run(comandos._aprovar({"contact_id": "sem-contrato"}))["ok"]
    r = asyncio.run(comandos._aprovar({"contact_id": "w1", "primeiro_vencimento": "10/01/2099"}))
    assert r["ok"] and len(log["docs"]) == 2 and "Prontinho, Maria" in log["cliente"][0]
    assert assinatura.situacao("w1") == "enviado"


def test_procuracao_falhou_desfaz_o_contrato(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    apagados = []
    criar_ok = zapsign.criar_documento

    async def criar(nome, pdf, sigs, ext):
        if nome.startswith("Procuração"):
            raise RuntimeError("ZapSign recusou o documento (HTTP 500)")
        return await criar_ok(nome, pdf, sigs, ext)

    async def apagar(tok): apagados.append(tok); return True
    monkeypatch.setattr(zapsign, "criar_documento", criar)
    monkeypatch.setattr(zapsign, "apagar", apagar)
    db.salvar_lead("f1", {"contratante": CONTRATANTE, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("f1")
    token = assinatura.criar_aprovacao("f1")
    r = asyncio.run(assinatura.aprovar(token, assinatura.ler_formulario(_form())))
    assert r["erros"] and apagados == ["d1"] and log["cliente"] == []  # nada pela metade ao cliente
    assert assinatura.situacao("f1") == "pendente"  # pode tentar de novo


def test_teste_de_envio_cria_e_apaga(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    feito = []

    async def criar(nome, pdf, sigs, ext):
        feito.append(("criar", sigs[0].get("phone_number"), sigs[0]["send_automatic_email"]))
        return {"token": "T1", "signers": [{"name": "Teste Integracao", "sign_url": "https://app.zapsign.com.br/x"}]}

    async def apagar(tok): feito.append(("apagar", tok)); return True
    monkeypatch.setattr(zapsign, "criar_documento", criar)
    monkeypatch.setattr(zapsign, "apagar", apagar)
    r = asyncio.run(zapsign.testar_envio())
    assert r["ok"] and r["apagou"]
    assert feito == [("criar", None, False), ("apagar", "T1")]  # ninguém recebe nada

    async def sem_plano(*a): raise zapsign.SemPlanoAPI("402")
    monkeypatch.setattr(zapsign, "criar_documento", sem_plano)
    assert "Plano de API" in asyncio.run(zapsign.testar_envio())["erro"]


def test_contrato_assinado_a_mao_nao_reenvia(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    from app import main
    assinatura.criar_aprovacao("m9")
    r = TestClient(main.app).get("/contrato-assinado-a-mao", params={"secret": "x", "contact_id": "m9",
                                                                     "link": "https://app.zapsign.com.br/verificar/a"})
    assert r.json()["contrato_do_cliente"] == "assinado"
    assert "já foi enviado" in asyncio.run(assinatura.aprovar_pelo_whatsapp("m9"))["erros"][0]


def test_documentos_so_depois_da_assinatura(monkeypatch, tmp_path):
    from app import prompts
    _cfg(monkeypatch, tmp_path)
    assert any("citação" in i for i in assinatura.lista_documentos({"tipo_servico": "defesa_execucao"}))
    s = prompts.system_prompt(False, False)
    assert "NUNCA peça foto ou cópia de contrato" in s and "foto do contrato ou um print" not in s


def test_como_pagar_fica_em_aberto_ate_o_advogado_dizer(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    sem = {k: v for k, v in CONTRATANTE.items() if k != "como_pagar"}
    db.salvar_lead("c5", {"contratante": sem, "banco": "Banco Fictício S.A."}, None, None)
    db.get_conversa("c5")
    token = assinatura.criar_aprovacao("c5")
    assert "name='como_pagar'" in assinatura.pagina_aprovacao(token)
    r = asyncio.run(assinatura.aprovar_pelo_whatsapp("c5", "2099-01-10"))
    assert any("como o cliente vai pagar" in e for e in r["erros"]) and log["docs"] == []
    r = asyncio.run(assinatura.aprovar_pelo_whatsapp("c5", "2099-01-10", "Boleto bancário em 5x"))
    assert r.get("ok") and len(log["docs"]) == 2
    assert db.get_lead("c5")["contratante"]["como_pagar"] == "Boleto bancário em 5x"
