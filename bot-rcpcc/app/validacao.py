"""Honorários validados pelo advogado, caso a caso, para dívidas acima do limite de fechamento pelo WhatsApp.

1. A Dani transfere o lead (dívida acima do limite) e o aviso ao advogado traz um link "Validar honorários".
2. O link abre uma página com o resumo do caso e três campos: honorário inicial, parcelas e % de êxito. Abrir não muda
   nada (o WhatsApp abre links para gerar a prévia); só o botão envia.
3. Validado: a Dani manda ao lead a proposta em PDF com esses valores, a conversa volta para ela (etapa de oferta) e
   ela segue até o fechamento, com contrato e aprovação normais, já com os valores validados.
"""
from __future__ import annotations

import html
import json
import logging
import secrets
import time

from . import assinatura, db, digisac, documentos, honorarios
from .config import settings

log = logging.getLogger("validacao")

VALIDADE = 7 * 24 * 3600   # o link vale 7 dias
PARCELAS_MAX = 24
EXITO_MAX = 50


# ------------------------------------------------------------------ registro
def _carregar(token: str) -> dict | None:
    bruto = db.kv_get(f"valid:{token}")
    return json.loads(bruto) if bruto else None


def _salvar(token: str, dados: dict) -> None:
    db.kv_set(f"valid:{token}", json.dumps(dados, ensure_ascii=False))


def criar(cid: str, resumo: str = "") -> str:
    """Novo link; o anterior deste lead, se ainda pendente, deixa de valer (evita proposta dupla)."""
    if (anterior := db.kv_get(f"valid_cid:{cid}")) and (a := _carregar(anterior)) and a["status"] == "pendente":
        a["status"] = "substituido"
        _salvar(anterior, a)
    token = secrets.token_urlsafe(24)
    _salvar(token, {"cid": cid, "criado": time.time(), "status": "pendente", "resumo": resumo[:1500]})
    db.kv_set(f"valid_cid:{cid}", token)
    return token


def link(token: str) -> str:
    return f"{assinatura.url_base()}/validar/{token}"


def _divida(lead: dict) -> float:
    c = lead.get("contratante") or {}
    return max(float(c.get("valor_divida") or 0), float(lead.get("valor_divida_atual") or 0),
               float(lead.get("valor_financiado") or 0))


def _primeiro_nome(lead: dict) -> str:
    nome = (lead.get("contratante") or {}).get("nome_completo") or lead.get("nome") or ""
    return nome.split(" ")[0].title() if nome else ""


# ------------------------------------------------------------------ formulário
def ler_formulario(corpo: bytes) -> dict:
    from urllib.parse import parse_qs
    q = parse_qs(corpo.decode("utf-8", "replace"), keep_blank_values=True)
    return {k: (q.get(k) or [""])[0].strip() for k in ("fixo", "entrada_pct", "parcelas", "exito_pct", "tipo_servico")}


def validar(f: dict) -> tuple[dict, list[str]]:
    """Devolve (honorários, erros)."""
    erros = []
    fixo = assinatura._brl_para_float(f.get("fixo") or "")
    if not fixo or fixo < 100:
        erros.append("Honorário inicial: informe um valor como 4.500,00")
    try:
        entrada = int((f.get("entrada_pct") or "0").replace("%", "").strip())
    except ValueError:
        entrada = -1
    if not 0 <= entrada <= 90:
        erros.append("Entrada: um número inteiro de 0 a 90 (%)")
    try:
        n = int(f.get("parcelas") or 0)
    except ValueError:
        n = 0
    if not 1 <= n <= PARCELAS_MAX:
        erros.append(f"Parcelas depois da entrada: de 1 a {PARCELAS_MAX}")
    try:
        pct = int((f.get("exito_pct") or "").replace("%", "").strip())
    except ValueError:
        pct = -1
    if not 0 <= pct <= EXITO_MAX:
        erros.append(f"Êxito: um número inteiro de 0 a {EXITO_MAX} (%)")
    if f.get("tipo_servico") not in documentos.SERVICOS:
        erros.append("Escolha o tipo de serviço")
    return {"fixo": fixo, "entrada_pct": entrada, "parcelas": n, "exito_pct": pct}, erros


# ------------------------------------------------------------------ aplicar
def _mensagem(lead: dict, r: dict) -> str:
    primeiro = _primeiro_nome(lead)
    ini, ex = r["inicial"], r["exito"]
    inicial = ini["texto"]
    exito = (f"{ex['pct_sobre_economia']:g}% só sobre a economia que o caso gerar (sem economia, não há êxito)"
             if ex["pct_sobre_economia"] else "")
    return (f"{'Oi, ' + primeiro + '! ' if primeiro else 'Oi! '}O advogado da nossa área bancária analisou o seu "
            "caso e preparou a sua proposta personalizada, que te enviei acima em PDF.\n\n"
            f"Resumindo: honorário inicial de {inicial}"
            + (f", e honorário de êxito de {exito}." if exito else ".")
            + "\n\nSe ficar qualquer dúvida, é só me perguntar. Vamos começar?")


