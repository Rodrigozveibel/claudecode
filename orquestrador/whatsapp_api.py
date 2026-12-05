"""Cliente da API oficial do WhatsApp (WhatsApp Business Cloud API, da Meta).

Só a API oficial: integrações não oficiais (via WhatsApp Web) violam os termos
do WhatsApp e podem levar ao banimento do número.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

log = logging.getLogger(__name__)

# Versão da Graph API. A Meta mantém cada versão por cerca de 2 anos;
# atualize por variável de ambiente quando ela for descontinuada.
VERSAO_PADRAO = "v24.0"
LIMITE_TEXTO = 4096  # limite de caracteres de uma mensagem de texto


class ErroWhatsApp(RuntimeError):
    pass


@dataclass(frozen=True)
class ConfigWhatsApp:
    token: str
    phone_number_id: str
    app_secret: str
    verify_token: str
    numeros_autorizados: frozenset[str]
    versao: str = VERSAO_PADRAO

    @classmethod
    def do_ambiente(cls) -> ConfigWhatsApp | None:
        """Lê as variáveis WHATSAPP_*. Devolve None se faltar alguma obrigatória."""
        obrigatorias = {
            "token": os.getenv("WHATSAPP_TOKEN", ""),
            "phone_number_id": os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
            "app_secret": os.getenv("WHATSAPP_APP_SECRET", ""),
            "verify_token": os.getenv("WHATSAPP_VERIFY_TOKEN", ""),
        }
        if not all(obrigatorias.values()):
            return None
        numeros = os.getenv("WHATSAPP_NUMEROS_AUTORIZADOS", "")
        return cls(
            **obrigatorias,
            numeros_autorizados=frozenset(n.strip() for n in numeros.split(",") if n.strip()),
            versao=os.getenv("WHATSAPP_GRAPH_VERSION", VERSAO_PADRAO),
        )


class ClienteWhatsApp:
    def __init__(self, cfg: ConfigWhatsApp, http: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self.http = http or httpx.AsyncClient(timeout=60)
        self.base = f"https://graph.facebook.com/{cfg.versao}"

    @property
    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.token}"}

    async def _post_mensagem(self, corpo: dict) -> dict:
        r = await self.http.post(
            f"{self.base}/{self.cfg.phone_number_id}/messages",
            headers=self._auth,
            json={"messaging_product": "whatsapp", **corpo},
        )
        if r.status_code >= 400:
            raise ErroWhatsApp(f"Envio falhou ({r.status_code}): {r.text[:500]}")
        return r.json()

    async def enviar_texto(self, para: str, texto: str) -> dict:
        if len(texto) > LIMITE_TEXTO:
            raise ErroWhatsApp(f"Texto com {len(texto)} caracteres; o limite é {LIMITE_TEXTO}.")
        return await self._post_mensagem(
            {"recipient_type": "individual", "to": para, "type": "text", "text": {"preview_url": False, "body": texto}}
        )

    async def marcar_lida(self, message_id: str) -> None:
        try:
            await self._post_mensagem({"status": "read", "message_id": message_id})
        except (ErroWhatsApp, httpx.HTTPError) as e:  # não é crítico
            log.warning("Não consegui marcar como lida: %s", e)

    async def enviar_documento(self, para: str, dados: bytes, nome: str, mime: str, legenda: str = "") -> dict:
        r = await self.http.post(
            f"{self.base}/{self.cfg.phone_number_id}/media",
            headers=self._auth,
            data={"messaging_product": "whatsapp", "type": mime},
            files={"file": (nome, dados, mime)},
        )
        if r.status_code >= 400:
            raise ErroWhatsApp(f"Upload falhou ({r.status_code}): {r.text[:500]}")
        media_id = r.json()["id"]
        documento = {"id": media_id, "filename": nome}
        if legenda:
            documento["caption"] = legenda[:1024]
        return await self._post_mensagem({"recipient_type": "individual", "to": para, "type": "document", "document": documento})

    async def baixar_midia(self, media_id: str) -> tuple[bytes, str]:
        r = await self.http.get(f"{self.base}/{media_id}", headers=self._auth)
        if r.status_code >= 400:
            raise ErroWhatsApp(f"Mídia não encontrada ({r.status_code}): {r.text[:300]}")
        info = r.json()
        url, mime = info["url"], info.get("mime_type", "")
        if urlparse(url).scheme != "https":
            raise ErroWhatsApp("URL de mídia inesperada.")
        r = await self.http.get(url, headers=self._auth, follow_redirects=True)
        if r.status_code >= 400:
            raise ErroWhatsApp(f"Download falhou ({r.status_code}).")
        return r.content, mime
