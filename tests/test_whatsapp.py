import hashlib
import hmac
import io
import json
from datetime import date

import httpx
import pytest
from conftest import FakeClient, mensagem, texto
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from orquestrador import documento, processar
from orquestrador.anexos import Anexo, AnexoInvalido, conteudo, validar
from orquestrador.roteador import Roteamento, Tarefa
from orquestrador.whatsapp_api import ClienteWhatsApp, ConfigWhatsApp
from orquestrador.whatsapp_canal import (
    CanalWhatsApp,
    assinatura_valida,
    autorizado,
    extrair_mensagens,
    interpretar_comando,
)
from orquestrador.whatsapp_formato import (
    dividir,
    markdown_para_whatsapp,
    montar_resposta,
)

DONO = "5512991234567"
CFG = ConfigWhatsApp(
    token="tok",
    phone_number_id="PNID",
    app_secret="segredo",
    verify_token="verifica",
    numeros_autorizados=frozenset({DONO}),
)


def _payload(*mensagens, pnid="PNID"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "551200000000", "phone_number_id": pnid},
            "contacts": [{"profile": {"name": "Dono"}, "wa_id": DONO}],
            "messages": list(mensagens),
        }}]}],
    }


def _txt(corpo, mid="wamid.1", de=DONO):
    return {"from": de, "id": mid, "timestamp": "1", "type": "text", "text": {"body": corpo}}


def _doc(mid="wamid.d", caption=None, mime="application/pdf"):
    d = {"id": "MEDIA1", "mime_type": mime, "filename": "intimacao.pdf"}
    if caption:
        d["caption"] = caption
    return {"from": DONO, "id": mid, "timestamp": "1", "type": "document", "document": d}


# ───────────────────────────── anexos ─────────────────────────────


def test_anexos_viram_blocos_antes_do_texto():
    pdf = Anexo("a.pdf", "application/pdf", b"%PDF-1.4")
    img = Anexo("f.jpg", "image/jpeg; charset=x", b"\xff\xd8")
    blocos = conteudo("pergunta", [pdf, img])
    assert blocos[0]["type"] == "document" and blocos[0]["source"]["media_type"] == "application/pdf"
    assert blocos[1]["type"] == "image" and blocos[1]["source"]["media_type"] == "image/jpeg"
    assert blocos[-1] == {"type": "text", "text": "pergunta"}
    assert conteudo("só texto", []) == "só texto"


def test_anexo_invalido():
    with pytest.raises(AnexoInvalido):
        validar([Anexo("x.docx", "application/msword", b"1")])
    with pytest.raises(AnexoInvalido):
        validar([Anexo("vazio.pdf", "application/pdf", b"")])


async def test_anexo_chega_ao_roteador_e_ao_especialista():
    rt = Roteamento(frente="juridico", resumo="r", prioridade="P1", informacoes_faltantes=[],
                    exige_revisao_humana=True, justificativa="j",
                    tarefas=[Tarefa(agente="jur_operacao", etapa=1, instrucao="conte o prazo")])
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("ok")))
    pdf = Anexo("intimacao.pdf", "application/pdf", b"%PDF-1.4 teste")
    ex = await processar("conte o prazo", client=client, anexos=[pdf], hoje=date(2026, 12, 5), registrar=False)

    rota = client.messages_fake.parse_calls[0]["messages"][0]["content"]
    assert rota[0]["type"] == "document" and "intimacao.pdf (pdf)" in rota[-1]["text"]
    _, kw = client.messages_fake.stream_calls[0]
    assert kw["messages"][0]["content"][0]["type"] == "document"
    assert ex.anexos == ["intimacao.pdf (pdf)"]


# ──────────────────────────── documento ───────────────────────────


