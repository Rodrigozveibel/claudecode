"""Aprovação com um toque e assinatura pelo ZapSign (ZapSign e Digisac simulados)."""
import asyncio
import json

from fastapi.testclient import TestClient

from app import assinatura, config, db, digisac, documentos, zapsign

CONTRATANTE = {"nome_completo": "Maria Teste da Silva", "nacionalidade": "brasileira", "estado_civil": "casada",
               "profissao": "professora", "rg": "12.345.678-9", "cpf": "529.982.247-25",
               "endereco_com_cep": "Rua Fictícia, 100, Taubaté/SP, CEP 12000-000", "email": "maria@exemplo.com",
               "valor_divida": 25000, "forma_pagamento": "parcelado", "parcelas": 10}


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "a.db"))
    base = {"ZAPSIGN_API_TOKEN": "tk", "ADVOGADO_CPF": "000.000.000-00", "ADVOGADO_WHATSAPP": "5512900000000",
            "URL_PUBLICA": "https://robo.exemplo", "WEBHOOK_SECRET": "x"}
    for k, v in {**base, **env}.items():
        monkeypatch.setenv(k, str(v))
    config.settings.cache_clear(); db._conn = None


def _mocks(monkeypatch):
    log = {"cliente": [], "advogado": [], "docs": [], "anexos": []}

    async def criar(nome, pdf, sigs, ext):
        log["docs"].append((nome, sigs, pdf[:4]))
        return {"token": f"d{len(log['docs'])}", "signers": [{"name": sigs[0]["name"],
                                                              "sign_url": f"https://zap/sign/{len(log['docs'])}"}]}

    async def anexar(tok, nome, pdf):
        log["anexos"].append(nome); return True

    async def texto(cid, t, sid=None): log["cliente"].append(t); return {}
    async def numero(n, t): log["advogado"].append(t); return {}
    async def contato(cid): return {"data": {"number": "5512999990000"}}
    monkeypatch.setattr(zapsign, "criar_documento", criar)
    monkeypatch.setattr(zapsign, "anexar", anexar)
    monkeypatch.setattr(digisac, "enviar_texto", texto)
    monkeypatch.setattr(digisac, "enviar_texto_numero", numero)
    monkeypatch.setattr(digisac, "get_contato", contato)
    return log


def _form(**mud):
    f = {k: str(CONTRATANTE.get(k, "")) for k, _ in assinatura.CAMPOS}
    f.update(banco="Banco Fictício S.A.", valor_divida="25.000,00", forma_pagamento="parcelado", parcelas="10",
             vencimento="2099-01-10")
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
    assert len(log["docs"]) == 1 and log["anexos"] == ["Procuração - Maria Teste da Silva"]
    assert log["docs"][0][1][0]["phone_number"] == "12999990000" and log["docs"][0][2] == b"%PDF"
    assert "https://zap/sign/1" in log["cliente"][0] and "Prontinho, Maria" in log["cliente"][0]
    r = c.post(f"/aprovar/{token}", content=_form(), headers={"content-type": "application/x-www-form-urlencoded"})
    assert "Já enviado" in r.text and len(log["docs"]) == 1  # clique duplo não manda de novo


def test_dados_invalidos_voltam_com_erro_sem_enviar(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    log = _mocks(monkeypatch)
    db.salvar_lead("c2", {"contratante": CONTRATANTE}, None, None)
    token = assinatura.criar_aprovacao("c2")
    f = assinatura.ler_formulario(_form(cpf="123", vencimento="2000-01-01", banco=""))
    r = asyncio.run(assinatura.aprovar(token, f))
    assert "CPF inválido" in r["erros"] and any("vencimento" in e for e in r["erros"])
    assert any("Banco" in e for e in r["erros"]) and log["docs"] == []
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
    estados = {"d1": "pending"}

    async def detalhe(tok): return {"status": estados[tok]}
    monkeypatch.setattr(zapsign, "detalhe", detalhe)
    assert asyncio.run(assinatura.verificar_assinaturas()) == 0
    estados["d1"] = "signed"
    assert asyncio.run(assinatura.verificar_assinaturas()) == 1
    assert any("CONTRATO ASSINADO" in t and "entrada + 5x" in t and "R$ 2.470,00" in t for t in log["advogado"])
    assert "Recebemos a sua assinatura, Maria" in log["cliente"][-1]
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
