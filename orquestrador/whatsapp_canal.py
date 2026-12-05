"""Canal WhatsApp: recebe o webhook da Meta, filtra, agrupa e responde.

Fluxo de uma mensagem:
1. Webhook chega → a API responde 200 na hora (a Meta reenvia se demorar).
2. Descarta duplicadas e números fora da lista autorizada (sem responder).
3. Agrupa mensagens seguidas do mesmo número: quem manda um PDF e depois
   digita o pedido gera UMA demanda, não duas.
4. Roda o orquestrador e devolve o texto em mensagens + o .docx completo.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from . import agentes, documento
from .anexos import Anexo, AnexoInvalido, normalizar_tipo, suportado
from .whatsapp_api import ClienteWhatsApp, ConfigWhatsApp
from .whatsapp_formato import montar_resposta, nome_arquivo

log = logging.getLogger(__name__)

MIME_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIN_CARACTERES = 8  # "ok", "obrigado" e afins não disparam uma análise paga

AJUDA = """*Orquestrador: hotel + escritório*

Mande a demanda em texto livre. Pode encaminhar PDF ou foto (intimação, contrato, extrato) e depois escrever o que precisa.

*Comandos*
/plano _texto_: mostra só quem trabalharia na demanda, sem executar (custa centavos)
/agente _id_ _texto_: chama um especialista direto
/agentes: lista os especialistas
/ajuda: esta mensagem

