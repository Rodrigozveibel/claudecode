"""Servidor 24h: recebe webhooks do Digisac, agrupa mensagens, responde com Claude."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from . import (agent, assinatura, audio, clientes, comandos, db, digisac, followup, imagens, materiais, origem,
               validacao, zapsign, asaas, honorarios)
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")

# últimos registros em memória, para consultar em /logs sem abrir o painel do servidor
import collections
import traceback

_LOG_BUFFER: collections.deque = collections.deque(maxlen=300)


class _BufferHandler(logging.Handler):
    def emit(self, record):
        try:
            linha = f"{datetime.fromtimestamp(record.created):%d/%m %H:%M:%S} {record.levelname} {record.name}: {record.getMessage()}"
            if record.exc_info:
                linha += "\n" + "".join(traceback.format_exception(*record.exc_info))[-1500:]
            _LOG_BUFFER.append(linha)
        except Exception:
            pass


_buf = _BufferHandler(level=logging.INFO)
logging.getLogger().addHandler(_buf)
logging.getLogger("httpx").setLevel(logging.WARNING)

@asynccontextmanager
async def _lifespan(_app):
    db.conn()
    tasks = [asyncio.create_task(_loop_followup()), asyncio.create_task(_loop_lembrete_reuniao()),
             asyncio.create_task(_loop_zapsign()), asyncio.create_task(_loop_cobranca()), asyncio.create_task(_loop_repescagem()),
             asyncio.create_task(_loop_assumir()), asyncio.create_task(_loop_retentar()),
             asyncio.create_task(_apresentar_equipe())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Robô RCPCC", lifespan=_lifespan)

# mensagens pendentes por contato (o lead costuma mandar 3-4 mensagens seguidas)
_pendentes: dict[str, list[dict]] = {}
_timers: dict[str, asyncio.Task] = {}
_locks: dict[str, asyncio.Lock] = {}

IMAGEM = {"image/jpeg", "image/png", "image/webp", "image/gif"}


@app.get("/health")
async def health():
    import os
    return {"ok": True, "versao": (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:7]}


@app.get("/logs")
async def logs(secret: str = "", n: int = 100):
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    return {"linhas": list(_LOG_BUFFER)[-n:]}


@app.get("/selftest")
async def selftest(secret: str = ""):
    """Chama o Claude com o mesmo prompt e ferramentas da Dani (sem Digisac). Custa centavos."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    ctx = agent.Contexto(contact_id="selftest", telefone="", service_id=None)
    try:
        texto, _ = await agent.responder(ctx, [], [{"type": "text", "text": "[sistema: autoteste técnico; "
                                                   "responda só 'ok' e não use ferramentas]"}])
        return {"ok": True, "resposta": texto[:300]}
    except Exception as e:
        return {"ok": False, "erro": f"{type(e).__name__}: {e}"[:1500]}


@app.get("/teste-aviso")
async def teste_aviso(secret: str = ""):
    """Envia um aviso de teste para ADVOGADO_WHATSAPP e devolve a resposta do Digisac."""
    s = settings()
    if secret != s.webhook_secret:
        raise HTTPException(403)
    try:
        r = await digisac.enviar_texto_numero(s.advogado_whatsapp, "*Teste da Dani*\nSe você recebeu esta mensagem, "
                                              "os avisos de lead estão chegando no seu WhatsApp.")
        return {"ok": True, "numero": s.advogado_whatsapp, "digisac": r}
    except Exception as e:
        return {"ok": False, "numero": s.advogado_whatsapp, "erro": f"{type(e).__name__}: {e}"[:800]}


@app.get("/resetar-contato")
async def resetar_contato(secret: str = "", contact_id: str = ""):
    """Apaga o histórico da Dani com um contato, para refazer testes do zero."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    db.apagar_contato(contact_id)
    _pendentes.pop(contact_id, None)
    return {"ok": True, "contact_id": contact_id}


@app.get("/ignorar-contato")
async def ignorar_contato(secret: str = "", contact_id: str = ""):
    """A Dani nunca mais fala com este contato ou grupo (desfaz com /resetar-contato)."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    db.get_conversa(contact_id)
    db.salvar_conversa(contact_id, status="ignorado", followups=followup.TOTAL)
    _pendentes.pop(contact_id, None)
    return {"ok": True, "contact_id": contact_id, "status": "ignorado"}


@app.get("/debug-contato")
async def debug_contato(secret: str = "", contact_id: str = ""):
    """Mostra a ESTRUTURA do contato no Digisac (campos e etiquetas), para ajustar regras. Sem mensagens."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    c = await digisac.get_contato(contact_id)
    return {"campos": sorted(c.keys()), "isGroup": c.get("isGroup"), "tags": c.get("tags"),
            "tagIds": c.get("tagIds"), "personId": c.get("personId"), "isMyContact": c.get("isMyContact"),
            "defaultUserId": c.get("defaultUserId"), "hadChat": c.get("hadChat"), "conhecido": _contato_conhecido(c),
            "tem_observacao": bool((c.get("note") or "").strip()), "perfil": db.get_lead(contact_id).get("_perfil"),
            "status_dani": db.get_conversa(contact_id)["status"],
            "nomes": {k: c.get(k) for k in ("name", "internalName", "alternativeName")}}


def _resumir_json(x, prof: int = 0):
    if isinstance(x, dict):
        return {k: _resumir_json(v, prof + 1) for k, v in x.items()} if prof < 6 else "{...}"
    if isinstance(x, list):
        return [_resumir_json(v, prof + 1) for v in x[:5]] if prof < 6 else "[...]"
    if isinstance(x, str) and len(x) > 160:
        return x[:160] + "..."
    return x


@app.get("/teste-audio")
async def teste_audio(secret: str = "", contact_id: str = ""):
    """Confere se a Dani consegue ouvir áudio. Com contact_id, baixa o último áudio desse contato no Digisac e
    transcreve (teste completo: Digisac -> download -> Groq)."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    import os
    r: dict = {"chave_groq_configurada": bool(settings().groq_api_key)}
    if not r["chave_groq_configurada"]:
        # só NOMES (nunca valores) de variáveis que parecem a chave da Groq com nome errado
        def _tipo(v: str) -> str:
            v = (v or "").strip()
            return ("chave da Groq (gsk_)" if v.startswith("gsk_") else
                    "chave do Grok/xAI (xai-): serviço errado, não transcreve áudio" if v.startswith("xai-") else
                    "vazia" if not v else "formato desconhecido")
        r["variaveis_parecidas"] = {k: _tipo(v) for k, v in sorted(os.environ.items())
                                    if any(x in k.upper() for x in ("GROQ", "GROK", "XAI"))
                                    or (v or "").strip().startswith(("gsk_", "xai-"))}
    if not contact_id:
        return {**r, **await audio.diagnostico()}
    msgs = await digisac.listar_mensagens(contact_id, 20)
    if isinstance(msgs, dict):
        return {**r, "ok": False, "problema": f"Digisac não listou as mensagens: {msgs}"}
    m = next((x for x in msgs if not x.get("isFromMe") and (x.get("type") in ("audio", "ptt", "voice") or
              (digisac._url_arquivo(x)[1] or "").startswith("audio/"))), None)
    if not m:
        return {**r, "ok": False, "problema": "Nenhum áudio do contato nas últimas 20 mensagens.",
                "tipos_vistos": [x.get("type") for x in msgs]}
    arq = await digisac.baixar_arquivo(m, tentativas=2)
    if not arq:
        return {**r, "ok": False, "problema": "Não consegui baixar o áudio do Digisac.", "tipo": m.get("type"),
                "mensagem": _resumir_json(m)}
    r.update(tipo=m.get("type"), mime=arq[1], tamanho_bytes=len(arq[0]))
    return {**r, **await audio.diagnostico(arq)}


@app.get("/limpar-fila")
async def limpar_fila(secret: str = "", dias: float = 2, executar: bool = False):
    """Conversas da Dani paradas há mais de `dias` (triagem, reunião, oferta). Sem executar=true só CONTA (não mexe
    em nada). Com executar=true, encerra o chamado no Digisac (sem mandar mensagem ao lead) e marca como encerrada;
    chamado que está com alguém da equipe não é tocado. Se o lead escrever depois, a Dani retoma."""
    from collections import Counter
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    paradas = db.conversas_paradas(("triagem", "reuniao", "oferta"), time.time() - dias * 86400)
    r = {"paradas_ha_mais_de_dias": dias, "total": len(paradas),
         "por_status": dict(Counter(c["status"] for c in paradas)),
         "por_fluxo": dict(Counter(c["fluxo"] or "?" for c in paradas))}
    esperando = db.transferidas_sem_resposta(time.time() - dias * 86400)
    r["com_a_equipe_sem_resposta"] = {
        "total": len(esperando),
        "contatos": [{"contact_id": c["contact_id"], "nome": db.get_lead(c["contact_id"]).get("nome"),
                      "parado_ha_dias": round((time.time() - c["ultimo_contato"]) / 86400, 1)} for c in esperando],
        "obs": "a Dani passou para a equipe e ninguém respondeu; a limpeza NÃO mexe nessas"}
    if not executar:
        return {**r, "executado": False, "como_executar": "repita com &executar=true"}
    resultado = Counter()
    for c in paradas:
        o = await _fechar_chamado_da_dani(c["contact_id"])
        if o in ("encerrado", "sem_chamado"):
            db.salvar_conversa(c["contact_id"], status="encerrado", followups=followup.TOTAL)
        resultado[o] += 1
    log.info("Limpeza da fila: %s", dict(resultado))
    return {**r, "executado": True, "resultado": dict(resultado)}


@app.get("/repescagem")
async def repescagem(secret: str = "", dias: float = 1, executar: bool = False, cancelar: bool = False):
    """Última tentativa com os leads parados na fila (triagem, reunião, oferta) há mais de `dias`: a Dani manda a
    mensagem de alerta do 3º follow-up (cobrado / avançou / quer processar), um lead a cada ~30 s, das 8h às 21h.
    24h depois do envio, quem não respondeu tem o chamado encerrado no Digisac; quem respondeu segue com a Dani.
    Sem executar=true só mostra quem entraria. cancelar=true tira da lista quem ainda não recebeu a mensagem."""
    from collections import Counter
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    rep = _rep()
    if cancelar:
        for cid, e in rep.items():
            if e.get("fase") == "fila":
                _rep_set(cid, None)
        return {"cancelados": sum(1 for e in rep.values() if e.get("fase") == "fila"), "situacao": _rep_resumo()}
    # quem já está na lista ou recebeu não entra de novo; quem foi pulado é conferido de novo
    novos = [c for c in _candidatos_repescagem(dias) if rep.get(c["contact_id"], {}).get("fase") not in
             ("fila", "enviado")]
    qual = Counter()
    for c in novos:
        lead = db.get_lead(c["contact_id"])
        qual[followup.despedida(lead, c["status"], "")[1]] += 1
    r = {"parados_ha_mais_de_dias": dias, "novos": len(novos),
         "por_status": dict(Counter(c["status"] for c in novos)),
         "por_fluxo": dict(Counter(c["fluxo"] or "?" for c in novos)),
         "mensagem": {"cobrado": "processado/cobrado (revelia e bloqueio)", "avancou": "já mandou documento ou "
                      "recebeu proposta (custo da demora)", "autor": "quer entrar com ação (prescrição)",
                      "quantos": dict(qual)},
         "situacao": _rep_resumo()}
    if not executar:
        return {**r, "executado": False, "como_executar": "repita com &executar=true"}
    for c in novos:
        _rep_set(c["contact_id"], {"fase": "fila", "parado_desde": c["ultimo_contato"], "em": time.time()})
    log.info("Repescagem: %s leads na fila de envio", len(novos))
    return {**r, "executado": True, "situacao": _rep_resumo()}


