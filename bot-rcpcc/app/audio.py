"""Ouvir (transcrição) e falar (voz). Os dois são opcionais.

Claude não recebe áudio diretamente, por isso a transcrição usa Whisper (via Groq: ~US$0,04/hora
de áudio). A voz usa ElevenLabs, que tem o português mais natural do mercado hoje.
"""
from __future__ import annotations

import logging
import re

import httpx

from .config import settings

log = logging.getLogger("audio")


def _sem_segredo(texto: object) -> str:
    """Nunca devolve nem registra a chave em mensagens de erro."""
    t = re.sub(r"gsk_[A-Za-z0-9]+", "gsk_***", str(texto))
    return re.sub(r"(?i)bearer\s+\S+", "Bearer ***", t)[:300]


async def _groq(audio: bytes, mimetype: str) -> httpx.Response:
    mimetype = (mimetype or "audio/ogg").split(";")[0]
    ext = {"audio/ogg": "ogg", "audio/opus": "ogg", "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a",
           "audio/aac": "m4a", "audio/x-m4a": "m4a", "audio/wav": "wav", "audio/x-wav": "wav",
           "audio/webm": "webm", "video/mp4": "mp4"}.get(mimetype, "ogg")
    async with httpx.AsyncClient(timeout=60) as c:
        return await c.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings().groq_api_key}"},
            # "prompt" ensina o nome da assistente (sem ele, "Dani" costuma virar "Daniel")
            data={"model": "whisper-large-v3", "language": "pt", "response_format": "text", "prompt": "Dani"},
            files={"file": (f"audio.{ext}", audio, "audio/ogg" if ext == "ogg" else mimetype)},
        )


# frases que o Whisper "inventa" em áudio mudo ou só com ruído (vêm de legendas de vídeo usadas no treino)
_FANTASMAS = re.compile(r"legenda|amara\.org|obrigad[oa] por assistir|inscreva-se|se inscreva|"
                        r"tchau,? tchau|^\W*(m+|h+m+)\W*$", re.IGNORECASE)


def _fantasma(texto: str) -> bool:
    return len(texto) < 80 and bool(_FANTASMAS.search(texto))


async def transcrever(audio: bytes, mimetype: str) -> str | None:
    if not settings().groq_api_key:
        return None
    try:
        r = await _groq(audio, mimetype)
    except httpx.HTTPError as e:
        log.error("Transcrição falhou (rede): %s", _sem_segredo(e))
        return None
    if r.status_code != 200:
        log.error("Transcrição falhou: %s %s", r.status_code, _sem_segredo(r.text))
        return None
    texto = r.text.strip()
    if _fantasma(texto):
        log.info("Transcrição descartada (frase fantasma do Whisper): %s", texto)
        return None
    return texto


def _wav_silencio(segundos: float = 1.0, taxa: int = 16000) -> bytes:
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(taxa)
        w.writeframes(b"\x00\x00" * int(taxa * segundos))
    return buf.getvalue()


async def diagnostico(audio_real: tuple[bytes, str] | None = None) -> dict:
    """Confere a transcrição: chave configurada, chave aceita pela Groq e, se vier, um áudio real."""
    if not settings().groq_api_key:
        return {"ok": False, "problema": "Falta a chave GROQ_API_KEY no Railway (Variables). Sem ela a Dani não "
                                         "ouve áudios."}
    dados, mime = audio_real or (_wav_silencio(), "audio/wav")
    try:
        r = await _groq(dados, mime)
    except httpx.HTTPError as e:
        return {"ok": False, "problema": f"Não consegui falar com a Groq: {_sem_segredo(e)}"}
    if r.status_code == 401:
        return {"ok": False, "problema": "A Groq recusou a chave (inválida ou apagada). Gere outra em "
                                         "console.groq.com e troque GROQ_API_KEY no Railway."}
    if r.status_code != 200:
        return {"ok": False, "problema": f"A Groq respondeu HTTP {r.status_code}: {_sem_segredo(r.text)}"}
    return {"ok": True, "transcricao": r.text.strip()[:500]}


async def sintetizar(texto: str) -> bytes | None:
    s = settings()
    if not (s.elevenlabs_api_key and s.elevenlabs_voice_id):
        return None
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{s.elevenlabs_voice_id}",
            headers={"xi-api-key": s.elevenlabs_api_key, "accept": "audio/mpeg"},
            json={"text": texto, "model_id": "eleven_multilingual_v2",
                  "voice_settings": {"stability": 0.5, "similarity_boost": 0.8}},
        )
    if r.status_code != 200:
        log.error("Voz falhou: %s %s", r.status_code, r.text[:300])
        return None
    return r.content


def audio_disponivel() -> bool:
    s = settings()
    return bool(s.elevenlabs_api_key and s.elevenlabs_voice_id)
