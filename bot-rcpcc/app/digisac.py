"""Cliente Digisac.

Formato do webhook confirmado (evento `message.created`, campos data.contactId, data.text,
data.isFromMe, data.isFromBot, data.type, data.ticketId, data.serviceId).
Os endpoints de ENVIO seguem o padrão público da API v1 do Digisac. Antes de ir para produção,
confirme no painel (Configurações > API) e rode `python -m app.diagnostico`.
"""
from __future__ import annotations

import asyncio
import base64
import logging

import httpx

from . import db
from .config import settings

log = logging.getLogger("digisac")


def _client() -> httpx.AsyncClient:
    s = settings()
    return httpx.AsyncClient(
        base_url=s.digisac_api_url.rstrip("/"),
        headers={"Authorization": f"Bearer {s.digisac_token}"},
        timeout=30,
    )


async def _post(path: str, payload: dict) -> dict:
    async with _client() as c:
        r = await c.post(path, json=payload)
    if r.status_code >= 400:
        log.error("Digisac %s %s -> %s %s", "POST", path, r.status_code, r.text[:500])
        r.raise_for_status()
    data = r.json() if r.content else {}
    if isinstance(data, dict) and data.get("id"):
        db.marcar("enviados", data["id"])  # para ignorar o eco no webhook
        if data.get("userId") and db.kv_get("dani_user_id") != data["userId"]:
            db.kv_set("dani_user_id", data["userId"])  # usuário do token = a Dani
    return data


async def enviar_texto(contact_id: str, texto: str, service_id: str | None = None) -> dict:
    return await _post("/messages", {
        "text": texto, "contactId": contact_id, "serviceId": service_id or settings().digisac_service_id,
    })


async def enviar_texto_numero(numero: str, texto: str) -> dict:
    """Envia para um número que pode não ser contato ainda (aviso ao advogado)."""
    r = await _post("/messages", {
        "text": texto, "number": numero, "serviceId": settings().digisac_service_id,
    })
    if numero == settings().advogado_whatsapp and isinstance(r, dict) and r.get("contactId"):
        db.kv_set("contato_advogado", r["contactId"])  # a Dani nunca conversa com esse contato
    return r


async def enviar_arquivo(contact_id: str, dados: bytes, mimetype: str, nome: str,
                         service_id: str | None = None, legenda: str = "") -> dict:
    payload = {
        "contactId": contact_id,
        "serviceId": service_id or settings().digisac_service_id,
        "file": {"base64": base64.b64encode(dados).decode(), "mimetype": mimetype, "name": nome},
    }
    if legenda:
        payload["text"] = legenda
    return await _post("/messages", payload)


async def enviar_arquivo_numero(numero: str, dados: bytes, mimetype: str, nome: str, legenda: str = "") -> dict:
    payload = {"number": numero, "serviceId": settings().digisac_service_id,
               "file": {"base64": base64.b64encode(dados).decode(), "mimetype": mimetype, "name": nome}}
    if legenda:
        payload["text"] = legenda
    return await _post("/messages", payload)


async def enviar_audio(contact_id: str, audio_mp3: bytes, service_id: str | None = None) -> dict:
    return await enviar_arquivo(contact_id, audio_mp3, "audio/mpeg", "audio.mp3", service_id)


_CHAVES_URL = ("url", "publicUrl", "downloadUrl", "link", "fileUrl", "src")
_CHAVES_MIME = ("mimetype", "mimeType", "mime", "contentType", "type")


def _url_arquivo(obj, profundidade: int = 0) -> tuple[str | None, str | None]:
    """Procura a URL do anexo em qualquer nível do JSON (o formato varia entre versões do Digisac)."""
    if profundidade > 5 or obj is None:
        return None, None
    if isinstance(obj, list):
        for item in obj:
            url, mime = _url_arquivo(item, profundidade + 1)
            if url:
                return url, mime
        return None, None
    if not isinstance(obj, dict):
        return None, None
    for k in _CHAVES_URL:
        v = obj.get(k)
        if isinstance(v, str) and v.startswith("http"):
            mime = next((obj[m] for m in _CHAVES_MIME if isinstance(obj.get(m), str) and "/" in obj[m]), None)
            return v, mime
    for k in ("file", "files", "data", "media", "attachment", "attachments"):
        if k in obj:
            url, mime = _url_arquivo(obj[k], profundidade + 1)
            if url:
                return url, mime
    return None, None