@app.get("/retentar")
async def retentar(secret: str = "", contact_id: str = "", desde_min: float = 60):
    """Sem contact_id: mostra quem está esperando resposta por falha da IA. Com contact_id: põe na lista as mensagens
    do contato dos últimos `desde_min` minutos (para falhas antigas, de antes desta lista existir)."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    if contact_id:
        msgs = await digisac.listar_mensagens(contact_id, 20)
        if not isinstance(msgs, list):
            return {"ok": False, "erro": msgs}
        limite = time.time() - desde_min * 60
        def ts(x):
            try:
                return datetime.fromisoformat(str(x.get("timestamp")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                return 0
        doele = [x for x in reversed(msgs) if not x.get("isFromMe") and x.get("type") != "ticket" and ts(x) >= limite]
        if not doele:
            return {"ok": False, "erro": "nenhuma mensagem do contato nesse período"}
        _ret_set(contact_id, {"em": ts(doele[0]), "msgs": doele, "nota": None, "tentativas": 0, "grave": True})
    return {"ia_fora": ia_fora(), "pendentes": {k: {"mensagens": len(v.get("msgs") or []),
                                                  "esperando_min": round((time.time() - v["em"]) / 60),
                                                  "tentativas": v.get("tentativas", 0)} for k, v in _ret().items()}}


@app.get("/buscar-cliente")
async def buscar_cliente(secret: str = "", nome: str = ""):
    """Testa a busca de cliente pelo nome que a Dani usa nas ordens do advogado."""
    if secret != settings().webhook_secret or not nome:
        raise HTTPException(403)
    passos: list[str] = []
    achados = await digisac.buscar_contatos(nome, passos=passos)
    return {"digisac": [{"id": c.get("id"), "nome": digisac._nome_do_contato(c)} for c in achados][:10],
            "passos": passos, "dani": await comandos._buscar({"nome": nome})}


@app.get("/refazer-contrato")
async def refazer_contrato(secret: str = "", contact_id: str = "", vencimento: str = "", so: str = ""):
    """Mesmo que "Dani, refaz o contrato do Fulano": minutas novas no modelo atual e link de aprovação novo ao
    advogado (o anterior deixa de valer). vencimento: data da 1ª parcela, DD/MM/AAAA (opcional).
    so=procuracao|contrato|declaracao: manda só esse documento, sem link novo."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    if so and so not in ("procuracao", "contrato", "declaracao"):
        raise HTTPException(400, "so: procuracao, contrato ou declaracao")
    return await comandos._refazer({"contact_id": contact_id, "primeiro_vencimento": vencimento or None,
                                    "so": so or None})


@app.get("/enviar-contrato")
async def enviar_contrato(secret: str = "", contact_id: str = "", vencimento: str = ""):
    """Mesmo que "Dani, pode mandar pro Fulano": aprova e envia ao ZapSign (sem plano de API, o PDF final vai ao
    WhatsApp do advogado para subir à mão). vencimento: DD/MM/AAAA (opcional)."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    return await comandos._aprovar({"contact_id": contact_id, "primeiro_vencimento": vencimento or None})


@app.get("/teste-asaas")
async def teste_asaas(secret: str = "", criar: bool = False):
    """Confere a chave do Asaas e mostra o resumo das cobranças (pagas, pendentes e atrasadas)."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    try:
        if criar:
            return await asaas.testar_lancamento()
        return {**await asaas.testar(), "cobrancas": asaas.resumo()}
    except Exception as e:
        return {"configurado": asaas.configurado(), "ok": False, "erro": str(e)[:300]}


@app.post("/webhook/asaas")
async def webhook_asaas(request: Request):
    s = settings()
    if not s.asaas_webhook_token or request.headers.get("asaas-access-token") != s.asaas_webhook_token:
        raise HTTPException(403)
    ev = await request.json()
    if ev.get("event") in ("PAYMENT_RECEIVED", "PAYMENT_CONFIRMED"):
        await asaas.pagamento_recebido(ev)
    return {"ok": True}


@app.get("/teste-zapsign")
async def teste_zapsign(secret: str = "", criar: bool = False, contact_id: str = ""):
    """Confere o token do ZapSign e os dados do escritório que entram no contrato (sem mostrar valores).
    criar=1: teste completo (cria um documento de teste, confere o link e apaga).
    contact_id: situação do contrato desse cliente (pendente, enviado, enviado_manual, assinado...)."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    from . import documentos
    r = await zapsign.testar()
    if criar:
        r["envio_de_teste"] = await zapsign.testar_envio()
    if contact_id:
        r["contrato_do_cliente"] = assinatura.situacao(contact_id)
    r["falta_no_railway"] = documentos.pendencias_escritorio()
    r["link_de_aprovacao_exemplo"] = assinatura.link("exemplo")
    return r


@app.get("/contrato-assinado-a-mao")
async def contrato_assinado_a_mao(secret: str = "", contact_id: str = "", link: str = ""):
    """Contrato que a equipe subiu e o cliente assinou fora da Dani: marca como assinado, para nada reenviar."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    assinatura.marcar_enviado_a_mao(contact_id, link)
    token = db.kv_get(f"aprov_cid:{contact_id}")
    a = json.loads(db.kv_get(f"aprov:{token}"))
    a["status"] = "assinado"
    db.kv_set(f"aprov:{token}", json.dumps(a, ensure_ascii=False))
    return {"ok": True, "contrato_do_cliente": assinatura.situacao(contact_id)}


def documentos_rep() -> dict:
    from . import documentos
    return documentos.REPRESENTANTES


@app.get("/equipe")
async def equipe_endpoint(secret: str = "", adicionar: str = "", remover: str = ""):
    """Quem da equipe dá ordens à Dani. adicionar=número (a Dani se apresenta a ele); remover=número (corta)."""
    if not secret or secret != settings().webhook_secret:
        raise HTTPException(403)
    if adicionar and not comandos.cadastrar_numero(adicionar):
        raise HTTPException(400, "número inválido: use DDD + número, com ou sem 55")
    if remover:
        comandos.descadastrar_numero(remover)
    apresentados = await _apresentar_equipe() if adicionar else 0
    oculto = (lambda n: "*" * max(0, len(n) - 4) + n[-4:])
    return {"ok": True, "apresentados": apresentados,
            "numeros": [oculto(re.sub(r"\D", "", n)) for n in comandos.numeros_equipe()],
            "contatos": {cid: {"numero": oculto(re.sub(r"\D", "", m.get("numero") or "")), "nome": m.get("nome")}
                         for cid, m in comandos.equipe().items()}}


@app.get("/amostra")
async def amostra(secret: str = "", doc: str = "proposta", tipo: str = "revisional", rep: str = ""):
    """PDF de exemplo, com dados fictícios, para conferir o visual (proposta, contrato, procuracao, laudo ou
    analise). tipo: revisional | defesa_execucao | extrajudicial | personalizado (um distrato de exemplo).
    rep: curador | procurador | pai_mae | tutor."""
    if not secret or secret != settings().webhook_secret:
        raise HTTPException(403)
    from . import documentos
    c = {"nome_completo": "Maria Exemplo da Silva", "nacionalidade": "brasileira", "estado_civil": "casada",
         "profissao": "professora", "rg": "12.345.678-9", "cpf": "529.982.247-25",
         "endereco_com_cep": "Rua Exemplo, 100, Centro, Taubaté/SP, CEP 12000-000", "email": "maria@exemplo.com",
         "forma_pagamento": "parcelado", "parcelas": 10}
    if rep in documentos_rep():
        c["representante"] = {"tipo": rep, "nome_completo": "João Representante Exemplo", "nacionalidade": "brasileiro",
                              "estado_civil": "casado", "profissao": "comerciante", "rg": "98.765.432-1",
                              "cpf": "111.444.777-35", "email": "joao@exemplo.com",
                              "endereco_com_cep": "Rua Exemplo, 200, Centro, Taubaté/SP, CEP 12000-000",
                              "documento": "termo de curatela expedido no processo nº 0000001-00.2020.8.26.0625"
                              if rep == "curador" else None}
    lead = {"nome": c["nome_completo"], "banco": "Banco Exemplo S.A.", "valor_divida_atual": 25000,
            "modalidade": "veiculo", "taxa_contrato_am": 3.9, "media_bacen_am": 1.95, "multiplo_da_media": 2.0,
            "mes_referencia_bacen": "03/2024", "contratante": c, "tipo_servico": tipo, "valor_financiado": 31990,
            "parcela": 1027, "n_parcelas": 48, "parcelas_pagas": 20, "numero_contrato": "123456789"}
    processo = "1000123-45.2026.8.26.0625" if tipo == "defesa_execucao" else None
    hon = None
    if tipo == documentos.OUTRO:  # exemplo fictício de serviço descrito pelo advogado
        c.update(forma_pagamento="cartao", parcelas=3, servico={
            "acao": "ação de rescisão contratual (distrato) c/c restituição de valores pagos",
            "resumo": "desfazer a compra do lote e buscar a devolução do que você pagou",
            "detalhes": "lote 10 da quadra 5 do Loteamento Exemplo", "judicial": True})
        lead["banco"] = "Loteadora Exemplo Ltda."
        hon = {"fixo": 2400, "entrada_pct": 0, "parcelas": 3, "exito_pct": 15}
    analise = {"documentos_analisados": ["contrato de financiamento"], "legivel": True,
               "achados": [{"item": "Seguro prestamista", "valor": 1234.5, "onde": "cláusula 7"},
                           {"item": "Tarifa de cadastro", "valor": 800, "onde": "quadro resumo"}]}
    blocos = {"proposta": lambda: documentos.proposta(lead, 25000),
              "contrato": lambda: documentos.contrato(c, lead["banco"], 25000, "15/01/2027", final=True, tipo=tipo,
                                                      processo=processo, hon=hon),
              "procuracao": lambda: documentos.procuracao(c, lead["banco"], final=True, tipo=tipo, processo=processo),
              "declaracao": lambda: documentos.declaracao_hipossuficiencia(c),
              "laudo": lambda: documentos.pre_laudo(lead, documentos.calcular_laudo(lead, 1.46, "11/2020"), tipo),
              "analise": lambda: documentos.analise_para_lead(lead, analise)}
    if doc not in blocos:
        raise HTTPException(404, f"doc deve ser um de: {', '.join(blocos)}")
    pdf = documentos.render_pdf(blocos[doc]())
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="amostra-{doc}.pdf"',
                             "X-Fonte": documentos.fonte()[0]})


@app.get("/aprovar/{token}", response_class=HTMLResponse)
async def aprovar_pagina(token: str):
    return HTMLResponse(assinatura.pagina_aprovacao(token))


@app.post("/aprovar/{token}", response_class=HTMLResponse)
async def aprovar_enviar(token: str, request: Request):
    f = assinatura.ler_formulario(await request.body())
    r = await assinatura.aprovar(token, f)
    if r.get("ok"):
        return HTMLResponse(assinatura.pagina_aviso(
            "Enviado para assinatura", f"Pronto! A Dani mandou para {r['nome']} o link de assinatura do ZapSign. "
            "Você recebe um aviso aqui no WhatsApp quando o cliente assinar."))
    return HTMLResponse(assinatura.pagina_aprovacao(token, f, r.get("erros")))


@app.post("/aprovar/{token}/nao", response_class=HTMLResponse)
async def aprovar_recusar(token: str):
    assinatura.recusar(token)
    return HTMLResponse(assinatura.pagina_aprovacao(token))


@app.get("/validar/{token}", response_class=HTMLResponse)
async def validar_pagina(token: str):
    return HTMLResponse(validacao.pagina(token))


@app.post("/validar/{token}", response_class=HTMLResponse)
async def validar_enviar(token: str, request: Request):
    f = validacao.ler_formulario(await request.body())
    r = await validacao.aplicar(token, f)
    if r.get("ok"):
        return HTMLResponse(assinatura.pagina_aviso(
            "Proposta enviada", f"Pronto! A Dani mandou a proposta para {r['nome']} e segue com ele até o "
            "fechamento. Se alguém da equipe assumir o chamado no Digisac, a Dani fica calada enquanto o chamado "
            "estiver com essa pessoa."))
    return HTMLResponse(validacao.pagina(token, f, r.get("erros")))


