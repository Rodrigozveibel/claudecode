"""Cadastro de clientes do escritório (nomes) e reconhecimento pelo nome.

A lista NÃO fica no código nem no GitHub (dado pessoal, LGPD): é enviada ao banco de dados do servidor pelo
endpoint /clientes e guardada na tabela kv.

Reconhecer pelo nome só muda o TOM do atendimento (acolher como cliente, sem venda). Informação de caso continua
presa ao número de WhatsApp (observação do contato no Digisac), então ninguém obtém notícia de processo só por
dizer um nome que está na lista.

Força do reconhecimento:
  forte -> o nome bate com UM cliente: nome + sobrenome final, ou 3 partes do nome, ou nome de empresa distintivo
  fraca -> parece, mas é ambíguo (ex.: só nome e nome do meio, que podem bater com mais de um cliente): a Dani confirma na conversa
"""
from __future__ import annotations

import json
import re
import unicodedata

from . import db

_PARTICULAS = {"de", "da", "do", "das", "dos", "e", "d"}
_TITULOS = {"dr", "dra", "sr", "sra", "srta", "prof", "profa", "adv"}
_SUFIXOS_PJ = re.compile(r"\b(ltda|me|epp|eireli|s\s*/\s*a|s\s*/\s*c|ss|sc|spe|sa)\b\.?")
_GENERICAS_PJ = {
    "comercial", "com", "construtora", "construcoes", "engenharia", "empreendimentos", "transporte",
    "transportadora", "turismo", "hotel", "hotelaria", "pousada", "locacao", "locacoes", "veiculos", "servico",
    "servicos", "distribuicao", "online", "conteudo", "comunicacao", "digital", "midia", "cursos",
    "aperfeicoamento", "centro", "educacional", "clinica", "pediatrica", "deposito", "moveis", "planejados",
    "decoracao", "oficina", "imoveis", "incorporacao", "imobiliaria", "holding", "varejista", "optica",
    "relojoaria", "instalacao", "vidros", "telas", "importacao", "acessorios", "industriais", "desenvolvimento",
    "empresarial", "associacao", "assoc", "amigos", "loteamento", "buffet", "eventos", "marmoraria", "eco",
    "nova", "geracao", "casa", "telhas", "lancha", "professores", "servidores", "magisterio", "oficial", "sp",
    # cidades e região: "Silva Padaria Cidade X" não pode virar o cliente "Padaria Cidade X"
    "taubate", "ubatuba", "tremembe", "pinda", "pindamonhangaba", "cacapava", "jacarei", "sjc", "sao", "jose",
    "campos", "jordao", "vale", "paraiba", "litoral", "norte",
}


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def tokens_pessoa(nome: str) -> list[str]:
    t = re.sub(r"[^a-z0-9 ]", " ", _sem_acento(nome or "").lower())
    return [p for p in t.split() if len(p) > 1 and p not in _PARTICULAS and p not in _TITULOS]


def tokens_empresa(nome: str) -> list[str]:
    t = _SUFIXOS_PJ.sub(" ", _sem_acento(nome or "").lower())
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return [p for p in t.split() if p not in _PARTICULAS]


def chave_telefone(numero: str | None) -> str | None:
    """DDD + 8 últimos dígitos (o 9 extra do celular e o 55 não importam). Sem DDD: só os 8 últimos."""
    d = re.sub(r"\D", "", str(numero or ""))
    if d.startswith("55") and len(d) >= 12:
        d = d[2:]
    d = d.lstrip("0")
    if len(d) < 8:
        return None
    return (d[:2] + d[-8:]) if len(d) >= 10 else d[-8:]


def _mesmo_telefone(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) == 8 and a[-8:] == b[-8:])


