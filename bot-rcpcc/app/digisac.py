"""Cliente Digisac.

Formato do webhook confirmado (evento `message.created`, campos data.contactId, data.text,
data.isFromMe, data.isFromBot, data.type, data.ticketId, data.serviceId).
Os endpoints de ENVIO seguem o padrão público da API v1 do Digisac. Antes de ir para produção,
confirme no painel (Configurações > API) e rode `python -m app.diagnostico`.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import unicodedata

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
    """Baixa o anexo (áudio, imagem, PDF). Retorna (bytes, mimetype).

    O aviso do webhook pode trazer só a MINIATURA da foto (72x72 px, ilegível): a Dani lia isso e pedia outra foto
    ao lead. Por isso o arquivo vem sempre da API (GET /messages/{id}?include=file), esperando o Digisac terminar de
    baixar (ele avisa a mensagem ANTES), por até ~40s. A URL do aviso só é usada se a API não entregar o arquivo."""
    url_aviso, mime_aviso = _url_arquivo(msg)
    url = mime = None
    j: dict = {}
    espera = 2.0
    for tentativa in range(tentativas if msg.get("id") else 0):
        async with _client() as c:
            r = await c.get(f"/messages/{msg['id']}", params={"include": "file"})
        try:
            corpo = r.json() if r.status_code == 200 else None
        except ValueError:
            corpo = None
        if isinstance(corpo, dict):
            j = corpo
            baixando = ((j.get("data") or {}).get("fileDownload") or {}).get("isDownloading")
            url, mime = _url_arquivo(j.get("file"))
            if url and (not baixando or tentativa == tentativas - 1):
                break
            url = None
        log.info("Anexo de %s ainda não disponível (tentativa %s)", msg.get("id"), tentativa + 1)
        if tentativa < tentativas - 1:
            await asyncio.sleep(espera)
            espera = min(espera * 1.6, 10)
    if not url:
        url, mime = _url_arquivo(j) if j else (None, None)
    if not url and url_aviso:
        log.warning("Anexo de %s: API sem arquivo; usando a URL do aviso (pode ser só a miniatura)", msg.get("id"))
        url, mime = url_aviso, mime_aviso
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


def _rotulo(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


_TAGS: dict[str, str] = {}


def _itens(d) -> list:
    if isinstance(d, dict):
        d = d.get("data", d.get("rows", []))
    return d if isinstance(d, list) else []


async def id_da_etiqueta(rotulo: str, passos: list[str]) -> str | None:
    """Id da etiqueta no Digisac; cria a etiqueta se ela ainda não existir."""
    if rotulo in _TAGS:
        return _TAGS[rotulo]
    alvo = _rotulo(rotulo)
    async with _client() as c:
        r = await c.get("/tags", params={"perPage": 500})
        passos.append(f"GET /tags -> {r.status_code}")
        if r.status_code == 200:
            for t in _itens(r.json()):
                if isinstance(t, dict) and _rotulo(t.get("label") or t.get("name") or "") == alvo and t.get("id"):
                    _TAGS[rotulo] = t["id"]
                    return t["id"]
        r = await c.post("/tags", json={"label": rotulo})
        passos.append(f"POST /tags -> {r.status_code} {r.text[:200]}")
        if r.status_code < 300 and isinstance(r.json(), dict) and r.json().get("id"):
            _TAGS[rotulo] = r.json()["id"]
            return _TAGS[rotulo]
    return None


async def etiquetas_do_contato(contact_id: str, passos: list[str]) -> list[str] | None:
    async with _client() as c:
        r = await c.get(f"/contacts/{contact_id}", params={"include": "tags"})
    passos.append(f"GET contato com tags -> {r.status_code}")
    if r.status_code != 200 or not isinstance(r.json(), dict):
        return None
    d = r.json()
    if isinstance(d.get("tags"), list):
        return [t.get("id") for t in d["tags"] if isinstance(t, dict) and t.get("id")]
    if isinstance(d.get("tagIds"), list):
        return list(d["tagIds"])
    passos.append("contato veio sem 'tags'/'tagIds'")
    return None


async def etiquetar(contact_id: str, rotulo: str) -> dict:
    """Acrescenta a etiqueta ao contato SEM tirar as que ele já tem, e confere se ficou gravada."""
    passos: list[str] = []
    try:
        tag = await id_da_etiqueta(rotulo, passos)
        if not tag:
            return {"ok": False, "passos": passos}
        atuais = await etiquetas_do_contato(contact_id, passos)
        if atuais is None:  # sem ler as atuais, gravar poderia apagar etiquetas da equipe
            return {"ok": False, "passos": passos}
        if tag in atuais:
            return {"ok": True, "ja_tinha": True, "passos": passos}
        async with _client() as c:
            r = await c.put(f"/contacts/{contact_id}", json={"tagIds": atuais + [tag]})
        passos.append(f"PUT contato tagIds -> {r.status_code} {r.text[:150] if r.status_code >= 300 else ''}")
        depois = await etiquetas_do_contato(contact_id, passos) or []
        return {"ok": tag in depois, "passos": passos}
    except httpx.HTTPError as e:
        passos.append(f"erro {type(e).__name__}")
        return {"ok": False, "passos": passos}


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


async def ticket_atual(contact_id: str) -> dict | None:
    """Chamado aberto do contato (None se não houver). Levanta erro se o Digisac não responder."""
    contato = await get_contato(contact_id)
    if not contato:
        raise RuntimeError("contato não encontrado no Digisac")
    tid = contato.get("currentTicketId")
    if not tid:
        return None
    async with _client() as c:
        r = await c.get(f"/tickets/{tid}")
    if r.status_code != 200:
        raise RuntimeError(f"chamado {tid}: HTTP {r.status_code}")
    return r.json()


async def encerrar_ticket(contact_id: str) -> None:
    try:
        await _post(f"/contacts/{contact_id}/ticket/close", {})
    except httpx.HTTPError:
        log.exception("Falha ao encerrar ticket de %s", contact_id)


async def get_contato(contact_id: str) -> dict:
    async with _client() as c:
        r = await c.get(f"/contacts/{contact_id}")
    return r.json() if r.status_code == 200 else {}


def numero_do_contato(c: dict) -> str:
    """Telefone do contato, só dígitos (ex.: 5512988887777)."""
    n = (c.get("data") or {}).get("number") or c.get("number") or str(c.get("idFromService") or "").split("@")[0]
    return re.sub(r"\D", "", str(n or ""))


def _nome_do_contato(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("name", "internalName", "alternativeName")).strip()


# formas de filtrar contato por nome na API (a que funcionar fica guardada); o resultado sempre é conferido aqui,
# porque se a API ignorar o filtro ela devolve contatos quaisquer
def _filtros(palavra: str) -> list[tuple[str, dict]]:
    like = f"%{palavra}%"
    return [
        ("or", {"where[$or][0][name][$iLike]": like, "where[$or][1][internalName][$iLike]": like,
                "where[$or][2][alternativeName][$iLike]": like}),
        ("name", {"where[name][$iLike]": like}),
        ("json", {"where": json.dumps({"name": {"$iLike": like}})}),
        ("query", {"query": json.dumps({"where": {"name": {"$iLike": like}}})}),
    ]


_FILTRO_OK: list[str] = []


async def buscar_contatos(termo: str, n: int = 30, passos: list[str] | None = None) -> list[dict]:
    """Contatos do Digisac (sem grupos) com alguma palavra do termo no nome, nome interno ou nome alternativo."""
    passos = passos if passos is not None else []
    palavras = sorted({p for p in _rotulo(termo).split() if len(p) >= 3}, key=len, reverse=True)[:3]
    achados: dict[str, dict] = {}
    async with _client() as c:
        for palavra in palavras:
            variantes = {palavra, *[w for w in (termo or "").lower().split() if _rotulo(w) == palavra]}
            for v in variantes:
                filtros = _filtros(v)
                if _FILTRO_OK:
                    filtros = [f for f in filtros if f[0] == _FILTRO_OK[0]]
                for nome_f, params in filtros:
                    r = await c.get("/contacts", params={**params, "perPage": n})
                    itens = [x for x in _itens(r.json()) if isinstance(x, dict)] if r.status_code == 200 else []
                    bons = [x for x in itens if palavra in _rotulo(_nome_do_contato(x))]
                    passos.append(f"{nome_f} '{v}' -> HTTP {r.status_code}, {len(itens)} itens, {len(bons)} batem")
                    if r.status_code != 200 or len(bons) < len(itens):
                        continue  # erro ou filtro ignorado (veio contato que não bate): tenta a próxima forma
                    if bons and not _FILTRO_OK:
                        _FILTRO_OK.append(nome_f)
                    for x in bons:
                        if not x.get("isGroup") and x.get("id"):
                            achados[x["id"]] = x
                    break
    return list(achados.values())