@app.post("/validar/{token}/nao", response_class=HTMLResponse)
async def validar_recusar(token: str):
    validacao.recusar(token)
    return HTMLResponse(validacao.pagina(token))


@app.get("/reclassificar-anuncios")
async def reclassificar_anuncios(secret: str = "", horas: float = 48, etiquetar: bool = True):
    """Lê o histórico do Digisac e conta quantos contatos chegaram por anúncio patrocinado (e qual). Passa para o
    fluxo certo só quem ainda está em triagem e falou nas últimas `horas`."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    from collections import Counter
    por_anuncio, reclass, verificados, etiquetados = Counter(), 0, 0, 0
    limite = time.time() - horas * 3600
    for c in db.listar_conversas():
        verificados += 1
        try:
            msgs = await digisac.listar_mensagens(c["contact_id"], 50)
        except Exception:
            continue
        ads = [origem.contexto_anuncio(m) for m in (msgs if isinstance(msgs, list) else []) if not m.get("isFromMe")]
        ads = [a for a in ads if a]
        if not ads:
            continue
        ad = ads[-1]
        por_anuncio[ad["titulo"] or ad["texto"][:60]] += 1
        if etiquetar and origem.anuncio_bancario(ad) and (await _etiquetar_lead_anuncio(c["contact_id"])).get("ok"):
            etiquetados += 1
        recente = (c.get("ultimo_contato") or 0) >= limite
        if recente and c["status"] == "triagem" and await _anuncio_tardio(c["contact_id"], c, forcar=True):
            reclass += 1
    return {"conversas_verificadas": verificados, "vieram_de_anuncio": sum(por_anuncio.values()),
            "por_anuncio": dict(por_anuncio.most_common()), "passaram_para_o_fluxo_certo": reclass,
            "etiquetados": etiquetados}


@app.get("/teste-etiqueta")
async def teste_etiqueta(secret: str = "", contact_id: str = ""):
    """Aplica a etiqueta do criativo em um contato e mostra cada passo (diagnóstico)."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    return await _etiquetar_lead_anuncio(contact_id)


@app.get("/teste-imagem")
async def teste_imagem(secret: str = "", contact_id: str = "", n: int = 20):
    """Tamanho real das fotos/prints que o contato mandou e em quantas partes elas vão para a Dani (sem conteúdo)."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    msgs = await digisac.listar_mensagens(contact_id, max(1, min(n, 30)))
    if isinstance(msgs, dict):
        return msgs
    out = []
    for m in msgs:
        if m.get("isFromMe") or m.get("type") != "image":
            continue
        arq = await digisac.baixar_arquivo(m, tentativas=1)
        if not arq:
            out.append({"id": m.get("id"), "erro": "não baixou"})
            continue
        partes = imagens.preparar(*arq)
        out.append({"id": m.get("id"), "quando": m.get("timestamp"), "mime": arq[1], "bytes": len(arq[0]),
                    "pixels": imagens.medir(arq[0]),
                    "partes_para_a_dani": [imagens.medir(d) for d, _ in partes]})
    # o que a Dani recebeu de fato (imagens guardadas no histórico da conversa)
    hist = []
    for msg in db.get_conversa(contact_id)["mensagens"]:
        for b in (msg.get("content") if isinstance(msg.get("content"), list) else []):
            if isinstance(b, dict) and b.get("type") == "image":
                d = base64.b64decode(b["source"]["data"])
                hist.append({"bytes": len(d), "pixels": imagens.medir(d), "mime": b["source"].get("media_type")})
    return {"no_digisac": out, "no_historico_da_dani": hist}


@app.get("/debug-mensagens")
async def debug_mensagens(secret: str = "", contact_id: str = "", n: int = 6):
    """Estrutura das últimas mensagens de um contato no Digisac (textos cortados), para ajustar a leitura."""
    if secret != settings().webhook_secret or not contact_id:
        raise HTTPException(403)
    msgs = await digisac.listar_mensagens(contact_id, max(1, min(n, 20)))
    if isinstance(msgs, dict):
        return msgs
    return [_resumir_json(m) for m in msgs]


@app.post("/clientes")
async def cadastrar_clientes(request: Request, secret: str = ""):
    """Recebe o cadastro {"pessoas_juridicas": [...], "pessoas_fisicas": [...], "fichas": [...]} e SUBSTITUI o
    atual. Só "fichas" (telefones e processos da planilha do Astrea): mantém os nomes já cadastrados e junta.
    Fica só no banco de dados do servidor (nunca no GitHub)."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    d = await request.json()
    pj, pf = d.get("pessoas_juridicas"), d.get("pessoas_fisicas")
    if pj is None and pf is None:  # só fichas (planilha do Astrea): completa os nomes que já estão no servidor
        atual = clientes.carregar()
        pj = [c["nome"] for c in atual if c["tipo"] == "pj"]
        pf = [c["nome"] for c in atual if c["tipo"] == "pf"]
    cad = clientes.montar_cadastro(pj or [], pf or [], d.get("fichas") or [])
    clientes.salvar(cad)
    return {"ok": True, **_contagem(cad)}


def _contagem(cad: list[dict]) -> dict:
    return {"pessoas_juridicas": sum(c["tipo"] == "pj" for c in cad),
            "pessoas_fisicas": sum(c["tipo"] == "pf" for c in cad),
            "com_telefone": sum(bool(c.get("telefones")) for c in cad),
            "com_processo": sum(bool(c.get("processos")) for c in cad),
            "processos": sum(len(c.get("processos") or []) for c in cad)}


@app.get("/clientes")
async def contar_clientes(secret: str = "", nome: str = ""):
    """Sem nome: só a contagem (a lista não sai do servidor). Com nome: testa o reconhecimento."""
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    cad = clientes.carregar()
    r = _contagem(cad)
    if nome:
        r["teste"] = clientes.reconhecer(nome, cad)
    return r


@app.get("/teste-andamento")
async def teste_andamento(secret: str = "", numero: str = "", contact_id: str = ""):
    """Confere a consulta de andamento: por número CNJ (testa a chave do DataJud) ou pelo contato do Digisac
    (mostra exatamente o que a Dani receberia: notas 'Andamento:' + movimentações dos processos anotados)."""
    from . import processos
    if secret != settings().webhook_secret or not (numero or contact_id):
        raise HTTPException(403)
    if contact_id:
        c = await digisac.get_contato(contact_id)
        return {"perfil": db.get_lead(contact_id).get("_perfil"), **await processos.andamento_do_contato(c)}
    nums = processos.numeros_cnj(numero)
    if not nums:
        return {"erro": "número CNJ inválido (confira os dígitos)"}
    return await processos.consultar_datajud(nums[0])


@app.get("/leads")
async def leads(secret: str = ""):
    if secret != settings().webhook_secret:
        raise HTTPException(403)
    return db.listar_leads()


@app.post("/webhook/digisac")
async def webhook(request: Request, secret: str = ""):
    s = settings()
    if s.webhook_secret and secret != s.webhook_secret:
        raise HTTPException(403)
    ev = await request.json()
    if ev.get("event") != "message.created":
        return {"ok": True}
    m = ev.get("data") or {}
    cid = m.get("contactId")
    if not cid or not m.get("id"):
        return {"ok": True}
    log.info("Webhook msg %s contato=%s fromMe=%s bot=%s tipo=%s usuario=%s atendente=%s", m.get("id"), cid,
             m.get("isFromMe"), m.get("isFromBot"), m.get("type"), m.get("userId"), m.get("ticketUserId"))
    atendidas = {x for x in [s.digisac_service_id, *s.lista("rcpcc_service_ids")] if x}
    if atendidas and m.get("serviceId") not in atendidas:
        return {"ok": True}

    dani_id = db.kv_get("dani_user_id")
    if m.get("isFromMe"):
        # mensagem nossa (eco) ou de alguém da equipe (Digisac ou celular do escritório)?
        nossa = db.existe("enviados", m["id"]) or (dani_id and m.get("userId") == dani_id)
        if not nossa and not m.get("isFromBot") and m.get("type") != "ticket":
            db.get_conversa(cid)
            # alguém da equipe falou com esse contato: a Dani sai da conversa de vez (até /resetar-contato)
            db.salvar_conversa(cid, status="humano", followups=followup.TOTAL, aguardando_desde=0,
                               pausado_ate=time.time() + _pausa_horas(cid) * 3600)
            db.kv_set(f"dani_assumiu:{cid}", "")
            log.info("Equipe falou com %s (usuário %s); Dani fora desta conversa", cid, m.get("userId"))
        return {"ok": True}
    eh_advogado = comandos.eh_comandante(cid)  # o advogado ou alguém da equipe autorizada
    if eh_advogado and not s.comandos_advogado:
        return {"ok": True}  # número que recebe os avisos de lead: nunca é atendido pela Dani
    if not eh_advogado:
        if _eh_grupo(m) or cid in s.lista("contatos_ignorados"):
            return {"ok": True}  # grupos de WhatsApp e contatos da lista de ignorados: Dani nunca fala
        atendente = m.get("ticketUserId")
        if atendente and atendente != dani_id and not _coleta_pedida_pelo_advogado(cid) \
                and not db.kv_get(f"dani_assumiu:{cid}"):
            if m.get("type") != "ticket":
                _esperando_equipe(cid)
            log.info("Chamado de %s está com o atendente %s; Dani calada", cid, atendente)
            return {"ok": True}
    if m.get("type") == "ticket":
        return {"ok": True}
    if not db.marcar("processados", m["id"]):
        return {"ok": True}  # webhook repetido
    if eh_advogado:  # ordens do advogado ("Dani, manda o contrato..."): mesma espera para juntar mensagens
        _pendentes.setdefault(cid, []).append(m)
        _reagendar(cid)
        return {"ok": True}

    conv = db.get_conversa(cid)  # garante registro
    # define o fluxo no primeiro contato; conversa "geral" vira RCPCC se o criativo aparecer depois
    fluxo, motivo = origem.detectar(ev, m)
    if conv.get("fluxo") is None or (conv["fluxo"] == "geral" and fluxo == "rcpcc"
                                     and conv["status"] == "triagem"):
        db.salvar_conversa(cid, fluxo=fluxo, origem=motivo, service_id=m.get("serviceId"))
        log.info("Contato %s -> fluxo %s (%s)", cid, fluxo, motivo)
        if fluxo == "rcpcc":
            asyncio.create_task(_etiquetar_lead_anuncio(cid))
    _pendentes.setdefault(cid, []).append(m)
    _reagendar(cid)
    return {"ok": True}


def _coleta_pedida_pelo_advogado(cid: str) -> bool:
    """O advogado mandou a Dani preparar o contrato deste cliente: ela coleta os dados mesmo com o chamado no nome
    dele no Digisac. Se ele (ou alguém da equipe) escrever ao cliente, a conversa volta para a equipe."""
    return db.status_conversa(cid) == "coleta_dados" and bool(db.get_lead(cid).get("fechado_pelo_advogado"))


_atendendo: set[str] = set()   # contatos cuja resposta já está sendo gerada (não pode ser cancelada)


def _reagendar(cid: str) -> None:
    """Chegou mais uma mensagem: reinicia a espera para juntar mensagens seguidas. Só cancela quem ainda está
    ESPERANDO; resposta já em andamento termina (antes, a 2ª mensagem cancelava a 1ª no meio e a 1ª se perdia)."""
    t = _timers.get(cid)
    if t and not t.done() and cid not in _atendendo:
        t.cancel()
    _timers[cid] = asyncio.create_task(_processar_depois(cid))


async def _processar_depois(cid: str):
    try:
        await asyncio.sleep(settings().debounce_segundos)
    except asyncio.CancelledError:
        return
    lock = _locks.setdefault(cid, asyncio.Lock())
    async with lock:
        msgs = _pendentes.pop(cid, [])
        if msgs:
            _atendendo.add(cid)
            try:
                await _atender_seguro(cid, msgs)
            finally:
                _atendendo.discard(cid)


