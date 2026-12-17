"""Assinatura digital pelo ZapSign (API REST v1, autenticação Bearer).

Precisa do Plano de API do ZapSign (sem ele, HTTP 402 e o PDF final vai ao advogado para subir à mão).
O token fica na variável ZAPSIGN_API_TOKEN do Railway.
O link de assinatura é enviado pela própria Dani no WhatsApp (o ZapSign não manda e-mail nem WhatsApp).
"""
from __future__ import annotations

import base64
import logging

import httpx

from .config import settings

log = logging.getLogger("zapsign")


class SemPlanoAPI(RuntimeError):
    """O ZapSign recusou (HTTP 402): a conta não tem plano com acesso à API em produção."""


def configurado() -> bool:
    return bool(settings().zapsign_api_token)


def _client() -> httpx.AsyncClient:
    s = settings()
    return httpx.AsyncClient(base_url=s.zapsign_api_url.rstrip("/"), timeout=60,
                             headers={"Authorization": f"Bearer {s.zapsign_api_token}"})


async def testar() -> dict:
    """Confere se o token vale e se o plano libera a API (lista a 1ª página de documentos)."""
    if not configurado():
        return {"ok": False, "erro": "ZAPSIGN_API_TOKEN não está nas variáveis do Railway"}
    async with _client() as c:
        r = await c.get("/docs/", params={"page": 1})
    if r.status_code == 200:
        return {"ok": True, "http": 200}
    return {"ok": False, "http": r.status_code, "resposta": r.text[:300]}


def signatario(nome: str, telefone: str | None = None, email: str | None = None,
               email_automatico: bool = False) -> dict:
    d = "".join(ch for ch in (telefone or "") if ch.isdigit())
    if d.startswith("55") and len(d) > 11:
        d = d[2:]
    elif not (len(d) == 10 or (len(d) == 11 and d[2] == "9")):
        d = ""  # número de fora do Brasil: vai sem telefone (o link de assinatura segue pelo WhatsApp da Dani)
    sig = {"name": nome, "send_automatic_email": email_automatico, "send_automatic_whatsapp": False}
    if d:
        sig.update(phone_country="55", phone_number=d)
    if email:
        sig["email"] = email
    return sig


async def criar_documento(nome: str, pdf: bytes, signatarios: list[dict], external_id: str) -> dict:
    corpo = {"name": nome, "base64_pdf": base64.b64encode(pdf).decode(), "lang": "pt-br",
             "external_id": external_id, "signers": signatarios}
    async with _client() as c:
        r = await c.post("/docs/", json=corpo)
    if r.status_code == 402:
        raise SemPlanoAPI(f"ZapSign sem plano de API (HTTP 402): {r.text[:300]}")
    if r.status_code >= 300:
        raise RuntimeError(f"ZapSign recusou o documento (HTTP {r.status_code}): {r.text[:300]}")
    return r.json()


async def anexar(doc_token: str, nome: str, pdf: bytes) -> bool:
    """Acrescenta outro PDF ao mesmo envelope (uma assinatura só para contrato + procuração)."""
    async with _client() as c:
        r = await c.post(f"/docs/{doc_token}/upload-extra-doc/",
                         json={"name": nome, "base64_pdf": base64.b64encode(pdf).decode()})
    if r.status_code >= 300:
        log.warning("ZapSign não anexou %s ao documento %s: HTTP %s %s", nome, doc_token, r.status_code,
                    r.text[:200])
        return False
    return True


async def detalhe(doc_token: str) -> dict:
    async with _client() as c:
        r = await c.get(f"/docs/{doc_token}/")
    r.raise_for_status()
    return r.json()


async def apagar(doc_token: str) -> bool:
    async with _client() as c:
        r = await c.delete(f"/docs/{doc_token}/")
    return r.status_code < 300


def _pdf_teste() -> bytes:
    import io

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    cv.drawString(72, 760, "TESTE DE INTEGRACAO - documento apagado automaticamente")
    cv.save()
    return buf.getvalue()


async def testar_envio() -> dict:
    """Teste completo, como num contrato de verdade: cria um envelope de teste, anexa uma 2a folha, confere o link de
    assinatura e apaga o envelope. Ninguém recebe nada (signatário fictício, sem telefone nem e-mail)."""
    if not configurado():
        return {"ok": False, "erro": "ZAPSIGN_API_TOKEN não está nas variáveis do Railway"}
    pdf = _pdf_teste()
    try:
        doc = await criar_documento("TESTE DE INTEGRACAO - pode apagar", pdf, [signatario("Teste Integracao")],
                                    "teste-integracao")
    except SemPlanoAPI:
        return {"ok": False, "erro": "O ZapSign ainda recusa: a conta não tem o Plano de API (HTTP 402)."}
    except Exception as e:
        return {"ok": False, "erro": str(e)[:300]}
    token = doc.get("token")
    r = {"criou": bool(token), "link_de_assinatura": bool(link_do_signatario(doc, "Teste Integracao", exato=True)),
         "anexou_2a_folha": bool(token) and await anexar(token, "Folha 2 - teste", pdf)}
    r["apagou"] = bool(token) and await apagar(token)
    r["ok"] = r["criou"] and r["link_de_assinatura"] and r["anexou_2a_folha"]
    return r


def _signatario(doc: dict, nome: str) -> dict | None:
    return next((x for x in doc.get("signers") or [] if isinstance(x, dict)
                 and (x.get("name") or "").strip().lower() == nome.strip().lower()), None)


def link_do_signatario(doc: dict, nome: str, exato: bool = False) -> str | None:
    """Link de assinatura de `nome`. Sem exato, cai no primeiro link do envelope se o nome não bater."""
    if (x := _signatario(doc, nome)) and x.get("sign_url"):
        return x["sign_url"]
    if exato:
        return None
    return next((x.get("sign_url") for x in doc.get("signers") or [] if isinstance(x, dict) and x.get("sign_url")),
                None)


def status_do_signatario(doc: dict, nome: str) -> str | None:
    """'signed', 'new'... de quem tem esse nome; sem o nome no envelope, vale o status do envelope."""
    x = _signatario(doc, nome)
    return x.get("status") if x else doc.get("status")