async def aplicar(token: str, f: dict) -> dict:
    """Grava os honorários do caso, manda a proposta ao lead e devolve a conversa à Dani. {"ok"} ou {"erros"}."""
    a = _carregar(token)
    if not a or a["status"] != "pendente" or time.time() - a["criado"] > VALIDADE:
        return {"erros": ["Este link já foi usado ou expirou."]}
    hon, erros = validar(f)
    if erros:
        return {"erros": erros}
    cid = a["cid"]
    a["status"] = "enviando"  # trava contra clique duplo
    _salvar(token, a)
    try:
        return await _enviar(token, a, cid, hon, f["tipo_servico"])
    except Exception as e:
        log.exception("Falha ao enviar a proposta validada de %s", cid)
        a["status"] = "pendente"
        _salvar(token, a)
        return {"erros": [f"Não consegui mandar a proposta ao cliente pelo WhatsApp: {e}"[:400]]}


async def _enviar(token: str, a: dict, cid: str, hon: dict, tipo: str) -> dict:
    s = settings()
    lead = db.get_lead(cid)
    divida = _divida(lead)
    lead["honorarios"] = {**hon, "validado_em": time.time()}
    lead["tipo_servico"] = tipo
    r = honorarios.calcular(divida, lead["honorarios"])
    lead["proposta"] = r
    db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))

    pdf = documentos.render_pdf(documentos.proposta(lead, divida or None))
    documentos.salvar(cid, "proposta", pdf)
    conv = db.get_conversa(cid)
    primeiro = _primeiro_nome(lead).lower() or "cliente"
    await digisac.enviar_arquivo(cid, pdf, "application/pdf", f"proposta-{primeiro}.pdf", conv.get("service_id"))
    await digisac.enviar_texto(cid, _mensagem(lead, r), conv.get("service_id"))

    lead = db.get_lead(cid)
    lead.update(proposta_pdf_em=time.time(), _proposta_validada_informada=False)
    db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    # a conversa volta para a Dani, na etapa de oferta (com a régua de follow-up de oferta)
    db.salvar_conversa(cid, status="oferta", pausado_ate=0, followups=0, followup_em=0, ultimo_contato=time.time())
    a.update(status="enviada", enviada=time.time(), honorarios=hon, nome=lead.get("nome") or "")
    _salvar(token, a)
    log.info("Proposta validada de %s enviada (inicial %s, entrada %s%% + %sx, êxito %s%%)", cid, hon["fixo"],
             hon["entrada_pct"], hon["parcelas"], hon["exito_pct"])
    if s.advogado_whatsapp:
        try:
            await digisac.enviar_texto_numero(
                s.advogado_whatsapp, f"Proposta enviada a {lead.get('nome') or 'lead'}: inicial "
                f"{r['inicial']['texto']} + êxito de {hon['exito_pct']}%. "
                "A Dani segue com ele até o fechamento; o contrato vem para a sua aprovação como sempre.")
        except Exception:
            log.exception("Falha ao confirmar a proposta ao advogado")
    return {"ok": True, "nome": lead.get("nome") or "o cliente"}


def recusar(token: str) -> bool:
    a = _carregar(token)
    if not a or a["status"] != "pendente":
        return False
    a["status"] = "recusada"
    _salvar(token, a)
    return True


def nota_para_dani(lead: dict) -> str | None:
    """Aviso, uma vez, de que o advogado validou os honorários e a proposta já foi enviada."""
    hon = lead.get("honorarios")
    if not hon or lead.get("_proposta_validada_informada", True):
        return None
    p = honorarios.plano(None, hon)
    return ("[sistema: enquanto a conversa estava com a equipe, o advogado da área bancária VALIDOU os honorários "
            f"deste caso e você já enviou ao lead a proposta em PDF: honorário inicial {honorarios.texto_inicial(p)} "
            f"e êxito de {p['exito_pct']:g}% sobre a economia. O limite de valor da dívida NÃO se aplica "
            "a este caso: siga a partir da etapa 8 (oferta) e da 9 (fechamento) aqui mesmo. Se precisar dos valores "
            "de novo, chame calcular_honorarios, que devolve os validados. Não negocie outros valores: pedido de "
            "desconto -> transferir_humano.]")