# ---- Falha da IA (créditos da Anthropic, chave inválida, instabilidade) -------------------------------------------
# Quem escreveu e ficou sem resposta vai para a lista "retentar" e a Dani responde sozinha quando a IA voltar.
# kv "retentar" = {contact_id: {"em": ts da 1ª falha, "msgs": [mensagens do contato], "nota": nota extra, "tentativas"}}
SEGURANDO = "Oi! Recebi sua mensagem e já te respondo por aqui."


def _ret() -> dict:
    try:
        return json.loads(db.kv_get("retentar") or "{}")
    except ValueError:
        return {}


def _ret_set(cid: str, valor: dict | None) -> None:
    d = _ret()
    if valor is None:
        d.pop(cid, None)
    else:
        d[cid] = valor
    db.kv_set("retentar", json.dumps(d, ensure_ascii=False))


def _erro_grave(e: Exception) -> str | None:
    """Falha que só uma pessoa resolve (recarregar crédito, trocar a chave)."""
    t = str(e).lower()
    if "credit balance" in t:
        return "credito"
    if type(e).__name__ == "AuthenticationError" or "invalid x-api-key" in t:
        return "chave"
    return None


def ia_fora() -> bool:
    """A última chamada à IA falhou (e nenhuma deu certo depois): lembretes e repescagem esperam."""
    return float(db.kv_get("ia_falha_em") or 0) > float(db.kv_get("ia_ok_em") or 0)


async def _avisar_ia_fora(tipo: str) -> None:
    s = settings()
    if not s.advogado_whatsapp or time.time() - float(db.kv_get("aviso_ia_em") or 0) < 2 * 3600:
        return
    db.kv_set("aviso_ia_em", str(time.time()))
    causa = ("Acabaram os créditos da API da Anthropic (a inteligência da Dani). Recarregue em console.anthropic.com "
             "> Settings > Billing > Buy credits e ligue a recarga automática (auto-reload)."
             if tipo == "credito" else
             "A chave da API da Anthropic foi recusada. Confira a variável ANTHROPIC_API_KEY no Railway.")
    try:
        await digisac.enviar_texto_numero(s.advogado_whatsapp, (
            f"*URGENTE: a Dani parou de responder.*\n{causa}\nQuem escrever nesse meio-tempo recebe \"já te respondo\" "
            "e eu respondo sozinha assim que a IA voltar. Ordens que o senhor me der agora: repita depois."))
    except Exception:
        log.exception("Falha ao avisar o advogado de que a IA parou")


async def _falhou(cid: str, msgs: list[dict], nota: str | None, e: Exception) -> None:
    db.kv_set("ia_falha_em", str(time.time()))
    grave = _erro_grave(e)
    if grave:
        await _avisar_ia_fora(grave)
    if comandos.eh_comandante(cid):
        return  # ordem do advogado não é refeita horas depois: o aviso pede para repetir
    d = _ret().get(cid) or {"em": time.time(), "msgs": [], "nota": None, "tentativas": 0}
    ids = {x.get("id") for x in d["msgs"]}
    d["msgs"] += [x for x in msgs if x.get("id") not in ids]
    d["nota"] = d.get("nota") or nota
    d["grave"] = bool(grave)  # IA fora (crédito/chave): espera o tempo que for; erro deste contato: desiste depois
    _ret_set(cid, d)
    # o contato não fica no vácuo: um "já te respondo" por queda (falha longa, ou a 2ª tentativa também falhou)
    if (grave or time.time() - d["em"] > 300) and msgs and not db.kv_get(f"segurando:{cid}"):
        try:
            await digisac.enviar_texto(cid, SEGURANDO, db.get_conversa(cid).get("service_id"))
            db.kv_set(f"segurando:{cid}", str(time.time()))
        except Exception:
            log.exception("Falha ao mandar o 'já te respondo' para %s", cid)


async def _segurar_os_outros() -> None:
    """IA continua fora: quem está na lista e ainda não recebeu o "já te respondo" recebe agora (uma vez)."""
    for cid, e in _ret().items():
        if e.get("msgs") and not db.kv_get(f"segurando:{cid}"):
            try:
                await digisac.enviar_texto(cid, SEGURANDO, db.get_conversa(cid).get("service_id"))
                db.kv_set(f"segurando:{cid}", str(time.time()))
            except Exception:
                log.exception("Falha ao mandar o 'já te respondo' para %s", cid)


def _nota_atraso(desde: float) -> str | None:
    minutos = (time.time() - desde) / 60
    if minutos < 10:
        return None
    tempo = f"{round(minutos)} minutos" if minutos < 90 else f"{round(minutos / 60)} horas"
    return (f"[sistema: por uma falha técnica, a mensagem do contato ficou {tempo} sem resposta. Comece pedindo "
            "desculpas pela demora em uma frase curta, sem explicar a falha, e responda normalmente.]")


async def _atender_seguro(cid: str, msgs: list[dict], nota_extra: str | None = None) -> bool:
    """Atende; se a IA falhar, guarda para responder depois. Junta o que ficou pendente de falhas anteriores."""
    pend = _ret().get(cid)
    nota_original = nota_extra
    if pend:
        ids = {x.get("id") for x in msgs}
        msgs = [x for x in pend.get("msgs") or [] if x.get("id") not in ids] + msgs
        nota_original = pend.get("nota") or nota_extra
        nota_extra = "\n".join(n for n in (pend.get("nota"), _nota_atraso(pend["em"]), nota_extra) if n) or None
    try:
        await _atender(cid, msgs, nota_extra=nota_extra)
    except Exception as e:
        log.exception("Falha atendendo %s", cid)
        await _falhou(cid, msgs, nota_original, e)
        return False
    db.kv_set("ia_ok_em", str(time.time()))
    if pend:
        _ret_set(cid, None)
        db.kv_set(f"segurando:{cid}", "")
        log.info("Contato %s respondido depois da falha (%s mensagem(ns))", cid, len(msgs))
    return True


async def _loop_retentar():
    while True:
        try:
            await _rodar_retentar()
        except Exception:
            log.exception("Erro ao retentar respostas pendentes")
        await asyncio.sleep(120)


async def _rodar_retentar() -> int:
    """De 2 em 2 minutos: responde quem ficou sem resposta pela falha da IA (o mais antigo primeiro; se falhar de
    novo, para e tenta no próximo ciclo). Sem pendências, mas com a IA marcada como fora, testa a IA de 10 em 10 min."""
    d = _ret()
    if not d:
        if ia_fora() and time.time() - float(db.kv_get("ia_teste_em") or 0) > 600:
            db.kv_set("ia_teste_em", str(time.time()))
            try:
                await agent.client().messages.create(model=settings().claude_model, max_tokens=1,
                                                     messages=[{"role": "user", "content": "ok"}])
                db.kv_set("ia_ok_em", str(time.time()))
                log.info("IA voltou a responder")
            except Exception as e:
                db.kv_set("ia_falha_em", str(time.time()))
                log.warning("IA continua fora: %s", str(e)[:150])
        return 0
    feitos = 0
    for cid, e in sorted(d.items(), key=lambda x: x[1]["em"]):
        conv = db.get_conversa(cid)
        if time.time() - e["em"] > 48 * 3600 or (e.get("tentativas", 0) >= 30 and not e.get("grave")) or \
                conv["status"] in ("humano", "ignorado"):  # velho demais, ou a equipe assumiu nesse meio-tempo
            _ret_set(cid, None)
            db.kv_set(f"segurando:{cid}", "")
            log.info("Pendência de %s descartada (status %s, %s tentativas)", cid, conv["status"],
                     e.get("tentativas", 0))
            continue
        async with _locks.setdefault(cid, asyncio.Lock()):
            if cid not in _ret():
                continue  # o contato escreveu e já foi respondido
            ok = await _atender_seguro(cid, [])
        if not ok:
            atual = _ret().get(cid)
            if atual:
                _ret_set(cid, {**atual, "tentativas": atual.get("tentativas", 0) + 1})
            if atual is None or atual.get("grave"):
                await _segurar_os_outros()
                break  # IA fora: não insiste com os outros agora
            continue  # erro só deste contato: segue com os outros
        feitos += 1
    if feitos and settings().advogado_whatsapp and not _ret():
        try:
            await digisac.enviar_texto_numero(settings().advogado_whatsapp, (
                f"*A Dani voltou a responder.* Respondi {feitos} contato(s) que ficaram esperando durante a falha."))
        except Exception:
            log.exception("Falha ao avisar o advogado da volta da IA")
    return feitos


async def _montar_conteudo(msgs: list[dict]) -> tuple[list[dict], bool]:
    """Converte mensagens do WhatsApp em blocos para o Claude. Devolve (blocos, ultima_foi_audio)."""
    agora = datetime.now(ZoneInfo(settings().fuso)).strftime("%d/%m/%Y %H:%M, %A")
    blocos: list[dict] = [{"type": "text", "text": f"[recebido em {agora}]"}]
    ultima_audio = False
    for m in msgs:
        tipo = m.get("type")
        ultima_audio = tipo in ("audio", "ptt", "voice")
        if (ad := origem.contexto_anuncio(m)):
            blocos.append({"type": "text", "text": f"[o lead chegou clicando no anúncio patrocinado \"{ad['titulo']}\""
                                                   f": \"{ad['texto']}\". Não pergunte de qual anúncio veio.]"})
        if tipo in ("chat", "text") or (not tipo and m.get("text")):
            blocos.append({"type": "text", "text": m.get("text") or ""})
            continue
        arq = await digisac.baixar_arquivo(m)
        if arq is None:
            blocos.append({"type": "text", "text": f"[lead enviou {tipo} que não pôde ser aberto]"})
            continue
        dados, mime = arq
        mime = (mime or "").split(";")[0]
        if mime == "application/pdf" or mime in IMAGEM:
            ultima_audio = False
        if ultima_audio or mime.startswith("audio/"):
            ultima_audio = True
            txt = await audio.transcrever(dados, mime)
            if not txt and not settings().groq_api_key:
                log.warning("Áudio recebido de %s, mas GROQ_API_KEY não está configurada", m.get("contactId"))
            blocos.append({"type": "text", "text": f"[áudio do lead, transcrito]: {txt}" if txt else
                           "[lead mandou áudio que não foi possível ouvir: peça, com naturalidade, para escrever "
                           "ou mandar de novo]"})
        elif mime in IMAGEM:
            log.info("Imagem de %s: %s bytes, %s", m.get("contactId"), len(dados), imagens.medir(dados))
            blocos += imagens.blocos(dados, mime)
        elif mime == "application/pdf":
            blocos.append({"type": "document", "source": {"type": "base64", "media_type": mime,
                                                          "data": base64.b64encode(dados).decode()}})
        else:
            blocos.append({"type": "text", "text": f"[lead enviou arquivo {mime} não suportado]"})
        if m.get("text"):
            blocos.append({"type": "text", "text": m["text"]})
    return blocos, ultima_audio


def _miniatura(b: dict) -> bool:
    if not (isinstance(b, dict) and b.get("type") == "image"):
        return False
    try:
        tam = imagens.medir(base64.b64decode(b["source"]["data"]))
    except Exception:
        return False
    return bool(tam) and max(tam) <= 160


