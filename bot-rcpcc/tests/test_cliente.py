"""Modo cliente/parceiro e consulta de andamento."""
import asyncio
import time

import pytest


def _cnj_valido(seq="1234567", ano="2023", j="8", tr="26", origem="0577") -> str:
    resto = int(seq + ano + j + tr + origem + "00") % 97
    return f"{seq}-{98 - resto:02d}.{ano}.{j}.{tr}.{origem}"


def test_numero_cnj_confere_digito_e_tribunal():
    from app import processos
    n = _cnj_valido()
    errado = n[:8] + str((int(n[8]) + 1) % 10) + n[9:]
    assert processos.numeros_cnj(f"proc {n} e {errado} e tel 11900000001") == [n.replace("-", "").replace(".", "")]
    so = processos.numeros_cnj(n)[0]
    assert processos.formatar(so) == n
    assert processos.alias_tribunal(so) == "tjsp"
    assert processos.alias_tribunal(processos.numeros_cnj(_cnj_valido(j="8", tr="07"))[0]) == "tjdft"
    assert processos.alias_tribunal(processos.numeros_cnj(_cnj_valido(j="4", tr="03"))[0]) == "trf3"
    assert processos.alias_tribunal(processos.numeros_cnj(_cnj_valido(j="5", tr="15"))[0]) == "trt15"


def test_so_linhas_de_andamento_saem_da_observacao():
    from app import processos
    obs = "Cliente desde 2022, paga com atraso\nAndamento: notificação ao Itaú protocolada em 10/11\n" \
          "andamento - aguardando resposta do banco\nNÃO comentar honorários"
    assert processos.andamento_da_equipe(obs) == ["notificação ao Itaú protocolada em 10/11",
                                                  "aguardando resposta do banco"]


def test_resumo_datajud_ordena_e_formata():
    from app import processos
    n = processos.numeros_cnj(_cnj_valido())[0]
    hits = [{"_source": {"classe": {"nome": "Procedimento Comum Cível"}, "orgaoJulgador": {"nome": "1ª Vara"},
                         "grau": "G1", "movimentos": [
                             {"nome": "Distribuição", "dataHora": "2023-01-10T10:00:00.000Z"},
                             {"nome": "Conclusão", "dataHora": "2024-05-02T09:00:00.000Z",
                              "complementosTabelados": [{"descricao": "para decisão"}]}]}}]
    r = processos._resumir(hits, n, "tjsp")
    assert r["ultimas_movimentacoes"][0] == {"data": "02/05/2024", "movimento": "Conclusão",
                                             "detalhe": "para decisão"}
    assert r["tribunal"] == "TJSP" and r["classe"] == "Procedimento Comum Cível"


def test_observacao_conta_como_contato_conhecido():
    from app.main import _contato_conhecido
    assert _contato_conhecido({"note": "Andamento: aguardando banco"})
    assert not _contato_conhecido({"note": "   "})


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "cli.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    monkeypatch.setenv("CONTATO_CONHECIDO_MODO", "acolher")
    from app import config, db, digisac, agent, main
    config.settings.cache_clear(); db._conn = None
    contatos, chamadas, enviados = {}, [], []

    async def get_contato(cid):
        return contatos.get(cid, {})

    async def enviar_texto(cid, texto, service_id=None):
        enviados.append((cid, texto))

    async def responder(ctx, historico, conteudo):
        chamadas.append((ctx.contact_id, conteudo))
        if any("transfere" in (b.get("text") or "") for b in conteudo):
            ctx.status_novo = "humano"
        return "Oi! Em que posso ajudar?", historico + [{"role": "user", "content": conteudo}]

    async def montar(msgs):
        return [{"type": "text", "text": "[recebido]"}] + [{"type": "text", "text": m["text"]} for m in msgs], False

    monkeypatch.setattr(digisac, "get_contato", get_contato)
    monkeypatch.setattr(digisac, "enviar_texto", enviar_texto)
    monkeypatch.setattr(agent, "responder", responder)
    monkeypatch.setattr(main, "_montar_conteudo", montar)
    dormir = asyncio.sleep
    monkeypatch.setattr(main.asyncio, "sleep", lambda *_: dormir(0))
    yield db, main, contatos, chamadas, enviados
    config.settings.cache_clear(); db._conn = None


def _textos(conteudo):
    return " ".join(b.get("text") or "" for b in conteudo)