def montar_cadastro(pessoas_juridicas: list[str], pessoas_fisicas: list[str],
                    fichas: list[dict] | None = None) -> list[dict]:
    """Transforma a lista do escritório em entradas pesquisáveis. Parênteses viram nomes alternativos:
    'Grupo Alfa Ltda (Restaurante Beira Rio)' e 'Tiago (Oficina do Tiago / Bar do Porto)'.
    fichas (da planilha do Astrea): [{"nome", "tipo"?, "telefones": [...], "processos": [...]}]; juntam-se ao
    cliente de mesmo nome ou viram um cliente novo."""
    from .processos import numeros_cnj
    cadastro = []
    for tipo, nomes in (("pj", pessoas_juridicas), ("pf", pessoas_fisicas)):
        for bruto in nomes:
            bruto = (bruto or "").strip()
            if not bruto:
                continue
            principal = re.sub(r"\(.*?\)", "", bruto).strip()
            apelidos = [a.strip() for grupo in re.findall(r"\((.*?)\)", bruto) for a in grupo.split("/") if a.strip()]
            cadastro.append({"nome": bruto, "tipo": tipo, "principal": principal,
                             "apelidos_pj": apelidos if tipo == "pf" else [principal, *apelidos],
                             "telefones": [], "processos": []})
    por_nome = {" ".join(tokens_pessoa(c["principal"])): c for c in cadastro}
    for f in fichas or []:
        nome = (f.get("nome") or "").strip()
        if not nome:
            continue
        c = por_nome.get(" ".join(tokens_pessoa(nome)))
        if c is None:
            tipo = f.get("tipo") or ("pj" if _SUFIXOS_PJ.search(_sem_acento(nome).lower()) else "pf")
            c = {"nome": nome, "tipo": tipo, "principal": nome, "apelidos_pj": [nome] if tipo == "pj" else [],
                 "telefones": [], "processos": []}
            cadastro.append(c)
            por_nome[" ".join(tokens_pessoa(nome))] = c
        for tel in f.get("telefones") or []:
            k = chave_telefone(tel)
            if k and k not in c["telefones"]:
                c["telefones"].append(k)
        for proc in f.get("processos") or []:
            for n in numeros_cnj(str(proc)):
                if n not in c["processos"]:
                    c["processos"].append(n)
    return cadastro


def por_telefone(numero: str | None, cadastro: list[dict] | None = None) -> dict | None:
    """Cliente cujo telefone (vindo do Astrea) é o deste WhatsApp. Só isso libera processos para a Dani."""
    k = chave_telefone(numero)
    if not k:
        return None
    for c in carregar() if cadastro is None else cadastro:
        if any(_mesmo_telefone(k, t) for t in c.get("telefones") or []):
            return c
    return None


def salvar(cadastro: list[dict]) -> None:
    db.kv_set("clientes", json.dumps(cadastro, ensure_ascii=False))


def carregar() -> list[dict]:
    try:
        return json.loads(db.kv_get("clientes") or "[]")
    except ValueError:
        return []


def _casa_pessoa(cand: list[str], alvo: list[str]) -> bool:
    return len(cand) >= 2 and cand[0] == alvo[0] and set(cand) <= set(alvo)


def _casa_empresa(cand: list[str], alvo: list[str]) -> str | None:
    """None = não casa; 'forte' = casa com palavra distintiva; 'fraca' = só palavras genéricas em comum."""
    if not cand or not alvo:
        return None
    if set(cand) == set(alvo):
        # nome idêntico ao da lista ("Padaria Estrela Dourada"); com uma palavra só ("Zorbex") a Dani confirma
        return "forte" if len(alvo) >= 2 or (alvo[0] not in _GENERICAS_PJ and len(alvo[0]) >= 5) else "fraca"
    if len(cand) == 1:
        # uma palavra que aparece no nome da empresa ("Zorbex", "Prado"): pode ser sobrenome, confirma
        return "fraca" if cand[0] in alvo and cand[0] not in _GENERICAS_PJ and len(cand[0]) >= 5 else None
    if set(alvo) <= set(cand) and len(cand) <= len(alvo) + 2:
        # o contato tem palavras a mais ("Silva Ferragens Taubaté" x cliente "Taubaté Ferragens"): pode ser outra
        # empresa com nome parecido, então a Dani confirma na conversa
        return "fraca"
    if set(cand) <= set(alvo):
        return "forte" if any(p not in _GENERICAS_PJ and len(p) >= 3 for p in cand) else "fraca"
    return None


def reconhecer(nome: str | None, cadastro: list[dict] | None = None) -> dict | None:
    """Procura o nome no cadastro. Devolve {"forca": "forte"|"fraca", "clientes": [nomes]} ou None."""
    if not nome or not nome.strip():
        return None
    cadastro = carregar() if cadastro is None else cadastro
    cand_pf, cand_pj = tokens_pessoa(nome), tokens_empresa(nome)
    achados_pf, achados_pj = [], []
    for c in cadastro:
        if c["tipo"] == "pf":
            alvo = tokens_pessoa(c["principal"])
            if len(alvo) >= 2 and _casa_pessoa(cand_pf, alvo):
                achados_pf.append((c["nome"], cand_pf[-1] == alvo[-1] or len(cand_pf) >= 3))
        for apelido in c["apelidos_pj"]:
            forca = _casa_empresa(cand_pj, tokens_empresa(apelido))
            if forca:
                achados_pj.append((c["nome"], forca == "forte"))
                break
    if achados_pj:
        forte = len(achados_pj) == 1 and achados_pj[0][1]
        return {"forca": "forte" if forte else "fraca", "clientes": [n for n, _ in achados_pj][:3]}
    if achados_pf:
        forte = len(achados_pf) == 1 and achados_pf[0][1]
        return {"forca": "forte" if forte else "fraca", "clientes": [n for n, _ in achados_pf][:3]}
    return None