async def _trocar_miniaturas(cid: str, hist: list[dict], ids_agora: set) -> tuple[list[dict], list[dict]]:
    """Conversas antigas guardaram só a miniatura (72x72) das fotos do lead. Na próxima resposta, tira as miniaturas
    do histórico e manda junto as fotos originais (as 3 mais recentes). Acontece uma vez só por conversa."""
    if not any(_miniatura(b) for m in hist if isinstance(m.get("content"), list) for b in m["content"]):
        return hist, []
    try:
        msgs = await digisac.listar_mensagens(cid, 30)
    except Exception:
        msgs = []
    fotos = [m for m in (msgs if isinstance(msgs, list) else [])
             if not m.get("isFromMe") and m.get("type") == "image" and m.get("id") not in ids_agora][:3]
    blocos: list[dict] = []
    for m in reversed(fotos):  # da mais antiga para a mais nova
        arq = await digisac.baixar_arquivo(m, tentativas=2)
        if arq and arq[1] in IMAGEM:
            blocos += imagens.blocos(*arq)
    if blocos:
        blocos.insert(0, {"type": "text", "text": (
            "[sistema: as fotos que o lead mandou antes chegaram para você só como miniatura, por erro do sistema (já "
            f"corrigido). Abaixo, {len(fotos)} foto(s) na resolução original. Leia com atenção; se você pediu outra "
            "foto por não conseguir ler, peça desculpas de forma breve, sem culpar a imagem, e siga com os dados.]")})
    aviso = ("[foto do lead: a versão original vai na mensagem mais recente]" if blocos else
             "[foto do lead que não pôde ser aberta]")
    novo = [{**m, "content": [{"type": "text", "text": aviso} if _miniatura(b) else b for b in m["content"]]}
            if isinstance(m.get("content"), list) else m for m in hist]
    log.info("Conversa %s: miniaturas trocadas; %s foto(s) original(is) reenviada(s) à Dani", cid, len(fotos))
    return novo, blocos


async def _etiquetar_lead_anuncio(cid: str) -> dict:
    """Etiqueta do criativo bancário no Digisac (uma vez por contato), para medir o retorno do anúncio."""
    s = settings()
    if not s.tag_lead_anuncio or not s.digisac_token or db.kv_get(f"tag_anuncio:{cid}"):
        return {"ok": True, "pulado": True}
    r = await digisac.etiquetar(cid, s.tag_lead_anuncio)
    if r.get("ok"):
        db.kv_set(f"tag_anuncio:{cid}", "1")
    else:
        log.warning("Não consegui etiquetar %s como '%s': %s", cid, s.tag_lead_anuncio, r.get("passos"))
    return r


async def _anuncio_tardio(cid: str, conv: dict, forcar: bool = False) -> dict | None:
    """Procura no histórico do Digisac o anúncio patrocinado que trouxe o contato, caso o webhook não o tenha
    trazido (ou a conversa seja anterior a esta leitura). Uma vez por conversa. Devolve o anúncio, se achar."""
    if conv.get("fluxo") == "rcpcc" or (conv.get("origem") or "").startswith("anúncio patrocinado"):
        return None
    if conv.get("status") not in ("triagem", None) or (db.kv_get(f"ctwa:{cid}") and not forcar):
        return None
    if not settings().digisac_token:
        return None
    db.kv_set(f"ctwa:{cid}", "1")
    try:
        msgs = await digisac.listar_mensagens(cid, 50)
    except Exception:
        log.exception("Falha ao buscar histórico de %s para achar o anúncio", cid)
        return None
    for m in reversed(msgs if isinstance(msgs, list) else []):
        if m.get("isFromMe") or not (ad := origem.contexto_anuncio(m)):
            continue
        fluxo, motivo = origem.detectar({}, m)
        db.salvar_conversa(cid, fluxo=fluxo, origem=motivo)
        log.info("Contato %s -> fluxo %s (%s, achado no histórico)", cid, fluxo, motivo)
        if fluxo == "rcpcc":
            await _etiquetar_lead_anuncio(cid)
        return ad
    return None


async def _apresentar_equipe() -> int:
    """Número novo em EQUIPE_WHATSAPP: a Dani se apresenta a ele uma vez e já fica sabendo qual é o contato (assim
    a primeira ordem não se perde num chamado aberto). Roda ao subir o servidor (o Railway reinicia ao mudar a
    variável). Devolve quantos apresentou."""
    s = settings()
    if not s.comandos_advogado:
        return 0
    conhecidos = {comandos._ult8(m.get("numero")) for m in comandos.equipe().values()}
    feitos = 0
    for numero in comandos.numeros_equipe():
        if comandos._ult8(numero) in conhecidos or len(comandos._ult8(numero)) < 8:
            continue
        texto = (f"Oi! Aqui é a {s.nome_assistente}, assistente virtual do {s.nome_escritorio}. O "
                 f"{s.nome_tratamento_advogado} liberou este número para me dar as mesmas ordens que ele: é só "
                 "começar a mensagem com \"Dani\". Exemplos: \"Dani, prepara o contrato do Fulano\", \"Dani, no "
                 "contrato do Fulano, ele paga por boleto\", \"Dani, pode mandar pro Fulano assinar\".")
        try:
            r = await digisac.enviar_texto_numero(numero, texto)
        except Exception:
            log.exception("Falha ao apresentar a Dani ao número da equipe")
            continue
        if isinstance(r, dict) and r.get("contactId"):
            comandos.registrar_equipe(r["contactId"], numero)
            db.get_conversa(r["contactId"])
            db.salvar_conversa(r["contactId"], status="ignorado")  # nunca atendida como lead
            feitos += 1
            log.info("Número da equipe registrado (contato %s)", r["contactId"])
    return feitos


async def _comando_advogado(cid: str, msgs: list[dict]) -> None:
    conteudo, _ = await _montar_conteudo(msgs)
    try:
        await comandos.processar(cid, conteudo, db.get_conversa(cid).get("service_id"))
    except Exception:
        log.exception("Falha ao tratar a ordem do advogado")
        await digisac.enviar_texto(cid, "Não consegui fazer isso agora (falha técnica). Tente de novo em alguns "
                                        "minutos.", db.get_conversa(cid).get("service_id"))


async def _atender(cid: str, msgs: list[dict], nota_extra: str | None = None):
    s = settings()
    if s.comandos_advogado and comandos.eh_comandante(cid):
        return await _comando_advogado(cid, msgs)
    conv = db.get_conversa(cid)
    lead = db.get_lead(cid)
    acolher = s.contato_conhecido_modo == "acolher"
    eh_cliente = acolher and lead.get("_perfil") == "cliente"
    if conv["pausado_ate"] > time.time():
        _esperando_equipe(cid)
        log.info("Contato %s pausado (humano respondeu); robô calado", cid)
        return
    if await _anuncio_tardio(cid, conv):
        conv = db.get_conversa(cid)
    if conv["fluxo"] != "rcpcc" and s.outras_areas_modo == "silencio":
        return  # só atua em lead do criativo; o resto fica com a equipe
    contato = await digisac.get_contato(cid)
    nota_cliente = None
    if acolher and not eh_cliente and conv["status"] == "humano" and _sinal_forte_de_cliente(contato) \
            and not _eh_grupo(contato):
        # a equipe já atendeu e identificou como cliente (nome interno, pessoa vinculada ou observação)
        eh_cliente = True
        nota_cliente = _nota_cliente(contato, _contato_conhecido(contato))
        lead["_perfil"] = "cliente"
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    if eh_cliente and conv["status"] == "humano":
        # cliente que volta a escrever depois de um tempo sem a equipe falar: a Dani acolhe de novo.
        # (lead novo que a equipe assumiu continua fora de vez; chamado aberto com atendente cala a Dani no webhook)
        conv["status"] = "cliente"
        db.salvar_conversa(cid, status="cliente")
        log.info("Cliente %s voltou a escrever; Dani acolhe de novo", cid)
    # agendar_manual NÃO cala: o lead pergunta "como recebo o link?" e não pode ficar no vácuo.
    calar = ("humano", "fechado", "ignorado") + (("conhecido",) if s.contato_conhecido_modo == "silencio" else ())
    if conv["status"] in calar:
        if conv["status"] != "ignorado":
            _esperando_equipe(cid)  # se ninguém da equipe responder em 20 min, a Dani assume
        log.info("Contato %s com status %s; robô calado", cid, conv["status"])
        return  # equipe já está com o lead
    status_antes = conv["status"]
    if conv["status"] in ("encerrado", "conhecido"):
        conv["status"] = "triagem"  # voltou: nova triagem, mesmo histórico

    ctx = agent.Contexto(contact_id=cid, telefone=(contato.get("data") or {}).get("number")
                         or contato.get("number") or "", nome=contato.get("name") or "",
                         service_id=conv["service_id"])
    so_digitos = lambda x: "".join(ch for ch in str(x or "") if ch.isdigit())
    log.info("Contato %s: nome=%s numero=%s grupo=%s", cid, contato.get("name"), ctx.telefone, _eh_grupo(contato))
    if _eh_grupo(contato):
        db.salvar_conversa(cid, status="ignorado")
        log.info("Contato %s é um GRUPO; Dani não fala em grupos", cid)
        return
    proibidos = [n for n in [s.advogado_whatsapp, *comandos.numeros_equipe(), *s.lista("contatos_ignorados")]
                 if len(so_digitos(n)) >= 8]
    if len(so_digitos(ctx.telefone)) >= 8 and any(so_digitos(ctx.telefone)[-8:] == so_digitos(n)[-8:]
                                                  for n in proibidos):
        db.salvar_conversa(cid, status="ignorado")
        if s.advogado_whatsapp and so_digitos(ctx.telefone)[-8:] == so_digitos(s.advogado_whatsapp)[-8:]:
            db.kv_set("contato_advogado", cid)
            if s.comandos_advogado:
                return await _comando_advogado(cid, msgs)
        elif num := comandos.numero_da_equipe(ctx.telefone):  # equipe autorizada: ordens como o advogado
            comandos.registrar_equipe(cid, num, contato.get("name"))
            if s.comandos_advogado:
                return await _comando_advogado(cid, msgs)
        log.info("Contato %s (%s) está na lista de números ignorados; Dani não responde", cid, ctx.telefone)
        return

    sinais = _contato_conhecido(contato)
    if sinais and s.contato_conhecido_modo == "observar":
        log.info("OBSERVAR: contato %s seria tratado como conhecido (%s)", cid, ", ".join(sinais))
    if sinais and conv["fluxo"] != "rcpcc" and s.contato_conhecido_modo == "silencio":
        # cliente, parceiro ou pessoa já conhecida do escritório: a equipe atende como sempre
        db.salvar_conversa(cid, status="conhecido")
        log.info("Contato %s já é conhecido do escritório (%s); Dani não entra", cid, ", ".join(sinais))
        return
    primeira_vez = (status_antes == "triagem" and not conv["mensagens"]) or status_antes in ("encerrado", "conhecido")
    if acolher and sinais and (primeira_vez or eh_cliente or _sinal_forte_de_cliente(contato)) \
            and conv["status"] in ("triagem", "cliente"):
        if not eh_cliente:
            nota_cliente = _nota_cliente(contato, sinais)
            lead["_perfil"] = "cliente"
            db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
            log.info("Contato %s reconhecido como cliente/parceiro (%s); Dani acolhe sem funil", cid,
                     ", ".join(sinais))
        conv["status"] = "cliente"
        db.salvar_conversa(cid, status="cliente")

    conteudo, foi_audio = await _montar_conteudo(msgs)
    if nota_extra:
        conteudo.insert(1, {"type": "text", "text": nota_extra})
    if conv["fluxo"] == "rcpcc":
        nota_origem = (f"[sistema: lead veio do anúncio de revisão bancária ({conv['origem']}) - use o fluxo RCPCC. "
                       "O assunto já é dívida/contrato com banco: não pergunte de qual anúncio ou assunto veio.]")
    elif (conv["origem"] or "").startswith("anúncio patrocinado"):
        nota_origem = (f"[sistema: lead clicou no {conv['origem']}. Não é o anúncio de revisão bancária: aplique a "
                       "TRIAGEM DE ÁREAS partindo do assunto do anúncio, sem perguntar de qual anúncio veio.]")
    else:
        nota_origem = "[sistema: lead NÃO veio do anúncio de revisão bancária - aplique a TRIAGEM DE ÁREAS]"
    if lead.get("fechado_pelo_advogado"):
        if (nota_fora := comandos.nota_para_dani(db.get_lead(cid))):
            conteudo.insert(1, {"type": "text", "text": nota_fora})
            comandos.marcar_nota_informada(cid)
    elif not conv["mensagens"] or conv["origem"] != lead.get("_origem_informada"):
        conteudo.insert(1, {"type": "text", "text": nota_origem})
        lead = db.get_lead(cid); lead["_origem_informada"] = conv["origem"]
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    if nota_cliente:
        conteudo.insert(1, {"type": "text", "text": nota_cliente})
    elif primeira_vez and conv["status"] != "cliente" and (talvez := _na_lista_de_clientes(contato)):
        conteudo.insert(1, {"type": "text", "text": (
            "[sistema: o nome deste contato parece com o de cliente(s) do escritório "
            f"({'; '.join(talvez['clientes'])}), mas não dá para ter certeza. Acolha e, antes de qualquer pergunta "
            "de venda, pergunte com naturalidade se a pessoa já é cliente do escritório. Se for, chame "
            "`verificar_cliente` com o nome completo (ou o nome da empresa) e siga o MODO CLIENTE/PARCEIRO.]")})
    if (nota_validada := validacao.nota_para_dani(db.get_lead(cid))):
        conteudo.insert(1, {"type": "text", "text": nota_validada})
        lead = db.get_lead(cid); lead["_proposta_validada_informada"] = True
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    if conv["status"] == "triagem" and not eh_cliente and (nota_desc := agent.nota_descartado(db.get_lead(cid))):
        conteudo.insert(1, {"type": "text", "text": nota_desc})
    if conv["followups"]:
        conteudo.insert(1, {"type": "text", "text": "[nota do sistema: antes desta mensagem você enviou "
                            f"{conv['followups']} lembrete(s) automático(s) porque o lead tinha sumido]"})

    historico_antes, fotos = await _trocar_miniaturas(cid, conv["mensagens"], {m.get("id") for m in msgs})
    conteudo += fotos
    texto, historico = await agent.responder(ctx, historico_antes, conteudo)
    calado = calar
    if db.get_conversa(cid)["status"] in calado:
        # alguém da equipe entrou na conversa enquanto a Dani pensava: ela não envia nada
        log.info("Equipe entrou em %s durante a resposta; Dani descartou a resposta", cid)
        return
    if texto:
        enviado_audio = False
        if foi_audio and audio.audio_disponivel() and len(texto) < 600:
            mp3 = await audio.sintetizar(texto)
            if mp3:
                await digisac.enviar_audio(cid, mp3, conv["service_id"])
                enviado_audio = True
        if not enviado_audio:
            for parte in _quebrar(texto):
                if db.get_conversa(cid)["status"] in calado and not ctx.status_novo:
                    log.info("Equipe entrou em %s no meio do envio; Dani parou", cid)
                    break
                await digisac.enviar_texto(cid, parte, conv["service_id"])
                await asyncio.sleep(1.2)

    # relê o status: se a equipe entrou durante o envio, não sobrescreve com o status antigo
    atual = db.get_conversa(cid)["status"]
    if atual == status_antes and conv["status"] != status_antes:
        # voltou do encerrado: segue em triagem (antes ficava "encerrado" para sempre: sem lembretes, e a repescagem
        # contava quem respondeu como "não respondeu" e fechava o chamado no meio da conversa)
        atual = conv["status"]
    novo = atual if atual in calado and not ctx.status_novo else (ctx.status_novo or atual)
    extra = {}
    if novo == "humano" and atual != "humano":
        # a Dani acabou de passar para a equipe: não responde ao "obrigado" nem volta antes da pausa
        extra["pausado_ate"] = time.time() + _pausa_horas(cid) * 3600
    # a Dani acabou de transferir: o relógio dos 20 min começa (se ninguém da equipe aparecer, ela retoma)
    extra["aguardando_desde"] = time.time() if novo == "humano" and atual != "humano" else 0
    db.salvar_conversa(cid, mensagens=historico, status=novo,
                       ultimo_contato=time.time(), followups=0, followup_em=0, **extra)
    if "encerrar" in ctx.eventos:
        await digisac.encerrar_ticket(cid)
    if novo in (*followup.COM_ALERTA, "encerrado") and not eh_cliente:
        await _descartar_se_fora_do_escopo(cid, texto, "encerrar" in ctx.eventos)