def test_docx_padrao_do_escritorio():
    md = """# Contestação

**Diagnóstico** com _itálico_ e `jur_execucao_credor` intacto.

- item um
1. primeiro

| Ação | Prazo |
|---|---|
| Protocolar | D-1 |

<details>
<summary>Anexo X</summary>

texto do anexo

</details>

Nestes termos,
pede deferimento.
Taubaté, 5 de dezembro de 2026.
"""
    doc = Document(io.BytesIO(documento.gerar(md)))
    textos = [p.text for p in doc.paragraphs]
    assert "Contestação" in textos
    assert "Anexo X" in textos and "texto do anexo" in textos
    assert any("jur_execucao_credor" in t for t in textos)
    assert not any("**" in t or "<details>" in t for t in textos)
    assert doc.tables[0].cell(1, 0).text == "Protocolar"
    centralizados = [p.text for p in doc.paragraphs if p.alignment == WD_ALIGN_PARAGRAPH.CENTER]
    assert centralizados == ["Nestes termos,", "pede deferimento.", "Taubaté, 5 de dezembro de 2026."]
    fontes = {r.font.name for p in doc.paragraphs for r in p.runs if r.text.strip() and not r.font.name == "Courier New"}
    assert fontes == {"Verdana"}


# ──────────────────────────── formatação ──────────────────────────


def test_markdown_para_whatsapp():
    md = "## Plano\n\n**Negrito** e *itálico* e [STJ](https://stj.jus.br)\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n---\n- lista"
    wa = markdown_para_whatsapp(md)
    assert "*Plano*" in wa
    assert "*Negrito* e _itálico_ e STJ (https://stj.jus.br)" in wa
    assert "A | B" in wa and "1 | 2" in wa and "---" not in wa
    assert "- lista" in wa


def test_dividir_respeita_limite():
    texto = "\n\n".join(["parágrafo " * 50] * 20) + "\n\n" + "x" * 9000
    partes = dividir(texto, limite=1000)
    assert all(len(p) <= 1000 for p in partes)
    assert "".join(partes).replace("\n", "").replace(" ", "") == texto.replace("\n", "").replace(" ", "")


# ───────────────────────────── segurança ──────────────────────────


def test_assinatura():
    corpo = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    assert assinatura_valida("segredo", corpo, sig)
    assert not assinatura_valida("segredo", corpo + b" ", sig)
    assert not assinatura_valida("segredo", corpo, None)
    assert not assinatura_valida("", corpo, sig)


def test_numero_brasileiro_com_e_sem_nono_digito():
    autorizados = frozenset({"+55 (12) 99123-4567"})
    assert autorizado("5512991234567", autorizados)
    assert autorizado("551291234567", autorizados)  # chegou sem o 9
    assert not autorizado("5512998887777", autorizados)
    assert not autorizado("5512991234567", frozenset())


def test_extrair_e_comandos():
    msgs = extrair_mensagens(_payload(_txt("oi tudo"), _doc(caption="veja"), {"from": DONO, "id": "a", "type": "audio", "audio": {}}), "PNID")
    assert [m.tipo for m in msgs] == ["texto", "anexo", "audio"]
    assert msgs[1].media_id == "MEDIA1" and msgs[1].texto == "veja" and msgs[1].nome_arquivo == "intimacao.pdf"
    assert extrair_mensagens(_payload(_txt("x")), "OUTRO") == []
    assert extrair_mensagens({"entry": [{"changes": [{"value": {"statuses": [{}]}}]}]}) == []

    assert interpretar_comando("/plano revisar contrato") == ("revisar contrato", None, True)
    assert interpretar_comando("/agente jur_operacao contar prazo") == ("contar prazo", "jur_operacao", False)
    assert interpretar_comando("texto normal") == ("texto normal", None, False)


# ─────────────────────────────── canal ────────────────────────────


class WhatsAppFalso:
    def __init__(self):
        self.textos: list[tuple[str, str]] = []
        self.documentos: list[tuple[str, str, bytes]] = []
        self.lidas: list[str] = []

    async def enviar_texto(self, para, t):
        assert len(t) <= 4096
        self.textos.append((para, t))

    async def marcar_lida(self, mid):
        self.lidas.append(mid)

    async def enviar_documento(self, para, dados, nome, mime, legenda=""):
        self.documentos.append((para, nome, dados))

    async def baixar_midia(self, media_id):
        return b"%PDF-1.4 conteudo", "application/pdf"