def test_cliente_conhecido_e_acolhido_sem_funil(ambiente):
    db, main, contatos, chamadas, enviados = ambiente
    contatos["cli1"] = {"name": "Paulo Parceiro", "internalName": "Paulo - escritório parceiro",
                        "data": {"number": "5511999990000"}, "note": "Andamento: aguardando banco"}
    db.get_conversa("cli1"); db.salvar_conversa("cli1", fluxo="geral", origem="outro")
    asyncio.run(main._atender("cli1", [{"text": "Oi, alguma novidade do meu caso?"}]))
    texto = _textos(chamadas[-1][1])
    assert "CONTATO JÁ CONHECIDO" in texto and "consultar_andamento" in texto
    assert db.get_conversa("cli1")["status"] == "cliente"
    assert db.get_lead("cli1")["_perfil"] == "cliente"
    assert enviados  # a Dani respondeu


def test_lead_novo_nao_vira_cliente(ambiente):
    db, main, contatos, chamadas, _ = ambiente
    contatos["lead1"] = {"name": "Maria", "data": {"number": "5512988887777"}}
    db.get_conversa("lead1"); db.salvar_conversa("lead1", fluxo="rcpcc", origem="anuncio")
    asyncio.run(main._atender("lead1", [{"text": "Quero revisar meu contrato"}]))
    assert "CONTATO JÁ CONHECIDO" not in _textos(chamadas[-1][1])
    assert db.get_conversa("lead1")["status"] == "triagem"


def test_cliente_volta_depois_da_pausa_mas_lead_assumido_nao(ambiente):
    db, main, contatos, chamadas, enviados = ambiente
    contatos["cli2"] = {"name": "Ana", "isMyContact": True, "data": {"number": "5512977776666"}}
    db.get_conversa("cli2"); db.salvar_conversa("cli2", fluxo="geral", origem="outro")
    # Dani acolhe e transfere: fica calada durante a pausa (não responde ao "obrigado")
    asyncio.run(main._atender("cli2", [{"text": "preciso falar com o Dr, transfere por favor"}]))
    conv = db.get_conversa("cli2")
    assert conv["status"] == "humano" and conv["pausado_ate"] > time.time() + 20 * 3600
    n = len(chamadas)
    asyncio.run(main._atender("cli2", [{"text": "obrigada!"}]))
    assert len(chamadas) == n
    # dias depois, a cliente escreve de novo: a Dani acolhe outra vez
    db.salvar_conversa("cli2", pausado_ate=time.time() - 1)
    asyncio.run(main._atender("cli2", [{"text": "oi, tudo bem? mandei um documento"}]))
    assert len(chamadas) == n + 1 and db.get_conversa("cli2")["status"] == "cliente"
    # lead comum que a equipe assumiu continua fora, mesmo depois da pausa
    contatos["lead2"] = {"name": "João", "data": {"number": "5512966665555"}}
    db.get_conversa("lead2"); db.salvar_conversa("lead2", status="humano", pausado_ate=time.time() - 1)
    asyncio.run(main._atender("lead2", [{"text": "oi"}]))
    assert len(chamadas) == n + 1


def test_status_conhecido_antigo_passa_a_ser_acolhido(ambiente):
    db, main, contatos, chamadas, _ = ambiente
    contatos["cli3"] = {"name": "Bruno", "internalName": "Bruno filho da Sandra", "data": {"number": "5512955554444"}}
    db.get_conversa("cli3"); db.salvar_conversa("cli3", status="conhecido", fluxo="geral", origem="outro")
    asyncio.run(main._atender("cli3", [{"text": "bom dia"}]))
    assert chamadas and db.get_conversa("cli3")["status"] == "cliente"


def test_aviso_ao_advogado_identifica_cliente(ambiente, monkeypatch):
    db, main, contatos, _, _ = ambiente
    from app import agent, digisac
    avisos = []

    async def enviar_num(numero, texto):
        avisos.append(texto)

    monkeypatch.setattr(digisac, "enviar_texto_numero", enviar_num)
    monkeypatch.setattr(agent, "settings", lambda: type("S", (), {"advogado_whatsapp": "5511900000001"})())
    db.salvar_lead("cli4", {"_perfil": "cliente"}, None, None)
    ctx = agent.Contexto(contact_id="cli4", telefone="5512944443333", nome="Carla Souza")
    asyncio.run(agent._avisar_advogado(ctx, "Transferência para humano", "cliente atual\nquer novidade"))
    assert "Cliente/parceiro: Carla Souza" in avisos[0] and "Score" not in avisos[0]


def test_ferramenta_andamento_sem_dados_manda_transferir(monkeypatch):
    import json
    from app import agent, digisac, processos

    async def contato(cid):
        return {"note": "Cliente antigo. Processo " + _cnj_valido()}

    async def fora(n):
        return {"numero": processos.formatar(n), "erro": "consulta ao tribunal indisponível agora"}

    monkeypatch.setattr(digisac, "get_contato", contato)
    monkeypatch.setattr(processos, "consultar_datajud", fora)
    r = json.loads(asyncio.run(agent.executar_tool(agent.Contexto(contact_id="z"), "consultar_andamento", {})))
    assert r["encontrado"] is False and "transferir_humano" in r["instrucao"]
    assert "Cliente antigo" not in json.dumps(r, ensure_ascii=False)  # anotação interna nunca vaza