def _sem_pergunta_pendente(historico: list[dict]) -> bool:
    """A última mensagem da Dani é curta e não pergunta nada."""
    for m in reversed(historico or []):
        if m.get("role") != "assistant":
            continue
        blocos = m["content"] if isinstance(m.get("content"), list) else [{"type": "text", "text": m.get("content")}]
        texto = " ".join(str(b.get("text") or "") for b in blocos if b.get("type") == "text").strip()
        if texto:
            return len(texto) < 80 and "?" not in texto
    return False


_DISPENSA = re.compile(r"seu caso (est[aá] )?fora do (nosso )?escopo|fora do nosso escopo de trabalho", re.I)


def _dispensada_no_historico(historico: list[dict]) -> bool:
    """A Dani já mandou a mensagem de "seu caso está fora do nosso escopo" nesta conversa."""
    for m in historico or []:
        if m.get("role") != "assistant":
            continue
        blocos = m["content"] if isinstance(m.get("content"), list) else [{"type": "text", "text": m.get("content")}]
        if any(b.get("type") == "text" and _DISPENSA.search(str(b.get("text") or "")) for b in blocos):
            return True
    return False


def _ja_disse_escopo(historico: list[dict]) -> bool:
    """A Dani já mandou a mensagem de fora do escopo nesta conversa (só o que ela escreveu, não as notas)."""
    for m in historico or []:
        if m.get("role") != "assistant":
            continue
        blocos = m["content"] if isinstance(m.get("content"), list) else [{"type": "text", "text": m.get("content")}]
        if any(b.get("type") == "text" and "escopo" in str(b.get("text") or "").lower() for b in blocos):
            return True
    return False


async def _descartar_se_fora_do_escopo(cid: str, texto: str | None, ja_encerrou: bool) -> bool:
    """Dívida abaixo do mínimo: a conversa acaba aqui mesmo que a Dani esqueça de chamar encerrar_atendimento.
    Sem lembretes, sem repescagem, chamado fechado. Se o lead voltar, ela recebe a nota de lead descartado."""
    lead = db.get_lead(cid)
    if texto and _DISPENSA.search(texto) and lead.get("_perfil") not in ("cliente", "parceiro") \
            and not lead.get("fechado_pelo_advogado") and db.get_conversa(cid)["status"] != "humano":
        lead["_descartado"] = lead.get("_descartado") or {"em": time.time(), "motivo": "mensagem de fora do escopo"}
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    total = max(float(lead.get("valor_divida_atual") or 0), float(lead.get("valor_financiado") or 0))
    if lead.get("_descartado") and total and not honorarios.abaixo_do_minimo(total) \
            and not (texto and _DISPENSA.search(texto)):
        lead.pop("_descartado")  # informou um total que passa do mínimo: volta ao funil
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    divida = agent.fora_do_escopo(lead)
    if not divida and lead.get("_descartado"):
        db.salvar_conversa(cid, status="encerrado", followups=followup.TOTAL, followup_em=time.time())
        if not ja_encerrou:
            log.info("Contato %s dispensado: conversa encerrada (%s)", cid, await _fechar_chamado_da_dani(cid))
        return True
    if not divida:
        if lead.pop("_fora_do_escopo", None) is not None:  # informou um total maior: volta ao funil normal
            db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
        return False
    marca = lead.get("_fora_do_escopo") or {"em": time.time()}
    marca["divida"] = divida
    marca["avisado"] = bool(marca.get("avisado") or ja_encerrou or "escopo" in (texto or "").lower()
                            or _ja_disse_escopo(db.get_conversa(cid)["mensagens"]))
    lead["_fora_do_escopo"] = marca
    db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    db.salvar_conversa(cid, status="encerrado", followups=followup.TOTAL, followup_em=time.time())
    if not ja_encerrou:
        log.info("Contato %s fora do escopo (dívida %s): conversa encerrada (%s)", cid, divida,
                 await _fechar_chamado_da_dani(cid))
    return True


def _esperando_equipe(cid: str) -> None:
    """Contato escreveu e quem responde é a equipe: marca desde quando ele espera (só a 1ª mensagem conta)."""
    if not (db.get_conversa(cid).get("aguardando_desde") or 0):
        db.salvar_conversa(cid, aguardando_desde=time.time())


_SO_AGRADECIMENTO = re.compile(
    r"^[\W_]*((ok|okay|blz|beleza|obrigad[oa]s?|obg|muito obrigad[oa]|valeu|vlw|certo|t[aá] bom|t[aá] certo|entendi|"
    r"combinado|perfeito|show|top|fico no aguardo|aguardo|de nada)[\W_]*)*$", re.I)


def _so_agradecimento(m: dict) -> bool:
    """Mensagem que não pede resposta ("ok", "obrigado", emoji, figurinha)."""
    if m.get("type") == "sticker":
        return True
    if m.get("type") not in ("chat", "text", None):
        return False
    return bool(_SO_AGRADECIMENTO.match((m.get("text") or "").strip()))


def _transcricao(msgs: list[dict], dani: str | None) -> str:
    """Conversa recente (do Digisac, da mais nova para a mais antiga) em texto, da mais antiga para a mais nova."""
    linhas = []
    for x in reversed(msgs[:15]):
        quem = ("contato" if not x.get("isFromMe") else "Dani" if dani and x.get("userId") == dani else "equipe")
        marca = comandos._MARCAS.get(x.get("type"), "")
        texto = (x.get("text") or "").strip().replace("\n", " ")[:300]
        quando = comandos._quando(x.get("timestamp") or x.get("createdAt"))
        linhas.append(" ".join(p for p in (quando, f"{quem}:", marca, texto) if p))
    return "\n".join(linhas)


async def _loop_assumir():
    """A cada minuto: quem está esperando a equipe há mais de 20 min passa a ser atendido pela Dani."""
    while True:
        try:
            await _rodar_assumir()
        except Exception:
            log.exception("Erro na regra dos 20 minutos")
        await asyncio.sleep(60)


async def _rodar_assumir() -> int:
    s = settings()
    if not s.assumir_apos_minutos:
        return 0
    n = 0
    for c in db.aguardando_equipe(time.time() - s.assumir_apos_minutos * 60):
        try:
            n += await _dani_assume(c["contact_id"])
        except Exception:
            log.exception("Dani não conseguiu assumir %s", c["contact_id"])
            db.salvar_conversa(c["contact_id"], aguardando_desde=0)  # não fica tentando para sempre
    return n


