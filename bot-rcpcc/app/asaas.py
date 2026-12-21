"""Cobrança dos honorários pelo Asaas (API v3, chave na variável ASAAS_API_KEY do Railway).

Quando o contrato é assinado, a Dani cadastra o cliente e cria as cobranças (entrada e parcelas) com os
vencimentos do contrato. O Asaas avisa o cliente por conta própria; a Dani manda o link pelo WhatsApp, lembra
antes e depois do vencimento e avisa o advogado quando o pagamento cai ou atrasa muito.
kv "asaas_cobrancas" = {payment_id: {cid, nome, valor, venc (AAAA-MM-DD), link, n, status, enviados: [dias]}}.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx

from . import db, digisac, documentos, honorarios
from .config import settings

log = logging.getLogger("asaas")

PAGOS = ("RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH")
LEMBRETES = (-2, 0, 3, 7)   # dias em relação ao vencimento: mensagem da Dani ao cliente
ALERTA_ADVOGADO = 15        # dias de atraso: avisa o advogado e a Dani para de cobrar


def configurado() -> bool:
    return bool(settings().asaas_api_key)


def _client() -> httpx.AsyncClient:
    s = settings()
    return httpx.AsyncClient(base_url=s.asaas_api_url.rstrip("/"), timeout=60,
                             headers={"access_token": s.asaas_api_key, "User-Agent": "dani-rzveibel"})


async def _req(metodo: str, caminho: str, **kw) -> dict:
    async with _client() as c:
        r = await c.request(metodo, caminho, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"Asaas HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


async def testar() -> dict:
    if not configurado():
        return {"configurado": False}
    r = await _req("GET", "/customers", params={"limit": 1})
    return {"configurado": True, "ok": True, "ambiente": "sandbox" if "sandbox" in settings().asaas_api_url else
            "producao", "clientes": r.get("totalCount")}


async def testar_lancamento() -> dict:
    """Só no ambiente de testes: cria um cliente fictício e a entrada + 2 parcelas, para validar o formato."""
    if "sandbox" not in settings().asaas_api_url:
        return {"ok": False, "erro": "só roda no ambiente de testes (sandbox)"}
    a = {"cid": "teste", "nome": "Cliente Teste", "vencimento": date.today().strftime("%d/%m/%Y")}
    lead = {"contratante": {"nome_completo": "Cliente Teste", "cpf": "52998224725", "email": "teste@example.com",
                            "forma_pagamento": "parcelado", "parcelas": 2, "valor_divida": 15000}}
    cliente = await _req("POST", "/customers", json={"name": "Cliente Teste", "cpfCnpj": "52998224725",
                                                    "email": "teste@example.com"})
    itens = calendario(honorarios.plano(15000), "parcelado", 2, a["vencimento"])
    pagas = []
    for venc, valor, desc in itens:
        p = await _req("POST", "/payments", json={"customer": cliente["id"], "billingType": "PIX", "value": valor,
                                                  "dueDate": venc, "description": desc})
        pagas.append({"valor": valor, "venc": venc, "link": p.get("invoiceUrl"), "status": p.get("status")})
    return {"ok": True, "cobrancas": pagas}


def _cobrancas() -> dict:
    try:
        return json.loads(db.kv_get("asaas_cobrancas") or "{}")
    except ValueError:
        return {}


def _salvar(d: dict) -> None:
    db.kv_set("asaas_cobrancas", json.dumps(d, ensure_ascii=False))


def calendario(plano: dict, forma: str, parcelas: int | None, vencimento: str) -> list[tuple[str, float, str]]:
    """[(vencimento AAAA-MM-DD, valor, descrição)] dos honorários iniciais, como no contrato."""
    def iso(k: int) -> str:
        d, m, a = (int(x) for x in documentos._ultimo_vencimento(vencimento, k).split("/"))
        return date(a, m, d).isoformat()
    fixo = plano["fixo"]
    if forma == "parcelado":
        pc = honorarios.parcelamento(plano, parcelas)
        if plano["entrada_pct"]:
            out = [(iso(1), pc["entrada"], "Honorários - entrada")]
            out += [(iso(i + 1), pc["parcela"], f"Honorários - parcela {i}/{pc['n']}") for i in range(1, pc["n"] + 1)]
            return out
        return [(iso(i), pc["parcela"], f"Honorários - parcela {i}/{pc['n']}") for i in range(1, pc["n"] + 1)]
    return [(iso(1), fixo, "Honorários - à vista")]


async def lancar(token: str, a: dict, lead: dict) -> dict:
    """Cria o cliente e as cobranças no Asaas depois da assinatura. Só uma vez por contrato."""
    if db.kv_get(f"asaas_lancado:{token}"):
        return {"ok": True, "ja_lancado": True}
    c = lead.get("contratante") or {}
    forma = c.get("forma_pagamento") or "avista"
    plano = honorarios.plano(c.get("valor_divida"), lead.get("honorarios"))
    itens = calendario(plano, forma, c.get("parcelas"), a["vencimento"])
    fone = re.sub(r"\D", "", digisac.numero_do_contato(await digisac.get_contato(a["cid"])))
    fone = fone[2:] if fone.startswith("55") and len(fone) > 11 else fone
    cliente = await _req("POST", "/customers", json={
        "name": c.get("nome_completo") or a["nome"], "cpfCnpj": re.sub(r"\D", "", c.get("cpf") or ""),
        "email": c.get("email") or None, "mobilePhone": fone or None, "externalReference": a["cid"]})
    tipo = "UNDEFINED" if forma == "cartao" else "PIX"  # PIX é a forma mais barata; cartão: o cliente escolhe no link
    reg = _cobrancas()
    criadas = []
    for i, (venc, valor, desc) in enumerate(itens, 1):
        p = await _req("POST", "/payments", json={
            "customer": cliente["id"], "billingType": tipo, "value": valor, "dueDate": venc, "description": desc,
            "externalReference": a["cid"]})
        reg[p["id"]] = {"cid": a["cid"], "nome": a["nome"], "valor": valor, "venc": venc, "link": p.get("invoiceUrl"),
                        "n": i, "de": len(itens), "status": "PENDING", "enviados": []}
        criadas.append(reg[p["id"]])
        _salvar(reg)
    db.kv_set(f"asaas_lancado:{token}", "1")
    return {"ok": True, "cobrancas": criadas}


def _fmt_data(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def texto_lembrete(c: dict, dias: int, primeiro: str) -> str:
    valor = honorarios._brl(c["valor"])
    parcela = f"{c['n']}/{c['de']}" if c["de"] > 1 else "única"
    base = f"{valor} (parcela {parcela}), vencimento em {_fmt_data(c['venc'])}"
    if dias < 0:
        return (f"Oi, {primeiro}! Passando para lembrar do pagamento dos honorários: {base}. "
                f"É só pagar pelo link, por PIX: {c['link']}")
    if dias == 0:
        return f"Oi, {primeiro}! Hoje vence o pagamento dos honorários: {base}. Link para pagar por PIX: {c['link']}"
    if dias < 7:
        return (f"Oi, {primeiro}! Não identifiquei o pagamento dos honorários: {base}. Se já pagou, me manda o "
                f"comprovante por aqui. Se não, o link é este: {c['link']}. Se tiver qualquer dificuldade, me "
                "avisa que a equipe resolve com você.")
    return (f"{primeiro}, o pagamento dos honorários ({base}) continua em aberto. Para manter o andamento do seu "
            f"caso, é importante regularizar: {c['link']}. Se precisar combinar outra data, responda aqui e "
            "falo com o advogado.")


def _proximo_lembrete(c: dict, hoje: date) -> int | None:
    dias = (hoje - date.fromisoformat(c["venc"])).days
    pend = [d for d in LEMBRETES if d <= dias and d not in c["enviados"]]
    return max(pend) if pend else None


async def conferir_cobrancas() -> int:
    """Uma rodada: confere o status no Asaas e manda os lembretes que venceram. Devolve quantas mensagens foram."""
    from . import agent
    s = settings()
    agora = datetime.now(ZoneInfo(s.fuso))
    if not (8 <= agora.hour < 21):
        return 0
    reg, enviados = _cobrancas(), 0
    for pid, c in reg.items():
        if c["status"] != "PENDING":
            continue
        try:
            st = (await _req("GET", f"/payments/{pid}")).get("status")
        except Exception:
            log.exception("Asaas: falha ao consultar %s", pid)
            continue
        if st in PAGOS or st in ("REFUNDED", "DELETED"):
            c["status"] = "PAGO" if st in PAGOS else st
            continue
        dias = (agora.date() - date.fromisoformat(c["venc"])).days
        if dias >= ALERTA_ADVOGADO and "adv" not in c["enviados"]:
            c["enviados"].append("adv")
            await agent._avisar_advogado(agent.Contexto(contact_id=c["cid"], nome=c["nome"]),
                                         "PAGAMENTO ATRASADO", f"{c['nome']}: {honorarios._brl(c['valor'])} "
                                         f"(parcela {c['n']}/{c['de']}) venceu em {_fmt_data(c['venc'])}, {dias} dias "
                                         f"de atraso. A Dani parou de cobrar.\n{c['link']}")
            continue
        d = _proximo_lembrete(c, agora.date())
        if d is None or dias >= ALERTA_ADVOGADO:
            continue
        primeiro = (c["nome"] or "").split(" ")[0].title()
        try:
            await digisac.enviar_texto(c["cid"], texto_lembrete(c, dias, primeiro),
                                       db.get_conversa(c["cid"]).get("service_id"))
        except Exception:
            log.exception("Asaas: falha ao lembrar %s", c["cid"])
            continue
        c["enviados"] += [x for x in LEMBRETES if x <= d]  # não repete os anteriores
        enviados += 1
    _salvar(reg)
    return enviados


async def pagamento_recebido(ev: dict) -> bool:
    """Webhook do Asaas: PAYMENT_RECEIVED / PAYMENT_CONFIRMED. Marca como pago e avisa o advogado."""
    from . import agent
    pid = (ev.get("payment") or {}).get("id")
    reg = _cobrancas()
    c = reg.get(pid)
    if not c or c["status"] == "PAGO":
        return False
    c["status"] = "PAGO"
    _salvar(reg)
    await agent._avisar_advogado(agent.Contexto(contact_id=c["cid"], nome=c["nome"]), "PAGAMENTO RECEBIDO",
                                 f"{c['nome']}: {honorarios._brl(c['valor'])} (parcela {c['n']}/{c['de']}).")
    return True


def resumo() -> dict:
    out = {"PAGO": 0, "PENDING": 0, "atrasadas": []}
    hoje = date.today().isoformat()
    for pid, c in _cobrancas().items():
        out[c["status"]] = out.get(c["status"], 0) + 1
        if c["status"] == "PENDING" and c["venc"] < hoje:
            out["atrasadas"].append({"cid": c["cid"][:8], "valor": c["valor"], "venc": c["venc"]})
    return out
