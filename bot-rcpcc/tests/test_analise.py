"""Análise de documentos: parecer só para o advogado; análise preliminar ao lead quando a Dani vende."""
import asyncio
import io
import json

from pypdf import PdfReader

from app import config, db, digisac, documentos

ANALISE = {"documentos_analisados": ["contrato de crédito pessoal (4 páginas)"], "legivel": True,
           "achados": [{"item": "Seguro prestamista", "valor": 1234.5, "onde": "cláusula 7",
                        "observacao_tecnica": "possível venda casada (Tema 972/STJ)"},
                       {"item": "Tarifa de cadastro", "valor": 800, "onde": "quadro resumo"},
                       {"item": "Capitalização diária", "valor": None, "onde": "cláusula 3"}],
           "pontos_de_atencao": ["contrato renegociado em 2024"], "teses_sugeridas": ["revisão de juros"],
           "documentos_faltantes": ["extrato de pagamentos"], "resumo_para_advogado": "Bom caso."}


def _cfg(monkeypatch, tmp_path):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "an.db"))
    monkeypatch.setenv("ADVOGADO_WHATSAPP", "5512900000000")
    config.settings.cache_clear(); db._conn = None


def _texto(pdf: bytes) -> str:
    return " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).split())


def _mocks(monkeypatch):
    log = {"advogado": [], "lead": []}

    async def adv(num, dados, mime, nome, legenda=""): log["advogado"].append((nome, dados))
    async def lead(cid, dados, mime, nome, sid=None, legenda=""): log["lead"].append((nome, dados))
    monkeypatch.setattr(digisac, "enviar_arquivo_numero", adv)
    monkeypatch.setattr(digisac, "enviar_arquivo", lead)
    return log


def _rodar(cid, divida, analise=ANALISE):
    from app import agent
    db.salvar_lead(cid, {"nome": "Joana Teste", "banco": "Banco X", "valor_divida_atual": divida,
                         "taxa_contrato_am": 6.2, "media_bacen_am": 3.1, "multiplo_da_media": 2.0,
                         "mes_referencia_bacen": "03/2024"}, None, None)
    db.get_conversa(cid); db.salvar_conversa(cid, fluxo="rcpcc")
    ctx = agent.Contexto(contact_id=cid)
    return json.loads(asyncio.run(agent.executar_tool(ctx, "registrar_analise", analise)))


def test_dani_vendendo_manda_analise_ao_lead_e_parecer_ao_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = _rodar("l1", 25_000)
    assert r["enviado_ao_lead"] and "calcular_honorarios" in r["instrucao"]
    parecer = _texto(next(d for n, d in log["advogado"] if n.startswith("parecer")))
    assert "USO INTERNO" in parecer and "Tema 972" in parecer and "extrato de pagamentos" in parecer
    analise = _texto(log["lead"][0][1])
    assert "2,0 vezes" in analise and "Seguro prestamista" in analise and "garantia de resultado" in analise
    assert "Tema 972" not in analise and "Capitalização" not in analise  # sem valor e sem nota interna
    assert "abusiv" not in analise.lower() and "ilegal" not in analise.lower()


def test_caso_acima_do_limite_parecer_so_para_o_advogado(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = _rodar("l2", 80_000)
    assert r["enviado_ao_lead"] is False and log["lead"] == []
    assert any(n.startswith("parecer") for n, _ in log["advogado"])


def test_documento_ilegivel_nao_vai_ao_lead(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    assert _rodar("l3", 25_000, ANALISE | {"legivel": False})["enviado_ao_lead"] is False and log["lead"] == []


def test_sem_nada_concreto_nao_gera_analise_para_lead():
    assert documentos.analise_para_lead({}, {"achados": [{"item": "Capitalização", "valor": None}]}) is None


def test_sem_valor_da_divida_pede_o_valor_antes(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    r = _rodar("l4", None)
    assert r["enviado_ao_lead"] is False and log["lead"] == [] and "registrar_analise de novo" in r["instrucao"]


def test_proposta_em_pdf_vai_uma_vez_e_nao_para_cliente(monkeypatch, tmp_path):
    from app import agent
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("p1", {"nome": "Joana Teste", "banco": "Banco X", "valor_divida_atual": 25_000}, None, None)
    ctx = agent.Contexto(contact_id="p1")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "calcular_honorarios", {"valor_divida": 25_000})))
    assert r["proposta_pdf_enviada"] and "NÃO repita o PDF" in r["instrucao"]
    nome, pdf = log["lead"][0]
    texto = _texto(pdf)
    assert nome == "proposta-joana.pdf" and "PROPOSTA DE HONORÁRIOS" in texto and "R$ 2.470,00" in texto
    assert "30% de entrada (R$ 741,00) + 5x de R$ 345,80" in texto and "30% sobre a economia" in texto
    assert "garantia de resultado" in texto
    asyncio.run(agent.executar_tool(ctx, "calcular_honorarios", {"valor_divida": 25_000}))
    assert len(log["lead"]) == 1  # não manda de novo na mesma hora

    db.salvar_lead("p2", {"nome": "Cliente Antigo", "_perfil": "cliente", "valor_divida_atual": 25_000}, None, None)
    asyncio.run(agent.executar_tool(agent.Contexto(contact_id="p2"), "calcular_honorarios", {"valor_divida": 25_000}))
    assert len(log["lead"]) == 1


