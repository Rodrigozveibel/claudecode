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
    assert nome == "proposta-joana.pdf" and "PROPOSTA DE HONORÁRIOS" in texto and "R$ 1.970,00" in texto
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
    assert "10x de R$ 197,00" in linhas["Honorários iniciais"] and "15/01/2027" in linhas["Honorários iniciais"]
    assert "Banco Pan S.A.," in linhas["O que fazemos"]
    assert "garantir resultado" in linhas["Resultado"]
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
    assert "CONTRATADO:** **R ZVEIBEL ADVOGADOS**" in contrato and "contrato social" in contrato
    assert "RODRIGO" not in contrato.upper().replace("R ZVEIBEL", "") and "CPF nº [PREENCHER]" not in contrato
    proc = " ".join(b.texto for b in documentos.procuracao(c, "Banco X", final=True))
    assert "**OUTORGADOS:** **RODRIGO ZVEIBEL GONÇALVES**" in proc and "**FULANA DE TAL**, OAB/SP 1.234" in proc
    assert "advogados integrantes da sociedade **R ZVEIBEL ADVOGADOS**" in proc and "outorgando-lhes" in proc
    config.settings.cache_clear()