def test_cliente_rotulado_pela_equipe_volta_a_ser_acolhido(ambiente):
    db, main, contatos, chamadas, _ = ambiente
    # Eduardo: equipe atendeu antes desta versão e deu nome interno -> Dani acolhe depois da pausa
    contatos["cli5"] = {"name": "Bruno", "internalName": "Bruno - Filho da Sandra", "data": {"number": "551291"}}
    db.get_conversa("cli5"); db.salvar_conversa("cli5", status="humano", fluxo="geral", pausado_ate=time.time() - 1)
    asyncio.run(main._atender("cli5", [{"text": "bom dia, Dani"}]))
    assert chamadas and "CONTATO JÁ CONHECIDO" in _textos(chamadas[-1][1])
    assert db.get_conversa("cli5")["status"] == "cliente" and db.get_lead("cli5")["_perfil"] == "cliente"
    # só salvo na agenda (pode ser lead em negociação com a equipe): continua fora
    n = len(chamadas)
    contatos["lead3"] = {"name": "Mario", "isMyContact": True, "data": {"number": "551292"}}
    db.get_conversa("lead3"); db.salvar_conversa("lead3", status="humano", fluxo="geral", pausado_ate=time.time() - 1)
    asyncio.run(main._atender("lead3", [{"text": "oi"}]))
    assert len(chamadas) == n


def test_datajud_fora_do_ar_nao_trava_a_dani(monkeypatch):
    import httpx
    from app import processos
    chamadas = []

    class Cliente:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, *a, **k):
            chamadas.append(1)
            raise httpx.ReadTimeout("lento")

    dormir = asyncio.sleep
    monkeypatch.setattr(processos.httpx, "AsyncClient", Cliente)
    monkeypatch.setattr(processos.asyncio, "sleep", lambda *_: dormir(0))
    monkeypatch.setattr(processos, "_fora_ate", 0.0)
    n = processos.numeros_cnj(_cnj_valido(seq="7654321"))[0]
    assert "erro" in asyncio.run(processos.consultar_datajud(n))
    assert len(chamadas) == 2  # uma nova tentativa
    assert "erro" in asyncio.run(processos.consultar_datajud(n))
    assert len(chamadas) == 2  # pausa de 15 min: nem tenta de novo


# ---------- cadastro de clientes (nomes fictícios: a lista real nunca entra no repositório)
CADASTRO_FAKE = {
    "pessoas_juridicas": ["Padaria Estrela Dourada Ltda", "Taubaté Ferragens Ltda", "Zorbex Engenharia Ltda",
                          "Grupo Alfa (Restaurante Beira Rio / Bar do Porto)"],
    "pessoas_fisicas": ["Joana Ribeiro de Albuquerque Prado", "Carlos Eduardo Menezes", "Carlos Eduardo Pires",
                        "Tiago (Oficina do Tiago)"],
}


def _cad():
    from app import clientes
    return clientes.montar_cadastro(CADASTRO_FAKE["pessoas_juridicas"], CADASTRO_FAKE["pessoas_fisicas"])


def test_reconhece_cliente_pelo_nome_sem_falso_positivo():
    from app import clientes
    cad = _cad()
    r = lambda n: clientes.reconhecer(n, cad)
    assert r("Joana Prado")["forca"] == "forte"                 # nome + último sobrenome
    assert r("Dra. Joana Albuquerque Prado 🌸")["forca"] == "forte"
    assert r("Joana Ribeiro")["forca"] == "fraca"               # sobrenome do meio: confirma na conversa
    assert r("Carlos Eduardo")["forca"] == "fraca"              # dois clientes com esse nome
    assert r("Joana") is None and r("Maria Prado") is None      # primeiro nome sozinho ou primeiro nome diferente
    assert r("Padaria Estrela Dourada")["forca"] == "forte"
    assert r("Estrela Dourada")["forca"] == "forte"
    assert r("Silva Ferragens Taubaté")["forca"] == "fraca"     # só palavras genéricas/cidade em comum
    assert r("Zorbex")["forca"] == "fraca"                      # uma palavra: pode ser sobrenome, confirma
    assert r("Bar do Porto")["forca"] == "forte" and r("Oficina do Tiago")["forca"] == "forte"
    assert all(r(c["principal"]) for c in cad if c["principal"] != "Tiago")