def test_contrato_tem_resumo_visual_law_e_verdana():
    c = {"nome_completo": "Joana Teste", "forma_pagamento": "parcelado", "parcelas": 10}
    blocos = documentos.contrato(c, "Banco Pan S.A.", 25_000, "15/01/2027", final=True)
    resumo = next(b for b in blocos if b.tipo == "resumo")
    linhas = dict(resumo.linhas)
    assert resumo.texto == "ESTE CONTRATO EM 1 MINUTO" and linhas["Quem contrata"] == "Joana Teste"
    assert linhas["Quanto custa para começar"] == ("R$ 2.470,00: entrada de R$ 741,00 + 5 parcelas de R$ 345,80, "
                                                   "a entrada em 15/01/2027")
    assert "ação revisional do seu contrato com Banco Pan S.A." in linhas["Para quê"]
    assert "não são devolvidos" in linhas["Se o processo não der resultado"]
    assert linhas["Quanto custa no final"] == ("30% da economia: o total que o banco cobra menos o que você vai pagar, "
                                               "calculado no final, no acordo ou na decisão final")
    texto = " ".join(b.texto for b in blocos)
    assert "base de cálculo" not in texto and "25.000" not in texto and "valor nominal" not in texto
    assert "**1.2.** Os serviços abrangem" in texto and "**1.3.** Não estão incluídos recursos" in texto
    assert ("sobre a economia gerada ao CONTRATANTE, apurada ao final, na data do acordo ou do trânsito em julgado"
            in texto)
    assert linhas["Assinatura"] == "Eletrônica, pelo ZapSign"
    assert len(next(b for b in blocos if b.tipo == "passos").linhas) == 5
    resumos = [b.texto for b in blocos if b.tipo == "destaque"]
    assert len(resumos) == 6 and all(r.startswith("**Em resumo:**") for r in resumos)
    quadro = next(b for b in blocos if b.tipo == "tabela").linhas
    assert quadro[0] == ["Parcela", "Vencimento", "Valor"] and quadro[1] == ["Entrada", "15/01/2027", "R$ 741,00"]
    assert quadro[2] == ["1ª", "15/02/2027", "R$ 345,80"] and quadro[6] == ["5ª", "15/06/2027", "R$ 345,80"]
    assert quadro[-1] == ["Total", "", "R$ 2.470,00"]
    assert "não garante o resultado" in " ".join(b.texto for b in blocos)
    pdf = documentos.render_pdf(blocos)
    fontes = {str(f.get_object().get("/BaseFont")) for p in PdfReader(io.BytesIO(pdf)).pages
              for f in (p["/Resources"].get("/Font") or {}).values()}
    assert any(documentos.fonte()[0] in f for f in fontes)
    assert documentos.render_docx(blocos)[:2] == b"PK"


