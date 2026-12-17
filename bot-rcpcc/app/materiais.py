"""Materiais que a Dani manda aos leads: decisões, depoimentos, apresentação do escritório e checklist.

Ficam no servidor (pasta materiais ao lado do banco, no volume do Railway), NUNCA no GitHub: o repositório é público
e esses arquivos podem ter dados de terceiros. O advogado manda o arquivo pelo WhatsApp e diz
"Dani, guarda como decisão"; a Dani guarda aqui e passa a usar nas conversas.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import time
from pathlib import Path

from . import db
from .config import settings

log = logging.getLogger("materiais")

TIPOS = {"decisao": "decisão favorável (anonimizada)", "depoimentos": "depoimento ou avaliação de cliente",
         "apresentacao": "apresentação do escritório", "checklist": "lista de documentos para a ação"}
MAXIMO = 3                    # por tipo (a Dani manda até 3 de cada)
TAMANHO_MAX = 15_000_000      # o WhatsApp recusa arquivos muito grandes
EXTENSOES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
             "video/mp4": ".mp4"}
_REPO = Path(__file__).resolve().parent.parent / "knowledge" / "materiais"


def pasta() -> Path:
    base = Path(__file__).resolve().parent.parent
    return base / settings().db_path.rsplit("/", 1)[0] / "materiais"


def listar(tipo: str) -> list[Path]:
    """Arquivos do tipo, primeiro os do servidor; os da pasta do repositório só completam (hoje ela está vazia)."""
    achados = []
    for p in (pasta(), _REPO):
        if p.exists():
            achados += [f for f in sorted(p.glob(f"{tipo}-*")) + sorted(p.glob(f"{tipo}.*")) if f.is_file()]
    vistos, unicos = set(), []
    for f in achados:
        if f.name not in vistos:
            vistos.add(f.name)
            unicos.append(f)
    return unicos[:MAXIMO]


def mime(f: Path) -> str:
    return mimetypes.guess_type(f.name)[0] or "application/octet-stream"


def resumo() -> dict[str, list[str]]:
    return {t: [f.name for f in listar(t)] for t in TIPOS}


def guardar(tipo: str, dados: bytes, mimetype: str) -> dict:
    if tipo not in TIPOS:
        return {"ok": False, "erro": f"Tipo inválido. Use: {', '.join(TIPOS)}."}
    ext = EXTENSOES.get((mimetype or "").split(";")[0].strip())
    if not ext:
        return {"ok": False, "erro": f"Formato não aceito ({mimetype}). Mande PDF, foto (JPG/PNG) ou vídeo MP4."}
    if len(dados) > TAMANHO_MAX:
        return {"ok": False, "erro": "Arquivo grande demais para o WhatsApp (máximo 15 MB)."}
    p = pasta()
    p.mkdir(parents=True, exist_ok=True)
    usados = {f.stem for f in p.glob(f"{tipo}-*")}
    livre = next((n for n in range(1, MAXIMO + 1) if f"{tipo}-{n}" not in usados), None)
    if livre is None:
        return {"ok": False, "erro": f"Já há {MAXIMO} arquivos de {tipo} (o máximo). Peça para apagar um antes.",
                "atuais": [f.name for f in listar(tipo)]}
    destino = p / f"{tipo}-{livre}{ext}"
    destino.write_bytes(dados)
    log.info("Material guardado: %s (%s bytes)", destino.name, len(dados))
    return {"ok": True, "arquivo": destino.name, "atuais": [f.name for f in listar(tipo)]}


def apagar(tipo: str, numero: int | None = None) -> list[str]:
    """Apaga um arquivo do tipo (pelo número) ou todos. Só os do servidor."""
    p = pasta()
    alvos = [f for f in p.glob(f"{tipo}-*") if numero is None or f.stem == f"{tipo}-{numero}"] if p.exists() else []
    for f in alvos:
        f.unlink()
    return sorted(f.name for f in alvos)


# ------------------------------------------------------------------ arquivos que o advogado mandou no WhatsApp
JANELA = 2 * 3600  # só arquivos das últimas 2 horas


def _ja_guardados() -> dict:
    return json.loads(db.kv_get("materiais_msgs") or "{}")


def pendentes(msgs: list[dict], agora: float | None = None) -> list[dict]:
    """Fotos/PDFs/vídeos que o advogado mandou nas últimas 2h e ainda não foram guardados (mais antigo primeiro)."""
    from datetime import datetime
    agora = agora or time.time()
    feitos = _ja_guardados()
    out = []
    for m in msgs:
        if m.get("isFromMe") or m.get("type") not in ("image", "document", "video") or m.get("id") in feitos:
            continue
        quando = m.get("timestamp") or m.get("createdAt") or ""
        try:
            t = datetime.fromisoformat(str(quando).replace("Z", "+00:00")).timestamp()
        except ValueError:
            t = agora
        if agora - t <= JANELA:
            out.append(m)
    return list(reversed(out))  # listar_mensagens vem do mais novo para o mais antigo


def marcar_guardado(msg_id: str, arquivo: str) -> None:
    feitos = _ja_guardados()
    feitos[msg_id] = arquivo
    db.kv_set("materiais_msgs", json.dumps(dict(list(feitos.items())[-200:])))