async def _dani_assume(cid: str) -> int:
    """Ninguém da equipe respondeu o contato em 20 min (ou não apareceu depois da transferência): a Dani assume.
    Devolve 1 se assumiu, 0 se não precisava (a equipe respondeu, foi só um "obrigado", etc.)."""
    async with _locks.setdefault(cid, asyncio.Lock()):
        conv = db.get_conversa(cid)
        desde = conv.get("aguardando_desde") or 0
        if not desde:
            return 0
        if conv["status"] == "ignorado" or comandos.eh_comandante(cid):
            db.salvar_conversa(cid, aguardando_desde=0)
            return 0
        msgs = await digisac.listar_mensagens(cid, 25)
        if not isinstance(msgs, list):
            return 0  # Digisac fora: tenta no próximo minuto
        dani = db.kv_get("dani_user_id")
        reais = [x for x in msgs if x.get("type") != "ticket" and not x.get("isComment")]
        pendentes = []
        for x in reais:  # da mais nova para a mais antiga, até a última mensagem nossa (resposta automática não conta)
            if x.get("isFromMe") and not x.get("isFromBot"):
                break
            if not x.get("isFromMe"):
                pendentes.append(x)
        pendentes.reverse()
        ultima_nossa = next((x for x in reais if x.get("isFromMe") and not x.get("isFromBot")), None)
        if not pendentes:
            if ultima_nossa is not None and (not dani or ultima_nossa.get("userId") != dani):
                db.salvar_conversa(cid, aguardando_desde=0)  # a equipe respondeu (o aviso do Digisac se perdeu)
                return 0
            # a Dani transferiu e ninguém apareceu: ela retoma, no máximo uma vez por dia sem o contato escrever
            if time.time() - float(db.kv_get(f"assumiu_sem_pergunta:{cid}") or 0) < 86400:
                db.salvar_conversa(cid, aguardando_desde=0)
                return 0
            db.kv_set(f"assumiu_sem_pergunta:{cid}", str(time.time()))
        elif all(_so_agradecimento(x) for x in pendentes):
            db.salvar_conversa(cid, aguardando_desde=0)  # "ok", "obrigado": não pede resposta
            return 0
        minutos = round((time.time() - desde) / 60)
        lead = db.get_lead(cid)
        cliente = lead.get("_perfil") in ("cliente", "parceiro") or conv["status"] in ("fechado", "cliente",
                                                                                       "conhecido")
        pergunta = ("responda o que o contato mandou por último" if pendentes else
                    "o contato não escreveu de novo: retome de onde parou, numa mensagem curta, oferecendo adiantar "
                    "o atendimento")
        nota = (f"[sistema: o contato está há {minutos} min esperando a equipe e ninguém respondeu. Pela regra do "
                "escritório, você ASSUME a conversa agora. Conversa recente no WhatsApp (inclui o que a equipe "
                f"escreveu, que você não viu):\n{_transcricao(reais, dani)}\n"
                f"Como agir: {pergunta}. Se ainda não se apresentou nesta conversa, diga que é a "
                f"{settings().nome_assistente}, assistente virtual do escritório, e que vai ajudar enquanto a equipe "
                "termina outro atendimento. Nunca diga que a equipe esqueceu, sumiu ou demorou. Não contradiga nem "
                "refaça o que a equipe já disse ou combinou: valores, prazos e decisões que a equipe tratou, anote e "
                "diga que a equipe confirma. Se pela conversa for cliente do escritório (processo ou caso em "
                "andamento), siga o MODO CLIENTE/PARCEIRO.]")
        db.salvar_conversa(cid, status="cliente" if cliente else "triagem", pausado_ate=0, aguardando_desde=0,
                           followups=0, followup_em=0)
        db.kv_set(f"dani_assumiu:{cid}", str(time.time()))
        ids = {x.get("id") for x in pendentes}
        pendentes += [x for x in _pendentes.pop(cid, []) if x.get("id") not in ids]
        log.info("Regra dos %s min: Dani assumiu %s (esperando há %s min, %s mensagem(ns) sem resposta)",
                 settings().assumir_apos_minutos, cid, minutos, len(pendentes))
        await _atender_seguro(cid, pendentes, nota_extra=nota)
        return 1


def _pausa_horas(cid: str) -> int:
    s = settings()
    return s.pausa_cliente_horas if db.get_lead(cid).get("_perfil") == "cliente" else s.pausa_humano_horas


def _nota_cliente(c: dict, sinais: list[str]) -> str:
    """Nota para a Dani quando o contato já é conhecido do escritório."""
    from . import processos
    partes = [f"[sistema: CONTATO JÁ CONHECIDO do escritório ({', '.join(sinais)}). Use o MODO CLIENTE/PARCEIRO; "
              "esta nota prevalece sobre a nota de origem.",
              f"Nome no WhatsApp: {c.get('name') or 'não informado'}."]
    if c.get("internalName"):
        partes.append(f"Nome interno no escritório: {c['internalName']} (uso interno: serve para você entender quem "
                      "é; NUNCA mostre ao contato; cumprimente só pelo primeiro nome).")
    obs = c.get("note") or ""
    ficha = clientes.por_telefone((c.get("data") or {}).get("number") or c.get("number"))
    if processos.andamento_da_equipe(obs) or processos.numeros_cnj(obs) or (ficha and ficha.get("processos")):
        partes.append("Há andamento anotado pela equipe: se a pessoa pedir notícia do caso, use "
                      "`consultar_andamento`.")
    return " ".join(partes) + "]"


def _na_lista_de_clientes(c: dict) -> dict | None:
    """Confere o telefone (planilha do Astrea) e depois o nome do WhatsApp e o nome interno no cadastro."""
    ficha = clientes.por_telefone((c.get("data") or {}).get("number") or c.get("number"))
    if ficha:
        return {"forca": "forte", "clientes": [ficha["nome"]], "por": "telefone"}
    achados = [r for r in (clientes.reconhecer(c.get("internalName")), clientes.reconhecer(c.get("name"))) if r]
    return next((r for r in achados if r["forca"] == "forte"), achados[0] if achados else None)


def _sinal_forte_de_cliente(c: dict) -> bool:
    """Sinais que a equipe coloca de propósito. 'Salvo na agenda' e 'atendente fixo' não bastam: lead em
    negociação também fica salvo, e a Dani não pode voltar a uma conversa que a equipe está conduzindo."""
    lista = _na_lista_de_clientes(c)
    return bool(c.get("internalName") or c.get("personId") or (c.get("note") or "").strip()
                or (lista and lista["forca"] == "forte"))


def _contato_conhecido(c: dict) -> list[str]:
    """Sinais do Digisac de que o contato já tem relação com o escritório (cliente, parceiro, conhecido)."""
    sinais = []
    if c.get("internalName"):
        sinais.append(f"nome interno '{c['internalName']}'")
    if c.get("personId"):
        sinais.append("vinculado a uma pessoa no Digisac")
    if c.get("defaultUserId") and c.get("defaultUserId") != db.kv_get("dani_user_id"):
        sinais.append("tem atendente fixo")
    if c.get("isMyContact"):
        sinais.append("salvo na agenda do celular do escritório")
    if (c.get("note") or "").strip():
        sinais.append("tem observação da equipe no Digisac")
    lista = _na_lista_de_clientes(c)
    if lista and lista.get("por") == "telefone":
        sinais.append(f"telefone cadastrado no Astrea para o cliente '{lista['clientes'][0]}'")
    elif lista and lista["forca"] == "forte":
        sinais.append(f"nome bate com o cliente '{lista['clientes'][0]}' do cadastro do escritório")
    return sinais


def _eh_grupo(d: dict) -> bool:
    """Mensagem ou contato de grupo do WhatsApp (o formato varia conforme a versão do Digisac)."""
    if not isinstance(d, dict):
        return False
    contato = d.get("contact") if isinstance(d.get("contact"), dict) else {}
    interno = d.get("data") if isinstance(d.get("data"), dict) else {}
    if d.get("isGroup") or contato.get("isGroup"):
        return True
    if "groupSettings" in interno or "isOnGroup" in interno:  # campos que o Digisac só põe em grupos
        return True
    if interno.get("number") and _eh_grupo({"number": interno["number"]}):
        return True
    ids = " ".join(str(x or "") for x in (d.get("idFromService"), d.get("number"), contato.get("idFromService"),
                                          contato.get("number")))
    if "@g.us" in ids or __import__("re").search(r"\d{10,}-\d{6,}", ids):
        return True
    # telefone tem no máximo 15 dígitos (padrão internacional); grupos aparecem como 120363... com 18 dígitos
    for x in (d.get("number"), contato.get("number"), d.get("idFromService"), contato.get("idFromService")):
        dig = "".join(ch for ch in str(x or "").split("@")[0] if ch.isdigit())
        if len(dig) > 15 or (dig.startswith("120363") and len(dig) >= 16):
            return True
    return False


def _quebrar(texto: str) -> list[str]:
    """Separa parágrafos em mensagens, como uma pessoa digitando no WhatsApp."""
    partes = [p.strip() for p in texto.split("\n\n") if p.strip()]
    return partes[:4] if len(partes) <= 4 else partes[:3] + ["\n\n".join(partes[3:])]


async def _loop_followup():
    """Reengaja leads RCPCC que pararam de responder (régua em app/followup.py)."""
    from pathlib import Path
    import mimetypes
    pasta = Path(__file__).resolve().parent.parent / "knowledge" / "materiais"
    while True:
        try:
            await _rodar_followups(pasta, mimetypes)
        except Exception:
            log.exception("Erro no follow-up")
        await asyncio.sleep(300)


async def _rodar_followups(pasta, mimetypes) -> int:
    s = settings()
    agora = time.time()
    hora = datetime.now(ZoneInfo(s.fuso)).hour
    if not (followup.INICIO_JANELA <= hora < followup.FIM_JANELA):
        return 0
    if ia_fora():  # a Dani não conseguiria responder quem voltar: lembrete espera a IA
        return 0
    enviados = 0
    for c in db.conversas_com_regua_acabada(followup.COM_ALERTA, followup.TOTAL):
        # régua acabou sem fechar o chamado (Digisac recusou, lembrete pulado...): fecha agora
        log.info("Chamado de %s ficou aberto depois da régua; fechando", c["contact_id"])
        await _encerrar_por_silencio(c)
    for c in db.conversas_em_silencio(followup.STATUS_COM_FOLLOWUP, followup.TOTAL):
        n = c["followups"]
        if n == 0 and c["status"] in followup.COM_ALERTA and agora - c["ultimo_contato"] > 3 * 24 * 3600:
            n = followup.TOTAL - 1  # sumiu há dias: não pergunta "viu minha mensagem?", vai direto à despedida
        lead = db.get_lead(c["contact_id"])
        if c["status"] in followup.COM_ALERTA and not agent.descartado(lead) \
                and _dispensada_no_historico(db.get_conversa(c["contact_id"])["mensagens"]) \
                and lead.get("_perfil") not in ("cliente", "parceiro") and not lead.get("fechado_pelo_advogado"):
            lead["_descartado"] = {"em": agora, "motivo": "mensagem de fora do escopo (histórico)"}
            db.salvar_lead(c["contact_id"], lead, lead.get("_score"), lead.get("_classificacao"))
        if c["status"] in followup.COM_ALERTA and agent.descartado(lead):
            # caso fora do escopo: nada de lembrete perguntando a dívida de novo
            await _descartar_se_fora_do_escopo(c["contact_id"], None, False)
            continue
        if c["status"] == "triagem" and _sem_pergunta_pendente(db.get_conversa(c["contact_id"])["mensagens"]):
            # a última fala da Dani foi só cordialidade ("Amém!", "de nada"): sem lembretes, mas o chamado fecha
            db.salvar_conversa(c["contact_id"], followups=followup.TOTAL, followup_em=agora)
            await _encerrar_por_silencio(c)
            continue
        quando = followup.proximo_envio(n, c["ultimo_contato"], c["followup_em"] or 0, s.fuso)
        if quando is None or quando > agora:
            continue
        texto, material = followup.mensagem(c["status"], n, lead.get("nome") or "", lead, c.get("fluxo"))
        await asyncio.sleep(3)  # não dispara tudo de uma vez
        try:  # um lead com erro não pode travar a fila dos outros
            await digisac.enviar_texto(c["contact_id"], texto, c["service_id"])
        except Exception:
            if agora - c["ultimo_contato"] > 23 * 3600:
                # API oficial da Meta recusa mensagem livre fora da janela de 24h: encerra a régua deste lead
                log.warning("Follow-up %s/%s recusado para %s (provável janela de 24h da API oficial); régua "
                            "encerrada", n + 1, followup.TOTAL, c["contact_id"])
                db.salvar_conversa(c["contact_id"], followups=followup.TOTAL, followup_em=agora)
            else:
                log.exception("Follow-up %s/%s falhou para %s; nova tentativa no próximo ciclo",
                              n + 1, followup.TOTAL, c["contact_id"])
            continue
        if material:
            arquivos = [f for f in sorted(pasta.glob(f"{material}*")) if f.is_file()] if pasta.exists() else []
            for f in (arquivos or materiais.listar(material))[:2]:
                try:
                    await digisac.enviar_arquivo(c["contact_id"], f.read_bytes(),
                                                 mimetypes.guess_type(f.name)[0] or "application/octet-stream",
                                                 f.name, c["service_id"])
                except Exception:
                    log.exception("Falha ao enviar material %s para %s", f.name, c["contact_id"])
        db.salvar_conversa(c["contact_id"], followups=n + 1, followup_em=agora)
        log.info("Follow-up %s/%s enviado para %s (%s)", n + 1, followup.TOTAL, c["contact_id"], c["status"])
        enviados += 1
        if n + 1 >= followup.TOTAL:  # despedida enviada: tira o chamado da fila
            await _encerrar_por_silencio(c)
    return enviados