def test_contrato_em_nome_do_escritorio_e_procuracao_aos_advogados(monkeypatch):
    monkeypatch.setenv("ADVOGADOS_PROCURACAO", "Rodrigo Zveibel Gonçalves, OAB/SP 347.600; Fulana de Tal, OAB/SP 1.234")
    config.settings.cache_clear()
    c = {"nome_completo": "Joana Teste"}
    contrato = " ".join(b.texto for b in documentos.contrato(c, "Banco X", 25_000, "15/01/2027", final=True))
    assert ("CONTRATADO:** **R ZVEIBEL SOCIEDADE INDIVIDUAL DE ADVOCACIA**, pessoa jurídica de direito privado, "
            "registrada na OAB/SP sob o nº 117.209") in contrato
    assert ("Avenida Itália, nº 606, Jardim das Nações, Taubaté/SP, CEP 12030-212, neste ato representada por seu "
            "sócio **RODRIGO ZVEIBEL GONÇALVES**, brasileiro, casado, advogado inscrito na OAB/SP sob o nº "
            "347.600.") in contrato
    contratado = contrato.split("**CONTRATADO:**")[1].split("As partes")[0]
    assert "CPF" not in contratado and "[PREENCHER]" not in contratado  # CPF do sócio só com ADVOGADO_CPF
    assert "OAB/SP 117.209 — por Rodrigo Zveibel Gonçalves, OAB/SP 347.600<br/>Contratado" in contrato
    proc = " ".join(b.texto for b in documentos.procuracao(c, "Banco X", final=True))
    assert "**OUTORGADOS:** **RODRIGO ZVEIBEL GONÇALVES**" in proc and "**FULANA DE TAL**, OAB/SP 1.234" in proc
    assert "advogados integrantes da sociedade **R ZVEIBEL SOCIEDADE INDIVIDUAL DE ADVOCACIA**" in proc
    assert "outorgando-lhes" in proc
    monkeypatch.setenv("ADVOGADO_CPF", "00000000191")  # digitado sem pontos no Railway
    config.settings.cache_clear()
    contrato = " ".join(b.texto for b in documentos.contrato(c, "Banco X", 25_000, "15/01/2027", final=True))
    assert "OAB/SP sob o nº 347.600 e no CPF sob o nº 000.000.001-91." in contrato
    config.settings.cache_clear()


def test_procuracao_sempre_e_laudo_so_quando_ha_processo(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)

    async def media(*a):
        return 1.46, "11/2020"
    monkeypatch.setattr(documentos.bacen, "taxa_media_bacen", media)
    base = {"nome": "Maria", "banco": "Banco X", "modalidade": "veiculo", "mes_contratacao": "11/2020",
            "valor_financiado": 31990, "parcela": 1027, "n_parcelas": 48, "parcelas_pagas": 20,
            "contratante": {"nome_completo": "Maria Teste", "forma_pagamento": "avista"}}
    nomes = lambda lead: {n for n, _, _ in asyncio.run(documentos.gerar_pacote("t", lead, True))}  # noqa: E731
    assert {"contrato-maria.pdf", "procuracao-maria.pdf", "laudo-maria.pdf"} <= nomes(base)
    ext = nomes(base | {"tipo_servico": "extrajudicial"})
    assert {"contrato-maria.pdf", "procuracao-maria.pdf"} <= ext and not any(n.startswith("laudo") for n in ext)
    neg = " ".join(b.texto for b in documentos.procuracao({"nome_completo": "Maria"}, "Banco X S.A.", True,
                                                          "extrajudicial"))
    assert "extrajudicialmente perante **BANCO X S.A.**" in neg and "Lei Complementar nº 105/2001" in neg
    assert "negociação extrajudicial das dívidas do OUTORGANTE com **BANCO X S.A.**" in neg
    assert "ad judicia" not in neg and "gratuidade" not in neg and "HIPOSSUFICIÊNCIA" not in neg

    exe = " ".join(b.texto for b in documentos.procuracao({"nome_completo": "Maria"}, "Banco X S.A.", True,
                                                          "defesa_execucao", "1000123-45.2026.8.26.0625"))
    assert "**AÇÃO DE EXECUÇÃO** movida por **BANCO X S.A.**, processo nº 1000123-45.2026.8.26.0625." in exe
    assert "opor embargos" in exe and "1060" not in exe
    assert "HIPOSSUFICIÊNCIA" not in exe and "Código de Processo Civil" not in exe  # declaração só se ele pedir
    rev = " ".join(b.texto for b in documentos.procuracao({"nome_completo": "Maria"}, "Banco X", True))
    assert "**AÇÃO DE REVISÃO DE CONTRATO** a ser movida em desfavor de **BANCO X**." in rev and "reconvir" not in rev

    c = " ".join(b.texto for b in documentos.contrato({"nome_completo": "M", "forma_pagamento": "parcelado",
                                                       "parcelas": 10}, "Banco X", 25000, "31/01/2027", True,
                                                      "extrajudicial"))
    assert "NEGOCIAÇÃO EXTRAJUDICIAL" in c and "da primeira em 28/02/2027 e o da última em 30/06/2027" in c and "custas judiciais" not in c
    assert "1% (um por cento) ao mês" in c and "IGP-M" in c