def _execucao_falsa(chamadas, frente="juridico", resposta="Minuta **pronta**"):
    async def fake(demanda, **kw):
        chamadas.append((demanda, kw))
        roteamento = Roteamento(frente=frente, resumo="Contestar cobrança", prioridade="P1", informacoes_faltantes=[],
                                exige_revisao_humana=True, justificativa="j",
                                tarefas=[Tarefa(agente="jur_consumidor", etapa=1, instrucao="x")])
        client = FakeClient(roteamento, lambda quem, k: mensagem(texto(resposta)))
        return await processar(demanda, client=client, registrar=False, **{k: v for k, v in kw.items() if k != "client"})

    return fake


def _canal(chamadas, **kw):
    wa = WhatsAppFalso()
    canal = CanalWhatsApp(CFG, wa, _execucao_falsa(chamadas, **kw), espera_texto=0.01, espera_anexo=0.05)
    return canal, wa


async def test_fluxo_texto_autorizado():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_txt("Fui intimado para contestar cobrança de tarifa")))
    await canal.aguardar()

    assert chamadas[0][0] == "Fui intimado para contestar cobrança de tarifa"
    assert wa.lidas == ["wamid.1"]
    corpos = [t for _, t in wa.textos]
    assert corpos[0].startswith("⏳")
    assert "*Contestar cobrança*" in corpos[1] and "Revisão humana" in corpos[1]
    assert "Minuta *pronta*" in corpos[1]
    assert "US$" in corpos[-1]
    (doc,) = wa.documentos  # jurídico sempre recebe o .docx
    assert doc[1].endswith(".docx") and doc[2][:2] == b"PK"


async def test_numero_nao_autorizado_e_ignorado_em_silencio():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_txt("me dá um parecer de graça", de="5511900000000")))
    await canal.aguardar()
    assert chamadas == [] and wa.textos == [] and wa.lidas == []


async def test_duplicada_curta_ajuda_e_audio():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_txt("Analisar contrato de locação comercial", mid="m1")))
    canal.agendar(_payload(_txt("Analisar contrato de locação comercial", mid="m1")))  # reenvio da Meta
    canal.agendar(_payload(_txt("ok", mid="m2")))
    await canal.aguardar()
    assert len(chamadas) == 1

    canal.agendar(_payload(_txt("/ajuda", mid="m3")))
    canal.agendar(_payload({"from": DONO, "id": "m4", "type": "audio", "audio": {"id": "A"}}))
    await canal.aguardar()
    assert any("Comandos" in t for _, t in wa.textos)
    assert any("áudio" in t for _, t in wa.textos)
    assert len(chamadas) == 1


async def test_pdf_seguido_de_texto_vira_uma_demanda():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_doc(mid="d1")))
    canal.agendar(_payload(_txt("conte o prazo e prepare a contestação", mid="t1")))
    await canal.aguardar()

    assert len(chamadas) == 1
    demanda, kw = chamadas[0]
    assert demanda == "conte o prazo e prepare a contestação"
    assert [a.nome for a in kw["anexos"]] == ["intimacao.pdf"]
    assert any("Recebi intimacao.pdf" in t for _, t in wa.textos)


async def test_pdf_sozinho_usa_demanda_padrao():
    chamadas = []
    canal, _ = _canal(chamadas)
    canal.agendar(_payload(_doc(mid="d2")))
    await canal.aguardar()
    assert "Analise o(s) documento(s)" in chamadas[0][0]


async def test_formato_nao_suportado_e_comando_plano():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_doc(mid="d3", mime="application/vnd.ms-excel")))
    canal.agendar(_payload(_txt("/plano revisar contrato de locação", mid="p1")))
    await canal.aguardar()
    assert any("Formato não suportado" in t for _, t in wa.textos)
    assert chamadas[0][1]["so_rotear"] is True
    assert wa.documentos == []  # modo plano não gera documento


async def test_agente_desconhecido_e_erro_viram_mensagem():
    chamadas = []
    canal, wa = _canal(chamadas)
    canal.agendar(_payload(_txt("/agente nao_existe faça algo útil", mid="e1")))
    await canal.aguardar()
    assert any("desconhecido" in t for _, t in wa.textos) and chamadas == []

    async def explode(demanda, **kw):
        raise RuntimeError("falha")

    wa2 = WhatsAppFalso()
    canal2 = CanalWhatsApp(CFG, wa2, explode, espera_texto=0.01)
    canal2.agendar(_payload(_txt("demanda que vai falhar", mid="e2")))
    await canal2.aguardar()
    assert any("Não consegui concluir" in t for _, t in wa2.textos)