def _mime_pelos_bytes(dados: bytes, nome: str = "") -> str | None:
    if dados[:4] == b"%PDF":
        return "application/pdf"
    if dados[:4] == b"OggS":
        return "audio/ogg"
    if dados[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if dados[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if dados[:4] == b"RIFF" and dados[8:12] == b"WEBP":
        return "image/webp"
    if dados[:3] == b"ID3" or dados[:2] == b"\xff\xfb":
        return "audio/mpeg"
    if dados[4:8] == b"ftyp":
        return "audio/mp4" if b"M4A" in dados[8:12] else "video/mp4"
    return None


async def baixar_arquivo(msg: dict, tentativas: int = 6) -> tuple[bytes, str] | None:
    """Baixa o anexo (áudio, imagem, PDF). O Digisac costuma avisar a mensagem ANTES de terminar de baixar o
    arquivo, então tenta de novo por até ~40s antes de desistir. Retorna (bytes, mimetype)."""
    url, mime = _url_arquivo(msg)
    espera = 2.0
    for tentativa in range(tentativas):
        if url:
            break
        async with _client() as c:
            r = await c.get(f"/messages/{msg['id']}", params={"include": "file"})
        if r.status_code == 200:
            url, mime = _url_arquivo(r.json())
        if not url:
            log.info("Anexo de %s ainda não disponível (tentativa %s); chaves: %s", msg.get("id"), tentativa + 1,
                     sorted(r.json().keys()) if r.status_code == 200 and isinstance(r.json(), dict) else r.status_code)
            await asyncio.sleep(espera)
            espera = min(espera * 1.6, 10)
    if not url:
        log.warning("Mensagem %s sem URL de arquivo após %s tentativas", msg.get("id"), tentativas)
        return None
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
        r = await c.get(url)
        if r.status_code in (401, 403):  # arquivo protegido: tenta com o token da API
            r = await c.get(url, headers={"Authorization": f"Bearer {settings().digisac_token}"})
    if r.status_code != 200 or not r.content:
        log.warning("Falha ao baixar anexo de %s: HTTP %s", msg.get("id"), r.status_code)
        return None
    mime = (mime or r.headers.get("content-type") or "").split(";")[0]
    if not mime or mime in ("application/octet-stream", "binary/octet-stream"):
        mime = _mime_pelos_bytes(r.content) or mime or "application/octet-stream"
    return r.content, mime


async def listar_mensagens(contact_id: str, n: int = 10) -> list[dict] | dict:
    """Últimas mensagens do contato, da mais nova para a mais antiga (diagnóstico)."""
    params = {"where[contactId]": contact_id, "order[0][0]": "timestamp", "order[0][1]": "DESC",
              "perPage": n, "include": "file"}
    async with _client() as c:
        r = await c.get("/messages", params=params)
    if r.status_code != 200:
        return {"erro": f"HTTP {r.status_code}", "corpo": r.text[:300]}
    d = r.json()
    return d.get("data", d) if isinstance(d, dict) else d


async def transferir_ticket(contact_id: str, comentario: str, departamento_id: str | None = None) -> None:
    s = settings()
    payload = {"comments": comentario}
    depto = departamento_id or s.digisac_departamento_advogado_id
    if depto:
        payload["departmentId"] = depto
    try:
        await _post(f"/contacts/{contact_id}/ticket/transfer", payload)
    except httpx.HTTPError:
        log.exception("Falha ao transferir ticket de %s (o aviso ao advogado ainda é enviado)", contact_id)


async def encerrar_ticket(contact_id: str) -> None:
    try:
        await _post(f"/contacts/{contact_id}/ticket/close", {})
    except httpx.HTTPError:
        log.exception("Falha ao encerrar ticket de %s", contact_id)


async def get_contato(contact_id: str) -> dict:
    async with _client() as c:
        r = await c.get(f"/contacts/{contact_id}")
    return r.json() if r.status_code == 200 else {}