def test_laudo_segue_o_modelo(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    lead = {"nome": "Maria", "banco": "Banco X", "modalidade": "veiculo", "valor_financiado": 31990, "parcela": 1027,
            "n_parcelas": 48, "parcelas_pagas": 20, "numero_contrato": "371696735"}
    r = documentos.calcular_laudo(lead, 1.46, "11/2020")
    blocos = documentos.pre_laudo(lead, r)
    t = " ".join((b.texto or "") + str(b.linhas or "") for b in blocos)
    assert "PARECER TÉCNICO" in t and "Contrato nº 371696735" in t and "Valor cobrado a maior (total)" in t
    assert "**a)**" in t and "**f)**" in t and "Sendo o que tinha a analisar." in t and "reparcelamento" in t
    assert sum(b.tipo == "recorte" for b in blocos) == 4
    assert "Embargante" in " ".join(b.texto for b in documentos.pre_laudo(lead, r, "defesa_execucao"))
    assert documentos.render_pdf(blocos)[:4] == b"%PDF" and documentos.render_docx(blocos)[:2] == b"PK"


def test_contrato_extrajudicial_sem_nada_de_processo():
    c = {"nome_completo": "Joana Teste", "forma_pagamento": "parcelado", "parcelas": 5}
    ext = documentos.contrato(c, "Banco X S.A.", 25_000, "15/01/2027", final=True, tipo="extrajudicial")
    txt = " ".join(b.texto + " " + str(b.linhas or "") for b in ext)
    for judicial in ("ad judicia", "sucumbência", "Judiciário", "custas processuais", "instâncias", " juízo",
                     "trânsito em julgado", "improcedência", "Comarca competente", "gratuidade", "direitos em processo"):
        assert judicial not in txt, judicial
    assert "**NEGOCIAÇÃO EXTRAJUDICIAL** da dívida do CONTRATANTE perante **BANCO X S.A.**" in txt
    assert "**1.2.** Não estão incluídos o ajuizamento de ação judicial" in txt and "base de cálculo" not in txt
    assert "apurada ao final, na data do acordo, assim entendida" in txt and "25.000" not in txt
    resumo = dict(next(b for b in ext if b.tipo == "resumo").linhas)
    assert "Se não houver acordo" in resumo and "Despesas" in resumo and "Despesas do processo" not in resumo
    assert "acréscimos da cláusula 2.5," in txt  # sem a cláusula de sucumbência, a numeração anda uma casa
    assert "outorgar procuração sempre que solicitado" in txt
    rev = " ".join(b.texto for b in documentos.contrato(c, "Banco X", 25_000, "15/01/2027", final=True))
    assert "**2.3.** Os honorários de sucumbência" in rev and "acréscimos da cláusula 2.6," in rev
    assert "*ad judicia et extra*" in rev and "gratuidade da justiça" in rev
    avista = documentos.contrato(c | {"forma_pagamento": "avista"}, "Banco X", 15_000, "15/01/2027", final=True)
    assert next(b for b in avista if b.tipo == "tabela").linhas[-1] == ["Total", "", "R$ 1.970,00"]


def test_contrato_diz_pix_na_chave_cnpj():
    c = {"nome_completo": "Joana Teste", "forma_pagamento": "parcelado", "parcelas": 5}
    for tipo in ("revisional", "extrajudicial"):
        bl = documentos.contrato(c, "Banco X", 25_000, "15/01/2027", final=True, tipo=tipo)
        txt = " ".join(b.texto for b in bl)
        assert "por PIX, na chave CNPJ nº 23.481.388/0001-95, de titularidade do CONTRATADO" in txt
        resumo = dict(next(b for b in bl if b.tipo == "resumo").linhas)
        assert resumo["Como pagar"] == documentos.PREENCHER and documentos.pendentes(bl)  # em aberto até definirem
        bl = documentos.contrato(c | {"como_pagar": "Boleto bancário."}, "Banco X", 25_000, "15/01/2027", tipo=tipo)
        assert dict(next(b for b in bl if b.tipo == "resumo").linhas)["Como pagar"] == "Boleto bancário"


def test_titulo_do_documento_em_preto():
    estilos = documentos._estilos()
    assert estilos["titulo"].textColor == "#000000" and estilos["subtitulo"].textColor == documentos.VERMELHO
    from docx import Document
    bl = documentos.contrato({"nome_completo": "Joana Teste"}, "Banco X", 25_000, "15/01/2027", final=True)
    d = Document(io.BytesIO(documentos.render_docx(bl)))
    titulo = next(p for p in d.paragraphs if p.text.startswith("CONTRATO DE PRESTAÇÃO"))
    assert all(str(r.font.color.rgb) == "000000" for r in titulo.runs if r.text.strip())