async def _fechar_chamado_da_dani(cid: str) -> str:
    """Encerra o chamado no Digisac se ele não estiver com alguém da equipe. Devolve o que aconteceu."""
    try:
        t = await digisac.ticket_atual(cid)
    except Exception as e:
        log.warning("Não consegui ver o chamado de %s: %s", cid, e)
        return "erro"
    if t is None:
        return "sem_chamado"
    dono = t.get("userId")
    if dono and dono != db.kv_get("dani_user_id"):
        return "com_atendente"
    await digisac.encerrar_ticket(cid)
    return "encerrado"


async def _encerrar_por_silencio(c: dict) -> None:
    """Depois do último follow-up sem resposta. Se o lead voltar a escrever, a Dani retoma de onde parou."""
    s, cid = settings(), c["contact_id"]
    if c["status"] == "coleta_dados":  # cliente que o advogado fechou: não vira "encerrado", e o advogado sabe
        if s.advogado_whatsapp:
            nome = db.get_lead(cid).get("nome") or "cliente"
            try:
                await digisac.enviar_texto_numero(s.advogado_whatsapp, (
                    f"*Cliente não mandou os dados do contrato*\n{nome}: {followup.TOTAL} lembretes sem resposta. "
                    "Tirei o chamado da fila; se ele responder, eu retomo."))
            except Exception:
                log.exception("Falha ao avisar o advogado sobre %s", cid)
    else:
        db.salvar_conversa(cid, status="encerrado")
    r = await _fechar_chamado_da_dani(cid)
    log.info("Régua terminou para %s (%s): chamado %s", cid, c["status"], r)


# Repescagem da fila (/repescagem): kv "repescagem" = {contact_id: {"fase": "fila"|"enviado"|"pulado", ...}}
REPESCAGEM_ESPERA = 24 * 3600   # da mensagem de alerta até encerrar o chamado de quem não respondeu
REPESCAGEM_INTERVALO = (25, 45)  # segundos entre um envio e outro (não parecer disparo em massa ao WhatsApp)


def _rep() -> dict:
    try:
        return json.loads(db.kv_get("repescagem") or "{}")
    except ValueError:
        return {}


def _rep_set(cid: str, valor: dict | None) -> None:
    """Lê, altera e grava de uma vez (sem await no meio): o endpoint e o loop mexem na mesma lista."""
    d = _rep()
    if valor is None:
        d.pop(cid, None)
    else:
        d[cid] = valor
    db.kv_set("repescagem", json.dumps(d))


def _rep_resumo() -> dict:
    from collections import Counter
    d = _rep()
    agora = time.time()
    enviados = [e["em"] for e in d.values() if e.get("fase") == "enviado"]
    return {"aguardando_envio": sum(1 for e in d.values() if e.get("fase") == "fila"),
            "enviados_aguardando_24h": len(enviados),
            "proximo_encerramento_em_horas": round((min(enviados) + REPESCAGEM_ESPERA - agora) / 3600, 1)
            if enviados else None,
            "pulados": dict(Counter(e.get("motivo") for e in d.values() if e.get("fase") == "pulado")),
            "encerrados": int(db.kv_get("repescagem_encerrados") or 0),
            "responderam": int(db.kv_get("repescagem_responderam") or 0)}


def _candidatos_repescagem(dias: float) -> list[dict]:
    """Leads parados na fila da Dani. Fica de fora: cliente ou parceiro do escritório e reunião já marcada."""
    agora = time.time()
    out = []
    for c in db.conversas_paradas(followup.COM_ALERTA, agora - dias * 86400):
        lead = db.get_lead(c["contact_id"])
        if lead.get("_perfil") in ("cliente", "parceiro") or agent.descartado(lead):
            continue
        if (c.get("reuniao_inicio") or 0) > agora:
            continue
        out.append(c)
    return sorted(out, key=lambda c: c["ultimo_contato"])  # os mais antigos primeiro


async def _motivo_para_pular(cid: str, e: dict, conv: dict) -> str | None:
    """Confere na hora do envio: a conversa pode ter andado desde que entrou na lista."""
    if conv["status"] not in followup.COM_ALERTA or conv["ultimo_contato"] != e.get("parado_desde"):
        return "conversa_andou"
    if conv["pausado_ate"] > time.time():
        return "equipe_atendendo"
    try:
        t = await digisac.ticket_atual(cid)
    except Exception:
        return "erro_digisac"
    if t is None:
        return "sem_chamado_aberto"
    if t.get("userId") and t["userId"] != db.kv_get("dani_user_id"):
        return "com_atendente"
    msgs = await digisac.listar_mensagens(cid, 8)
    ultima = next((m for m in (msgs if isinstance(msgs, list) else []) if m.get("type") != "ticket"), None)
    if ultima is not None and not ultima.get("isFromMe"):
        return "lead_escreveu_por_ultimo"  # mensagem do lead sem resposta: precisa de resposta, não de despedida
    dani = db.kv_get("dani_user_id")
    if ultima is not None and dani and ultima.get("userId") != dani:
        return "equipe_falou_por_ultimo"  # alguém do escritório conversou (pode ser cliente): não é lead da Dani
    return None


async def _rodar_repescagem() -> str | None:
    """Um passo: encerra quem já passou das 24h sem responder e manda a mensagem de alerta a UM lead da lista."""
    d = _rep()
    if not d:
        return None
    agora = time.time()
    for cid, e in d.items():
        if e.get("fase") != "enviado" or agora - e["em"] < REPESCAGEM_ESPERA:
            continue
        conv = db.get_conversa(cid)
        if cid in _ret():  # escreveu durante uma falha da IA: vai ser respondido, não encerra
            conv = {**conv, "status": "respondeu"}
        if conv["status"] == "encerrado":  # não respondeu (se respondesse, o webhook teria tirado do encerrado)
            r = await _fechar_chamado_da_dani(cid)
            if r == "erro" and e.get("tentativas", 0) < 5:
                _rep_set(cid, {**e, "tentativas": e.get("tentativas", 0) + 1})
                continue
            db.kv_set("repescagem_encerrados", str(int(db.kv_get("repescagem_encerrados") or 0) + 1))
            log.info("Repescagem: %s sem resposta em 24h; chamado %s", cid, r)
        else:
            db.kv_set("repescagem_responderam", str(int(db.kv_get("repescagem_responderam") or 0) + 1))
            log.info("Repescagem: %s respondeu (status %s); segue com a Dani", cid, conv["status"])
        _rep_set(cid, None)
    hora = datetime.now(ZoneInfo(settings().fuso)).hour
    if not (followup.INICIO_JANELA <= hora < followup.FIM_JANELA) or ia_fora():
        return None
    fila = sorted(((cid, e) for cid, e in _rep().items() if e.get("fase") == "fila"),
                  key=lambda x: x[1].get("parado_desde") or 0)
    if not fila:
        return None
    cid, e = fila[0]
    conv = db.get_conversa(cid)
    motivo = await _motivo_para_pular(cid, e, conv)
    if motivo == "erro_digisac" and e.get("tentativas", 0) < 3:
        _rep_set(cid, {**e, "tentativas": e.get("tentativas", 0) + 1})
        return "erro"
    if motivo:
        _rep_set(cid, {**e, "fase": "pulado", "motivo": motivo})
        log.info("Repescagem: %s pulado (%s)", cid, motivo)
        return "pulado"
    lead = db.get_lead(cid)
    primeiro = (lead.get("nome") or "").strip().split(" ")[0]
    texto, qual = followup.despedida(lead, conv["status"], primeiro)
    try:
        await digisac.enviar_texto(cid, texto, conv["service_id"])
    except Exception:
        log.exception("Repescagem: falha ao enviar para %s", cid)
        _rep_set(cid, {**e, "fase": "pulado", "motivo": "envio_falhou"})
        return "pulado"
    # encerrado no sistema da Dani já agora (sem mais follow-ups); o chamado no Digisac fica aberto 24h esperando
    db.salvar_conversa(cid, status="encerrado", followups=followup.TOTAL, followup_em=agora)
    _rep_set(cid, {"fase": "enviado", "em": agora, "qual": qual, "status_antes": conv["status"]})
    log.info("Repescagem: alerta (%s) enviado para %s", qual, cid)
    return "enviado"


async def _loop_repescagem():
    import random
    while True:
        try:
            r = await _rodar_repescagem()
        except Exception:
            log.exception("Erro na repescagem")
            r = None
        await asyncio.sleep(random.uniform(*REPESCAGEM_INTERVALO) if r in ("enviado", "pulado") else 60)


async def _enviar_ou_alertar(r: dict, texto: str, hora: str) -> None:
    """Envia ao lead. Se o WhatsApp recusar (API oficial fora da janela de 24h), avisa o advogado."""
    try:
        await digisac.enviar_texto(r["contact_id"], texto, r["service_id"])
    except Exception:
        log.warning("Lembrete recusado para %s; avisando advogado", r["contact_id"])
        lead = db.get_lead(r["contact_id"])
        if settings().advogado_whatsapp:
            try:
                await digisac.enviar_texto_numero(
                    settings().advogado_whatsapp,
                    f"*Lembrete de reunião NÃO enviado* (WhatsApp bloqueou: lead sem responder há mais de 24h).\n"
                    f"Lead: {lead.get('nome') or r['contact_id']} - reunião às {hora}.\n"
                    f"Mande o link manualmente ou ligue para ele. Mensagem: {texto}")
            except Exception:
                log.exception("Falha ao avisar advogado do lembrete")


async def _loop_cobranca():
    """De hora em hora: lembretes de pagamento (2 dias antes, no dia, 3 e 7 dias depois) e alerta de atraso."""
    while True:
        try:
            if asaas.configurado():
                await asaas.conferir_cobrancas()
        except Exception:
            log.exception("Falha na cobrança dos honorários")
        await asyncio.sleep(3600)


async def _loop_zapsign():
    """Confere de 10 em 10 minutos se os clientes assinaram no ZapSign."""
    while True:
        try:
            if zapsign.configurado():
                await assinatura.verificar_assinaturas()
        except Exception:
            log.exception("Falha no acompanhamento das assinaturas")
        await asyncio.sleep(600)


async def _loop_lembrete_reuniao():
    """Anti no-show: lembrete 2h antes e link 15 min antes da reunião."""
    while True:
        try:
            s = settings()
            tz = ZoneInfo(s.fuso)
            agora = time.time()
            for r in db.reunioes_proximas():
                ini = r["reuniao_inicio"]
                hora = datetime.fromtimestamp(ini, tz).strftime("%H:%M")
                nome = (db.get_lead(r["contact_id"]).get("nome") or "").split(" ")[0]
                nome = f", {nome}" if nome else ""
                if r["reuniao_avisos"] == 0 and ini - agora <= 2 * 3600 and ini - agora > 15 * 60:
                    await _enviar_ou_alertar(r, f"Oi{nome}! Passando para lembrar da nossa reunião online hoje às "
                                             f"{hora} com o advogado. Está confirmado?", hora)
                    db.salvar_conversa(r["contact_id"], reuniao_avisos=1)
                elif ini - agora <= 15 * 60:
                    link = s.link_reuniao_online or "(a equipe envia o link em instantes)"
                    await _enviar_ou_alertar(r, f"Oi{nome}, nossa reunião começa às {hora}. É só clicar no link: "
                                             f"{link}", hora)
                    db.salvar_conversa(r["contact_id"], reuniao_avisos=2)
        except Exception:
            log.exception("Erro no lembrete de reunião")
        await asyncio.sleep(60)
