"""Anexos da demanda (PDF, imagem, texto) convertidos em blocos da API."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

TIPOS = {
    "application/pdf": "pdf",
    "image/jpeg": "imagem",
    "image/png": "imagem",
    "image/gif": "imagem",
    "image/webp": "imagem",
    "text/plain": "texto",
}
# Base64 aumenta ~33%; 20 MB de anexos ficam abaixo do limite de 32 MB por requisição.
LIMITE_BYTES = 20 * 1024 * 1024


class AnexoInvalido(ValueError):
    pass


def normalizar_tipo(media_type: str | None) -> str:
    return (media_type or "").split(";")[0].strip().lower()


def suportado(media_type: str | None) -> bool:
    return normalizar_tipo(media_type) in TIPOS


@dataclass(frozen=True)
class Anexo:
    nome: str
    media_type: str
    dados: bytes

    @property
    def tipo(self) -> str:
        return TIPOS[normalizar_tipo(self.media_type)]

    def bloco(self) -> dict[str, Any]:
        tipo = self.tipo
        if tipo == "texto":
            return {
                "type": "document",
                "source": {"type": "text", "media_type": "text/plain", "data": self.dados.decode("utf-8", errors="replace")},
                "title": self.nome,
            }
        dados = base64.standard_b64encode(self.dados).decode("ascii")
        if tipo == "pdf":
            return {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": dados},
                "title": self.nome,
            }
        return {"type": "image", "source": {"type": "base64", "media_type": normalizar_tipo(self.media_type), "data": dados}}


def validar(anexos: list[Anexo]) -> None:
    for a in anexos:
        if not suportado(a.media_type):
            raise AnexoInvalido(f"Formato não suportado: {a.nome} ({a.media_type}). Aceito PDF, imagem (JPG, PNG, WEBP, GIF) e texto.")
        if not a.dados:
            raise AnexoInvalido(f"Arquivo vazio: {a.nome}.")
    total = sum(len(a.dados) for a in anexos)
    if total > LIMITE_BYTES:
        raise AnexoInvalido(f"Anexos somam {total / 1_048_576:.1f} MB; o limite é {LIMITE_BYTES // 1_048_576} MB.")


def descrever(anexos: list[Anexo]) -> str:
    return ", ".join(f"{a.nome} ({a.tipo})" for a in anexos)


def conteudo(texto: str, anexos: list[Anexo] | None) -> str | list[dict[str, Any]]:
    """Mensagem do usuário: só texto, ou anexos primeiro e texto no fim
    (documentos antes da pergunta rendem respostas melhores)."""
    if not anexos:
        return texto
    return [a.bloco() for a in anexos] + [{"type": "text", "text": texto}]
