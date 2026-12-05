"""Andamento de processos para clientes do escritório.

Duas fontes, as duas ligadas ao contato do Digisac (ou seja, ao número de WhatsApp do cliente):

1. Observação do contato no Digisac. A equipe escreve linhas que começam com "Andamento:"; só essas linhas podem
   ser repassadas ao cliente. O restante da observação é interno e nunca sai daqui.
2. Números de processo no padrão CNJ escritos na observação. A Dani consulta a API pública do DataJud (CNJ) e
   recebe as últimas movimentações. Processos em segredo de justiça não aparecem, e o DataJud pode atrasar alguns
   dias em relação ao site do tribunal.

A Dani nunca consulta um número que o próprio contato digita: só os que a equipe anotou no contato dele.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime

import httpx

from .config import settings

log = logging.getLogger("processos")

DATAJUD_URL = "https://api-publica.datajud.cnj.jus.br/api_publica_{alias}/_search"
_CNJ = re.compile(r"(?<!\d)(\d{7})-?(\d{2})\.?(\d{4})\.?(\d)\.?(\d{2})\.?(\d{4})(?!\d)")
_ANDAMENTO = re.compile(r"^\s*andamento\s*[:\-]\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_TJ = ["tjac", "tjal", "tjap", "tjam", "tjba", "tjce", "tjdft", "tjes", "tjgo", "tjma", "tjmt", "tjms", "tjmg",
       "tjpa", "tjpb", "tjpr", "tjpe", "tjpi", "tjrj", "tjrn", "tjrs", "tjro", "tjrr", "tjsc", "tjse", "tjsp", "tjto"]


def _digito_ok(n: str) -> bool:
    """Confere o dígito verificador do número CNJ (módulo 97), para não confundir com telefone ou CPF."""
    seq, dv = n[:7], n[7:9]
    resto = int(seq + n[9:20] + "00") % 97
    return int(dv) == 98 - resto


def numeros_cnj(texto: str | None) -> list[str]:
    vistos: list[str] = []
    for m in _CNJ.finditer(texto or ""):
        n = "".join(m.groups())
        if _digito_ok(n) and n not in vistos:
            vistos.append(n)
    return vistos


def formatar(n: str) -> str:
    return f"{n[:7]}-{n[7:9]}.{n[9:13]}.{n[13]}.{n[14:16]}.{n[16:]}"


def alias_tribunal(n: str) -> str | None:
    justica, tr = n[13], int(n[14:16])
    if justica == "8" and 1 <= tr <= len(_TJ):
        return _TJ[tr - 1]
    if justica == "4" and 1 <= tr <= 6:
        return f"trf{tr}"
    if justica == "5" and 1 <= tr <= 24:
        return f"trt{tr}"
    if justica == "3":
        return "stj"
    return None


def andamento_da_equipe(observacao: str | None) -> list[str]:
    return [m.group(1).strip() for m in _ANDAMENTO.finditer(observacao or "") if m.group(1).strip()]


def _data(valor) -> str:
    v = str(valor or "")
    for fmt, tam in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y%m%d%H%M%S", 14), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(v[:tam], fmt).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return v[:10]


def _resumir(hits: list[dict], n: str, alias: str) -> dict:
    movs, classe, orgao, grau = [], None, None, []
    for h in hits:
        src = h.get("_source") or {}
        classe = classe or (src.get("classe") or {}).get("nome")
        orgao = orgao or (src.get("orgaoJulgador") or {}).get("nome")
        if src.get("grau"):
            grau.append(src["grau"])
        for mv in src.get("movimentos") or []:
            compl = "; ".join(filter(None, ((c.get("descricao") or c.get("nome") or "")
                                            for c in mv.get("complementosTabelados") or [])))
            movs.append((str(mv.get("dataHora") or ""), mv.get("nome") or "", compl))
    movs.sort(key=lambda x: x[0], reverse=True)
    return {
        "numero": formatar(n), "tribunal": alias.upper(), "classe": classe, "orgao_julgador": orgao,
        "graus": sorted(set(grau)),
        "ultimas_movimentacoes": [{"data": _data(d), "movimento": nome, **({"detalhe": c} if c else {})}
                                  for d, nome, c in movs[:6]],
    }


_CACHE: dict[str, tuple[float, dict]] = {}
CACHE_SEGUNDOS = 6 * 3600   # andamento não muda de minuto a minuto; poupa o DataJud, que vive sobrecarregado
PAUSA_FALHA = 15 * 60       # depois de uma falha, a Dani não espera o DataJud por 15 minutos
_fora_ate = 0.0


async def consultar_datajud(n: str) -> dict:
    alias = alias_tribunal(n)
    if not alias:
        return {"numero": formatar(n), "erro": "tribunal fora da consulta automática"}
    global _fora_ate
    guardado = _CACHE.get(n)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]
    s = settings()
    indisponivel = {"numero": formatar(n), "erro": "consulta ao tribunal indisponível agora"}
    if time.time() < _fora_ate:
        return indisponivel
    for tentativa in range(2):
        if tentativa:
            await asyncio.sleep(3)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=6)) as c:
                r = await c.post(DATAJUD_URL.format(alias=alias),
                                 headers={"Authorization": f"APIKey {s.datajud_api_key}",
                                          "Content-Type": "application/json"},
                                 json={"query": {"match": {"numeroProcesso": n}}, "size": 5})
        except httpx.HTTPError as e:
            log.warning("DataJud fora do ar (%s): %s %s", formatar(n), type(e).__name__, e)
            continue
        if r.status_code in (429, 502, 503, 504):  # CNJ sobrecarregado: tenta mais uma vez
            log.warning("DataJud ocupado (%s) para %s", r.status_code, formatar(n))
            continue
        if r.status_code != 200:
            log.warning("DataJud respondeu %s para %s: %s", r.status_code, formatar(n), r.text[:200])
            return indisponivel
        hits = (r.json().get("hits") or {}).get("hits") or []
        res = (_resumir(hits, n, alias) if hits else
               {"numero": formatar(n), "erro": "não encontrado na base pública (pode ser sigiloso ou recente)"})
        _CACHE[n] = (time.time(), res)
        return res
    _fora_ate = time.time() + PAUSA_FALHA
    return indisponivel


async def andamento_do_contato(contato: dict) -> dict:
    from .clientes import por_telefone
    obs = contato.get("note") or ""
    equipe = andamento_da_equipe(obs)
    nums = numeros_cnj(obs)
    ficha = por_telefone((contato.get("data") or {}).get("number") or contato.get("number"))
    for n in (ficha or {}).get("processos") or []:  # processos do Astrea: só quando o TELEFONE é do cliente
        if n not in nums:
            nums.append(n)
    nums = nums[:5]
    try:  # em paralelo e com teto: o cliente não pode ficar esperando o tribunal
        processos = list(await asyncio.wait_for(asyncio.gather(*(consultar_datajud(n) for n in nums)), 30))
    except asyncio.TimeoutError:
        processos = [{"numero": formatar(n), "erro": "consulta ao tribunal indisponível agora"} for n in nums]
    return {"andamento_da_equipe": equipe, "processos": processos}