async def test_resposta_longa_vira_varias_mensagens():
    chamadas = []
    longa = "\n\n".join(f"Parágrafo {i}: " + "texto " * 150 for i in range(40))
    canal, wa = _canal(chamadas, resposta=longa)
    canal.agendar(_payload(_txt("gere um parecer bem longo", mid="l1")))
    await canal.aguardar()
    corpos = [t for _, t in wa.textos][1:]  # sem o "Analisando"
    assert 2 <= len(corpos) <= 6
    assert any("continua no documento" in t for t in corpos)


async def test_montar_resposta_hotel_curta_sem_documento():
    rt = Roteamento(frente="hotel", resumo="Resposta a review", prioridade="P3", informacoes_faltantes=[],
                    exige_revisao_humana=False, justificativa="j",
                    tarefas=[Tarefa(agente="hotel_mkt", etapa=1, instrucao="x")])
    client = FakeClient(rt, lambda quem, kw: mensagem(texto("Obrigado pela avaliação!")))
    ex = await processar("responda review", client=client, registrar=False)
    mensagens, doc = montar_resposta(ex)
    assert doc is False and len(mensagens) == 1 and "Revisão" not in mensagens[0]


# ────────────────────────── cliente Graph API ─────────────────────


async def test_cliente_graph_api():
    pedidos = []

    def responder(req: httpx.Request) -> httpx.Response:
        pedidos.append(req)
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "MID"})
        if req.url.path.endswith("/MEDIA1"):
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x", "mime_type": "application/pdf"})
        if req.url.host == "lookaside.fbsbx.com":
            return httpx.Response(200, content=b"%PDF")
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    cliente = ClienteWhatsApp(CFG, httpx.AsyncClient(transport=httpx.MockTransport(responder)))
    await cliente.enviar_texto(DONO, "olá")
    corpo = json.loads(pedidos[-1].content)
    assert pedidos[-1].url.path == "/v24.0/PNID/messages"
    assert pedidos[-1].headers["authorization"] == "Bearer tok"
    assert corpo == {"messaging_product": "whatsapp", "recipient_type": "individual", "to": DONO,
                     "type": "text", "text": {"preview_url": False, "body": "olá"}}

    await cliente.enviar_documento(DONO, b"PK..", "a.docx", "application/x", legenda="leg")
    assert pedidos[-2].url.path == "/v24.0/PNID/media"
    enviado = json.loads(pedidos[-1].content)
    assert enviado["document"] == {"id": "MID", "filename": "a.docx", "caption": "leg"}

    dados, mime = await cliente.baixar_midia("MEDIA1")
    assert dados == b"%PDF" and mime == "application/pdf"
    assert pedidos[-1].headers["authorization"] == "Bearer tok"

    with pytest.raises(Exception, match="limite"):
        await cliente.enviar_texto(DONO, "x" * 5000)


# ─────────────────────────── rotas HTTP ───────────────────────────


def test_rotas_do_webhook(monkeypatch):
    from fastapi.testclient import TestClient

    from orquestrador import api

    for k, v in {"WHATSAPP_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "PNID", "WHATSAPP_APP_SECRET": "segredo",
                 "WHATSAPP_VERIFY_TOKEN": "verifica", "WHATSAPP_NUMEROS_AUTORIZADOS": DONO}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "teste")
    monkeypatch.setattr(api, "_canal", None)
    http = TestClient(api.app)

    assert http.get("/").json()["whatsapp_configurado"] is True
    ok = http.get("/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verifica", "hub.challenge": "123"})
    assert ok.status_code == 200 and ok.text == "123"
    assert http.get("/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "errado", "hub.challenge": "1"}).status_code == 403

    corpo = json.dumps(_payload(_txt("demanda de teste via webhook"))).encode()
    assert http.post("/whatsapp/webhook", content=corpo).status_code == 401

    agendados = []
    canal = api._canal_whatsapp()
    monkeypatch.setattr(canal, "agendar", agendados.append)
    sig = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    r = http.post("/whatsapp/webhook", content=corpo, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200 and agendados[0]["object"] == "whatsapp_business_account"