def test_contato_do_cadastro_e_acolhido_e_parecido_gera_confirmacao(ambiente):
    db, main, contatos, chamadas, _ = ambiente
    from app import clientes
    clientes.salvar(_cad())
    contatos["k1"] = {"name": "Joana Prado", "data": {"number": "551281"}}
    db.get_conversa("k1"); db.salvar_conversa("k1", fluxo="geral", origem="outro")
    asyncio.run(main._atender("k1", [{"text": "oi"}]))
    assert "CONTATO JÁ CONHECIDO" in _textos(chamadas[-1][1]) and db.get_conversa("k1")["status"] == "cliente"
    contatos["k2"] = {"name": "Carlos Eduardo", "data": {"number": "551282"}}
    db.get_conversa("k2"); db.salvar_conversa("k2", fluxo="geral", origem="outro")
    asyncio.run(main._atender("k2", [{"text": "oi"}]))
    texto = _textos(chamadas[-1][1])
    assert "parece com o de cliente" in texto and "verificar_cliente" in texto
    assert db.get_conversa("k2")["status"] == "triagem"


def test_ferramenta_verificar_cliente(ambiente):
    import json
    db, main, *_ = ambiente
    from app import agent, clientes
    clientes.salvar(_cad())
    ctx = agent.Contexto(contact_id="k3")
    r = json.loads(asyncio.run(agent.executar_tool(ctx, "verificar_cliente", {"nome": "Joana Albuquerque Prado"})))
    assert r["cliente"] is True and ctx.status_novo == "cliente"
    assert db.get_lead("k3")["_perfil"] == "cliente"
    r = json.loads(asyncio.run(agent.executar_tool(agent.Contexto(contact_id="k4"), "verificar_cliente",
                                                   {"nome": "Fulano de Tal"})))
    assert r["cliente"] is False and "pode estar incompleto" in r["instrucao"]


# ---------- planilha do Astrea: telefone e processos (fictícios)
def test_chave_de_telefone_ignora_55_e_nono_digito():
    from app.clientes import chave_telefone
    assert chave_telefone("5512991234567") == chave_telefone("(12) 99123-4567") == chave_telefone("12 9123-4567")
    assert chave_telefone("5512991234567") != chave_telefone("5511991234567")   # DDD diferente
    assert chave_telefone("123") is None


def test_cliente_reconhecido_pelo_telefone_e_processos_presos_ao_numero(ambiente, monkeypatch):
    db, main, contatos, chamadas, _ = ambiente
    from app import clientes, processos
    proc = _cnj_valido(seq="2223334")
    cad = clientes.montar_cadastro(["Zorbex Engenharia Ltda"], ["Joana Ribeiro de Albuquerque Prado"], [
        {"nome": "Joana Ribeiro de Albuquerque Prado", "telefones": ["(12) 99123-4567"], "processos": [proc]},
        {"nome": "Cliente Novo da Planilha", "telefones": ["11 98888-7777"], "processos": []},
    ])
    clientes.salvar(cad)
    assert len(cad) == 3 and cad[1]["processos"] == processos.numeros_cnj(proc)
    # WhatsApp com apelido, mas o número é o do Astrea: reconhecida
    contatos["t1"] = {"name": "Jojo 🌻", "data": {"number": "5512991234567"}}
    db.get_conversa("t1"); db.salvar_conversa("t1", fluxo="geral", origem="outro")
    asyncio.run(main._atender("t1", [{"text": "oi"}]))
    texto = _textos(chamadas[-1][1])
    assert "telefone cadastrado no Astrea" in texto and "consultar_andamento" in texto
    consultados = []

    async def fake(n):
        consultados.append(n)
        return {"numero": processos.formatar(n), "ultimas_movimentacoes": []}

    monkeypatch.setattr(processos, "consultar_datajud", fake)
    asyncio.run(processos.andamento_do_contato(contatos["t1"]))
    assert consultados == processos.numeros_cnj(proc)
    # alguém que só DIZ o nome da cliente, de outro número, não recebe os processos dela
    consultados.clear()
    asyncio.run(processos.andamento_do_contato({"name": "Joana Prado", "data": {"number": "5521900000000"}}))
    assert consultados == []


def test_envio_so_de_fichas_mantem_nomes_do_servidor(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "f.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    from app import config, db
    config.settings.cache_clear(); db._conn = None
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/clientes?secret=x", json=CADASTRO_FAKE).json()["pessoas_fisicas"] == 4
    r = c.post("/clientes?secret=x", json={"fichas": [{"nome": "Carlos Eduardo Pires", "telefones": ["12988887777"]}]})
    assert r.json()["pessoas_fisicas"] == 4 and r.json()["com_telefone"] == 1
    assert c.get("/clientes?secret=errado").status_code == 403
    config.settings.cache_clear(); db._conn = None