Toda resposta jurídica é minuta para revisão. O documento completo (.docx) chega logo após o texto."""


def assinatura_valida(app_secret: str, corpo: bytes, cabecalho: str | None) -> bool:
    """Confere o cabeçalho X-Hub-Signature-256 (HMAC-SHA256 do corpo bruto)."""
    if not app_secret or not cabecalho or not cabecalho.startswith("sha256="):
        return False
    esperado = hmac.new(app_secret.encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, cabecalho.removeprefix("sha256="))


def variantes_numero(numero: str) -> set[str]:
    """Celulares brasileiros às vezes chegam sem o nono dígito (5512 9xxxx-xxxx
    vira 5512 xxxx-xxxx). Considera as duas formas."""
    n = re.sub(r"\D", "", numero)
    variantes = {n}
    if n.startswith("55") and len(n) == 13 and n[4] == "9":
        variantes.add(n[:4] + n[5:])
    elif n.startswith("55") and len(n) == 12:
        variantes.add(n[:4] + "9" + n[4:])
    return variantes


def autorizado(numero: str, autorizados: frozenset[str]) -> bool:
    permitidos: set[str] = set()
    for a in autorizados:
        permitidos |= variantes_numero(a)
    return bool(variantes_numero(numero) & permitidos)


@dataclass
class MensagemRecebida:
    id: str
    de: str
    tipo: str  # texto | anexo | audio | outro
    texto: str = ""
    media_id: str | None = None
    media_mime: str = ""
    nome_arquivo: str = ""


def extrair_mensagens(payload: dict[str, Any], phone_number_id: str | None = None) -> list[MensagemRecebida]:
    mensagens: list[MensagemRecebida] = []
    for entrada in payload.get("entry", []):
        for mudanca in entrada.get("changes", []):
            valor = mudanca.get("value", {})
            if phone_number_id and valor.get("metadata", {}).get("phone_number_id") not in (None, phone_number_id):
                continue
            for m in valor.get("messages", []):
                tipo, base = m.get("type"), {"id": m.get("id", ""), "de": m.get("from", "")}
                if tipo == "text":
                    mensagens.append(MensagemRecebida(**base, tipo="texto", texto=m.get("text", {}).get("body", "")))
                elif tipo in ("document", "image"):
                    midia = m.get(tipo, {})
                    mime = midia.get("mime_type", "")
                    padrao = "imagem.jpg" if tipo == "image" else "documento"
                    mensagens.append(
                        MensagemRecebida(
                            **base,
                            tipo="anexo",
                            texto=midia.get("caption", ""),
                            media_id=midia.get("id"),
                            media_mime=mime,
                            nome_arquivo=midia.get("filename") or padrao,
                        )
                    )
                elif tipo in ("audio", "voice"):
                    mensagens.append(MensagemRecebida(**base, tipo="audio"))
                else:
                    mensagens.append(MensagemRecebida(**base, tipo="outro"))
    return mensagens


def interpretar_comando(texto: str) -> tuple[str, str | None, bool]:
    """Devolve (demanda sem o comando, agente forçado, só roteamento)."""
    t = texto.strip()
    m = re.match(r"^/plano\b\s*(.*)$", t, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip(), None, True
    m = re.match(r"^/agente\s+(\S+)\s*(.*)$", t, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(2).strip(), m.group(1).strip(), False
    return t, None, False


@dataclass
class Lote:
    para: str
    itens: list[MensagemRecebida] = field(default_factory=list)
    tarefa: asyncio.Task | None = None


class CanalWhatsApp:
    def __init__(
        self,
        cfg: ConfigWhatsApp,
        whatsapp: ClienteWhatsApp,
        processar: Callable[..., Awaitable[Any]],
        espera_texto: float = 8.0,
        espera_anexo: float = 45.0,
    ):
        self.cfg = cfg
        self.whatsapp = whatsapp
        self.processar = processar
        self.espera_texto = espera_texto
        self.espera_anexo = espera_anexo
        self._lotes: dict[str, Lote] = {}
        self._vistos: OrderedDict[str, None] = OrderedDict()
        self._tarefas: set[asyncio.Task] = set()

    # ── infraestrutura ──────────────────────────────────────────────────
    def _disparar(self, coro: Awaitable[Any]) -> asyncio.Task:
        tarefa = asyncio.ensure_future(coro)
        self._tarefas.add(tarefa)
        tarefa.add_done_callback(self._tarefas.discard)
        return tarefa

    def agendar(self, payload: dict[str, Any]) -> None:
        """Chamado pelo webhook: não bloqueia a resposta HTTP."""
        self._disparar(self.receber(payload))

    async def aguardar(self) -> None:
        """Espera tudo terminar (testes e desligamento)."""
        while self._tarefas:
            await asyncio.gather(*list(self._tarefas), return_exceptions=True)

    def _ja_visto(self, message_id: str) -> bool:
        if message_id in self._vistos:
            return True
        self._vistos[message_id] = None
        while len(self._vistos) > 2000:
            self._vistos.popitem(last=False)
        return False

    async def _responder(self, para: str, texto: str) -> None:
        try:
            await self.whatsapp.enviar_texto(para, texto)
        except Exception:
            log.exception("Falha ao enviar mensagem para %s", para)

    # ── recepção ────────────────────────────────────────────────────────
    async def receber(self, payload: dict[str, Any]) -> None:
        for m in extrair_mensagens(payload, self.cfg.phone_number_id):
            await self._tratar(m)

    async def _tratar(self, m: MensagemRecebida) -> None:
        if not m.id or self._ja_visto(m.id):
            return
        if not autorizado(m.de, self.cfg.numeros_autorizados):
            log.warning("Mensagem ignorada de número não autorizado: %s", m.de)
            return
        await self.whatsapp.marcar_lida(m.id)

        texto = m.texto.strip()
        comando = texto.lower()
        if m.tipo == "audio":
            await self._responder(m.de, "🎙️ Ainda não entendo áudio. Mande a demanda por escrito, por favor.")
            return
        if m.tipo == "outro":
            await self._responder(m.de, "Esse tipo de mensagem não é suportado. Mande texto, PDF ou foto.")
            return
        if comando in ("/ajuda", "ajuda", "/help", "/start", "menu"):
            await self._responder(m.de, AJUDA)
            return
        if comando.startswith("/agentes"):
            linhas = ["*Especialistas* (use com /agente id texto)"]
            linhas += [f"- `{i}`: {agentes.AGENTES[i].nome}" for i in agentes.ids()]
            await self._responder(m.de, "\n".join(linhas))
            return
        if m.tipo == "anexo" and not suportado(m.media_mime):
            await self._responder(m.de, f"⚠️ Formato não suportado ({m.media_mime or 'desconhecido'}). Aceito PDF, imagem e texto.")
            return
        if m.tipo == "texto" and len(texto) < MIN_CARACTERES:
            return

        lote = self._lotes.get(m.de)
        if lote is None:
            lote = self._lotes[m.de] = Lote(para=m.de)
        if lote.tarefa is not None:
            lote.tarefa.cancel()
        lote.itens.append(m)

        anexo_sem_texto = m.tipo == "anexo" and not texto
        espera = self.espera_anexo if anexo_sem_texto else self.espera_texto
        if anexo_sem_texto:
            await self._responder(
                m.de,
                f"📎 Recebi {m.nome_arquivo}. Se quiser, mande agora o que precisa sobre ele. "
                f"Começo a análise em {int(espera)}s.",
            )
        lote.tarefa = self._disparar(self._apos_espera(m.de, espera))

    async def _apos_espera(self, de: str, espera: float) -> None:
        await asyncio.sleep(espera)
        lote = self._lotes.pop(de, None)  # sem await entre o sleep e o pop
        if lote is not None:
            await self._processar_lote(lote)

    # ── processamento ───────────────────────────────────────────────────
    async def _baixar(self, item: MensagemRecebida) -> Anexo:
        dados, mime = await self.whatsapp.baixar_midia(item.media_id)
        return Anexo(nome=item.nome_arquivo, media_type=normalizar_tipo(mime or item.media_mime), dados=dados)

    async def _processar_lote(self, lote: Lote) -> None:
        para = lote.para
        try:
            texto = "\n\n".join(i.texto.strip() for i in lote.itens if i.texto.strip())
            demanda, agente, so_rotear = interpretar_comando(texto)
            anexos = [await self._baixar(i) for i in lote.itens if i.media_id]
            if not demanda:
                if not anexos:
                    await self._responder(para, "Faltou o texto da demanda. Mande /ajuda para ver como usar.")
                    return
                demanda = "Analise o(s) documento(s) anexo(s): diga do que se trata, o que precisa ser feito, prazos e riscos."
            if agente and agente not in agentes.AGENTES:
                await self._responder(para, f"Especialista desconhecido: {agente}. Mande /agentes para ver a lista.")
                return

            await self._responder(para, "⏳ Analisando. Costuma levar de 1 a 4 minutos.")
            ex = await self.processar(demanda, agente=agente, so_rotear=so_rotear, anexos=anexos)

            mensagens, precisa_documento = montar_resposta(ex)
            for msg in mensagens:
                await self.whatsapp.enviar_texto(para, msg)
            if precisa_documento and not so_rotear:
                await self.whatsapp.enviar_documento(
                    para,
                    documento.gerar(ex.markdown()),
                    nome_arquivo(ex),
                    MIME_DOCX,
                    legenda="Documento completo: resposta, fontes, anexos e custo.",
                )
        except AnexoInvalido as e:
            await self._responder(para, f"⚠️ {e}")
        except Exception as e:
            log.exception("Falha ao processar demanda de %s", para)
            await self._responder(para, f"❌ Não consegui concluir ({type(e).__name__}). Tente de novo em alguns minutos.")