# ------------------------------------------------------------------ página
def _resumo_caso(lead: dict, resumo: str) -> str:
    e = html.escape
    divida = _divida(lead)
    linhas = [
        ("Nome", lead.get("nome")),
        ("Banco", lead.get("banco")),
        ("Contrato", documentos.MODALIDADES.get(lead.get("modalidade") or "", lead.get("modalidade"))),
        ("Dívida", honorarios._brl(divida) if divida else None),
        ("Parcela", honorarios._brl(float(lead["parcela"])) + (f" ({lead.get('n_parcelas')}x)"
                                                                if lead.get("n_parcelas") else "")
         if lead.get("parcela") else None),
        ("Em dia", {True: "sim", False: "não"}.get(lead.get("em_dia"))),
        ("Taxa", f"{lead['multiplo_da_media']:.1f}x a média do Banco Central".replace(".", ",")
         if lead.get("multiplo_da_media") else None),
    ]
    tab = "".join(f"<tr><td>{e(k)}</td><td><b>{e(str(v))}</b></td></tr>" for k, v in linhas if v)
    return (f"<table class='caso'>{tab}</table>" + (f"<p class='dica' style='white-space:pre-line'>{e(resumo)}</p>" if resumo else ""))


def _padrao_txt() -> str:
    ant = 0.0
    partes = []
    for teto, valor in honorarios.faixas():
        partes.append(f"{honorarios._brl(valor)} para dívida {'até' if not ant else f'de {honorarios._brl(ant)} a'} "
                      f"{honorarios._brl(teto)}")
        ant = teto
    return "; ".join(partes) or honorarios._brl(settings().honorarios_fixo)


def pagina(token: str, f: dict | None = None, erros: list[str] | None = None) -> str:
    a = _carregar(token)
    if not a or time.time() - a["criado"] > VALIDADE:
        return assinatura.pagina_aviso("Link expirado", "Este link não existe mais. Combine os honorários com o "
                                                        "cliente diretamente.")
    if a["status"] == "enviada":
        return assinatura.pagina_aviso("Proposta já enviada", f"A proposta de {a.get('nome') or 'cliente'} já foi "
                                                              "enviada pela Dani.")
    if a["status"] == "recusada":
        return assinatura.pagina_aviso("Você vai cuidar", "Nada foi enviado ao cliente. A conversa segue com a equipe.")
    if a["status"] == "substituido":
        return assinatura.pagina_aviso("Link substituído", "Chegou um link mais novo para este cliente no seu "
                                                           "WhatsApp. Use o mais recente.")
    s = settings()
    lead = db.get_lead(a["cid"])
    divida = _divida(lead)
    f = f or {"fixo": "", "entrada_pct": f"{s.honorarios_entrada_pct:g}", "parcelas": str(s.honorarios_parcelas),
              "exito_pct": f"{s.honorarios_exito_pct:g}", "tipo_servico": documentos.tipo_servico(lead)}
    e = (lambda k: html.escape(str(f.get(k) or ""), quote=True))
    tipos = "".join(f"<option value='{k}'{' selected' if f.get('tipo_servico') == k else ''}>"
                    f"{html.escape(v[0].upper() + v[1:])}</option>" for k, v in documentos.SERVICOS.items())
    erro = "".join(f"<div class='erro'>{html.escape(x)}</div>" for x in erros or [])
    limite = honorarios._brl(s.limite_fechamento_whatsapp)
    ref = ""
    teto, maior = (honorarios.faixas() or [(s.limite_fechamento_whatsapp, s.honorarios_fixo)])[-1]
    if divida and teto:
        prop = maior / teto * divida
        ref = (f" Na mesma proporção do padrão, seria cerca de {honorarios._brl(round(prop, -1))} "
               "(só referência, você decide).")
    t = html.escape(token)
    corpo = f"""<h1>Validar honorários</h1>
<p>Dívida acima de {limite}. Defina os honorários deste caso. Ao validar, a Dani manda ao cliente a proposta em
PDF com esses valores e segue com ele até o fechamento (o contrato ainda passa pela sua aprovação).</p>{erro}
<div class='card'>{_resumo_caso(lead, a.get("resumo") or "")}</div>
<form method='post' action='/validar/{t}'>
<div class='card'><label for='fixo'>Honorário inicial (R$)</label>
<input id='fixo' name='fixo' inputmode='decimal' placeholder='ex.: 4.500,00' value='{e('fixo')}'>
<p class='dica'>Padrão: {html.escape(_padrao_txt())}.{html.escape(ref)}</p>
<div class='linha'><div><label for='entrada_pct'>Entrada (%)</label>
<input id='entrada_pct' name='entrada_pct' inputmode='numeric' value='{e('entrada_pct')}'></div>
<div><label for='parcelas'>Parcelas depois</label>
<input id='parcelas' name='parcelas' inputmode='numeric' value='{e('parcelas')}'></div></div>
<label for='exito_pct'>Êxito (% da economia)</label>
<input id='exito_pct' name='exito_pct' inputmode='numeric' value='{e('exito_pct')}'>
<label for='tipo_servico'>Tipo de serviço</label><select id='tipo_servico' name='tipo_servico'>{tipos}</select></div>
<button class='ok' type='submit'>Validar e a Dani manda a proposta</button></form>
<form method='post' action='/validar/{t}/nao'>
<button class='nao' type='submit'>Não mandar (eu cuido deste cliente)</button></form>"""
    return assinatura._pagina("Validar honorários", corpo)
