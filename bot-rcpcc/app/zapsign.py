"""Assinatura digital pelo ZapSign (API REST v1, autenticação Bearer).

Só funciona em plano do ZapSign com acesso à API. O token fica na variável ZAPSIGN_API_TOKEN do Railway.
O link de assinatura é enviado pela própria Dani no WhatsApp (o ZapSign não manda e-mail nem WhatsApp).
"""
from __future__ import annotations

import base64
import logging

import httpx

from .config import settings

log = logging.getLogger("zapsign")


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


def link_do_signatario(doc: dict, nome: str) -> str | None:
    sigs = [x for x in doc.get("signers") or [] if isinstance(x, dict)]
    for x in sigs:
        if (x.get("name") or "").strip().lower() == nome.strip().lower() and x.get("sign_url"):
            return x["sign_url"]
    return next((x.get("sign_url") for x in sigs if x.get("sign_url")), None)
