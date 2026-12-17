"""Ordens do advogado para a Dani, pelo WhatsApp do escritório.

O advogado escreve do número configurado em ADVOGADO_WHATSAPP para o número do escritório, começando com "Dani":
    "Dani, manda o contrato para o João Silva, 12 98888-7777, revisional contra o Pan, dívida de 28 mil."
Pode ser por texto, áudio (com a transcrição ligada) ou com fotos/PDF dos documentos do cliente.

O advogado não precisa passar o telefone: a Dani acha o cliente no Digisac pelo nome (`buscar_cliente`), lê a
conversa dele (`ler_conversa`, inclusive fotos de documentos) e escreve na mesma conversa.

Fluxo do contrato de um cliente que o advogado fechou por fora (no particular):
1. A Dani entende a ordem, acha o cliente e chama `preparar_contrato`.
2. Ela escreve ao cliente pelo WhatsApp do escritório. Se faltarem dados do contratante, ela mesma pede ao cliente e,
   com os dados, segue o fechamento normal (minutas e link de aprovação para o advogado). Com os dados completos (ou se
   o advogado disser que preenche), o link de aprovação vai direto para o advogado.
3. Aprovado, o contrato vai ao ZapSign e a Dani manda o link de assinatura ao cliente pelo WhatsApp do escritório.
Nada vai para assinatura sem o toque do advogado na página de aprovação.
"""
from __future__ import annotations

import json
import logging
import re
import base64
import time
import unicodedata
from contextvars import ContextVar
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import assinatura, db, digisac, documentos, honorarios, imagens, materiais, zapsign
from .validacao import _padrao_txt
from .config import settings

log = logging.getLogger("comandos")

SESSAO = 12 * 3600  # a conversa com o advogado guarda o contexto por 12 horas
_quem: ContextVar[str | None] = ContextVar("quem_ordena", default=None)  # contato que deu a ordem em curso


# ---------------------------------------------------------------- quem pode dar ordens
def _ult8(t) -> str:
    return re.sub(r"\D", "", str(t or ""))[-8:]


def equipe() -> dict[str, dict]:
    """Contatos da equipe autorizados (EQUIPE_WHATSAPP): {contact_id: {"numero", "nome"}}."""
    return json.loads(db.kv_get("contatos_equipe") or "{}")


def numeros_equipe() -> list[str]:
    """Números autorizados: EQUIPE_WHATSAPP (Railway) + os cadastrados no servidor (/equipe), sem repetir."""
    todos = [*settings().lista("equipe_whatsapp"), *json.loads(db.kv_get("equipe_numeros") or "[]")]
    vistos, saida = set(), []
    for n in todos:
        if len(_ult8(n)) == 8 and _ult8(n) not in vistos:
            vistos.add(_ult8(n)); saida.append(n)
    return saida


def cadastrar_numero(numero: str) -> bool:
    d = re.sub(r"\D", "", numero or "")
    if len(d) < 10:
        return False
    lista = [n for n in json.loads(db.kv_get("equipe_numeros") or "[]") if _ult8(n) != _ult8(d)] + [d]
    db.kv_set("equipe_numeros", json.dumps(lista))
    return True


def descadastrar_numero(numero: str) -> None:
    alvo = _ult8(numero)
    db.kv_set("equipe_numeros", json.dumps([n for n in json.loads(db.kv_get("equipe_numeros") or "[]")
                                            if _ult8(n) != alvo]))
    db.kv_set("contatos_equipe", json.dumps({c: m for c, m in equipe().items() if _ult8(m.get("numero")) != alvo},
                                            ensure_ascii=False))


def numero_da_equipe(telefone) -> str | None:
    """O número autorizado que é este telefone (compara os 8 últimos dígitos), se houver."""
    alvo = _ult8(telefone)
    if len(alvo) < 8:
        return None
    return next((n for n in numeros_equipe() if _ult8(n) == alvo), None)


def registrar_equipe(cid: str, numero: str, nome: str | None = None) -> None:
    e = {k: v for k, v in equipe().items() if _ult8(v.get("numero")) != _ult8(numero)}  # número mudou de contato
    e[cid] = {"numero": numero, "nome": nome or (e.get(cid) or {}).get("nome")}
    db.kv_set("contatos_equipe", json.dumps(e, ensure_ascii=False))


def eh_comandante(cid: str | None) -> bool:
    """Quem dá ordens à Dani: o advogado e a equipe autorizada (com número ainda em EQUIPE_WHATSAPP)."""
    if not cid:
        return False
    if cid == db.kv_get("contato_advogado"):
        return True
    membro = equipe().get(cid)
    return bool(membro and numero_da_equipe(membro.get("numero")))


def _comandantes() -> set[str]:
    return {c for c in [db.kv_get("contato_advogado"), *equipe()] if c}


def _numeros_proibidos_como_cliente() -> set[str]:
    s = settings()
    return {_ult8(n) for n in [s.advogado_whatsapp, *numeros_equipe()] if len(_ult8(n)) == 8}


def _destino() -> str:
    """WhatsApp de quem deu a ordem (minutas e links de aprovação vão para ele): equipe ou advogado."""
    membro = equipe().get(_quem.get() or "")
    return (membro or {}).get("numero") or settings().advogado_whatsapp


def _quem_fala() -> str:
    membro = equipe().get(_quem.get() or "")
    if not membro:
        return ""
    s = settings()
    nome = (membro.get("nome") or "alguém da equipe").split(" ")[0].title()
    return (f"\nAGORA quem fala com você é {nome}, da equipe do escritório, autorizada pelo "
            f"{s.nome_tratamento_advogado} a dar as mesmas ordens que ele. Chame pelo nome. Nas regras abaixo, "
            f"\"ele\" e \"o advogado\" valem para quem está falando; minutas e links de aprovação vão para o "
            "WhatsApp de quem pediu.")
SEM_RESPOSTA = "[SEM RESPOSTA]"
CAMPOS_CONTRATANTE = {"nome_completo": "nome completo", "cpf": "CPF", "rg": "RG", "estado_civil": "estado civil",
                      "profissao": "profissão", "endereco_com_cep": "endereço com CEP", "email": "e-mail"}


def _txt(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\[[^\]]*\]:?", " ", t).strip()


def chamou_a_dani(conteudo: list[dict]) -> bool:
    """A mensagem começa chamando a Dani ("Dani, ...", "Oi Dani", "Bom dia, Dani")."""
    # a transcrição de áudio às vezes escreve "Daniel", "Danny" ou "Dany" no lugar de "Dani"
    padrao = re.compile(r"^\W*(?:(?:oi|ola|ei|e ai|bom dia|boa tarde|boa noite)\W+)?(?:dani|daniel|danny|dany)\b")
    return any(padrao.search(_txt(b.get("text", ""))) for b in conteudo if b.get("type") == "text")


def _chave_sessao() -> str:
    quem = _quem.get()
    return f"admin_sessao:{quem}" if quem and quem in equipe() else "admin_sessao"  # uma conversa por pessoa


def _sessao() -> dict:
    s = json.loads(db.kv_get(_chave_sessao()) or "{}")
    return s if s.get("ate", 0) > time.time() else {}


def _internacional(d: str) -> bool:
    """11 dígitos sem o 9 na 3ª posição não é celular brasileiro (DDD + 9xxxx-xxxx): já vem com o código do país."""
    return len(d) == 11 and d[2] != "9"


def _telefone(t: str | None) -> str | None:
    """WhatsApp só com dígitos e código do país. Brasil sem o 55 ganha o 55; número de fora do Brasil vem com +
    (ou 00) e o código do país, como "+41 70 000 00 01"."""
    t = (t or "").strip()
    d = re.sub(r"\D", "", t)
    if t.startswith("00"):
        d = d[2:]
    if t.startswith(("+", "00")) or _internacional(d):
        if d.startswith("55"):
            return d if len(d) in (12, 13) else None
        return d if 8 <= len(d) <= 15 else None
    if len(d) in (10, 11):
        d = "55" + d
    return d if len(d) in (12, 13) and d.startswith("55") else None


def _variantes(n: str) -> list[str]:
    """Celular brasileiro com e sem o 9 extra: no WhatsApp, parte das contas antigas ficou sem ele."""
    if n.startswith("55") and len(n) == 13 and n[4] == "9":
        return [n, n[:4] + n[5:]]
    if n.startswith("55") and len(n) == 12 and n[4] in "6789":
        return [n, n[:4] + "9" + n[4:]]
    return [n]


def _nao_tem_whatsapp(e: Exception) -> bool:
    return "does not exist" in (getattr(getattr(e, "response", None), "text", "") or "")


def _divida_txt(v) -> str:
    return honorarios._brl(float(v)) if v else "não informada"


def _fmt_tel(d: str) -> str:
    d = re.sub(r"\D", "", d or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    elif _internacional(d) or len(d) > 11:
        return f"+{d}"
    return f"({d[:2]}) {d[2:-4]}-{d[-4:]}" if len(d) in (10, 11) else d


def _quando(iso: str | None) -> str:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(
            ZoneInfo(settings().fuso)).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return ""


_VAZIAS = {"dos", "das", "cliente", "senhor", "senhora", "dona", "seu", "contrato", "para", "com"}


def _palavras(termo: str) -> list[str]:
    return [p for p in _txt(termo).split() if len(p) >= 3 and p not in _VAZIAS]


def _pontos(palavras: list[str], nomes: str, resto: str = "") -> int:
    """3 por palavra no nome (início de palavra), 1 por palavra só no resumo do caso."""
    nomes, resto = _txt(nomes), _txt(resto)
    return sum(3 if re.search(rf"\b{re.escape(p)}", nomes) else 1 if re.search(rf"\b{re.escape(p)}", resto) else 0
               for p in palavras)


def _nomes_do_lead(d: dict) -> str:
    return f"{d.get('nome') or ''} {(d.get('contratante') or {}).get('nome_completo') or ''}"


def _resto_do_lead(d: dict) -> str:
    return " ".join(str(d.get(k) or "") for k in ("observacoes", "resumo", "historia"))


async def _buscar(a: dict) -> dict:
    """Procura o cliente pelo nome nos atendimentos da Dani e nos contatos do Digisac."""
    termo = (a.get("nome") or "").strip()
    palavras = _palavras(termo)
    if not palavras:
        return {"ok": False, "erro": "Diga um nome (ou parte do nome) do cliente para eu procurar."}
    leads = {r["contact_id"]: r for r in db.listar_leads()}
    locais = {cid: _pontos(palavras, _nomes_do_lead(r["dados"]), _resto_do_lead(r["dados"]))
              for cid, r in leads.items()}
    locais = dict(sorted(((c, p) for c, p in locais.items() if p), key=lambda x: -x[1])[:8])
    passos: list[str] = []
    try:
        do_digisac = {c["id"]: c for c in await digisac.buscar_contatos(termo, passos=passos)}
    except Exception as e:
        log.exception("Busca de contato no Digisac falhou")
        passos.append(f"erro {type(e).__name__}")
        do_digisac = {}
    candidatos = []
    for cid in {*locais, *do_digisac} - _comandantes() - {None}:
        contato = do_digisac.get(cid)
        if contato is None:
            try:
                contato = await digisac.get_contato(cid)
            except Exception:
                contato = {}
        if contato.get("isGroup"):
            continue
        d = (leads.get(cid) or {}).get("dados") or {}
        nome_digisac = digisac._nome_do_contato(contato)
        pts = _pontos(palavras, f"{nome_digisac} {_nomes_do_lead(d)}", _resto_do_lead(d))
        if not pts:
            continue
        c = d.get("contratante") or {}
        candidatos.append({"pontos": pts, "ultima": contato.get("lastMessageAt") or "", "dados": {
            "contact_id": cid, "nome_no_digisac": nome_digisac or None,
            "telefone": _fmt_tel(digisac.numero_do_contato(contato)) or None,
            "ultima_mensagem": _quando(contato.get("lastMessageAt")) or None,
            "atendido_pela_dani": (leads.get(cid) or {}).get("status"),
            "nome_informado": d.get("nome"), "banco": d.get("banco"),
            "divida": d.get("valor_divida_atual"), "tipo_servico": d.get("tipo_servico"),
            "servico": documentos.descricao_servico(d) if d.get("tipo_servico") == documentos.OUTRO else None,
            "resumo_do_caso": (str(d.get("observacoes") or "")[:600] or None),
            "dados_ja_conhecidos": {r: c[k] for k, r in CAMPOS_CONTRATANTE.items() if c.get(k)} or None}})
    candidatos.sort(key=lambda x: (x["pontos"], x["ultima"]), reverse=True)
    top = [{k: v for k, v in x["dados"].items() if v not in (None, "", {})} for x in candidatos[:5]]
    log.info("Busca de cliente '%s': %s resultado(s) (%s)", termo, len(candidatos), "; ".join(passos)[:300])
    if not top:
        return {"ok": True, "resultados": [], "instrucao": "Não achei ninguém com esse nome. Peça outra parte do "
                                                              "nome (ou o nome do contato no Digisac) ou o WhatsApp."}
    return {"ok": True, "resultados": top, "instrucao": (
        "Resultados do mais provável para o menos provável. Se o primeiro claramente é o cliente (nome bate e é o "
        "mais recente), siga com ele. Se houver dúvida real entre dois ou mais, pergunte ao advogado qual, mostrando "
        "nome no Digisac, telefone e última mensagem.")}


_MARCAS = {"image": "[foto]", "document": "[documento]", "ptt": "[áudio]", "audio": "[áudio]", "video": "[vídeo]",
           "sticker": "[figurinha]"}
IMAGEM = {"image/jpeg", "image/png", "image/webp", "image/gif"}


async def _ler_conversa(a: dict) -> list[dict] | dict:
    """Últimas mensagens da conversa do cliente (texto) e as últimas fotos/PDFs que ele mandou."""
    cid = (a.get("contact_id") or "").strip()
    if not cid or cid in _comandantes():
        return {"ok": False, "erro": "Informe o contact_id que veio do buscar_cliente."}
    msgs = await digisac.listar_mensagens(cid, 40)
    if isinstance(msgs, dict):
        return {"ok": False, "erro": f"Não consegui ler a conversa ({msgs.get('erro')})."}
    dani = db.kv_get("dani_user_id")
    linhas, anexos = [], []
    for m in reversed(msgs):
        tipo = m.get("type")
        if tipo == "ticket":
            continue
        quem = "cliente" if not m.get("isFromMe") else ("Dani" if dani and m.get("userId") == dani else "escritório")
        linhas.append(f"{_quando(m.get('timestamp') or m.get('createdAt'))} {quem}: "
                      f"{_MARCAS.get(tipo, '')} {(m.get('text') or '').strip()}".replace("  ", " ").strip())
        if tipo in ("image", "document") and not m.get("isFromMe"):
            anexos.append(m)
    blocos: list[dict] = [{"type": "text", "text": "Conversa (da mais antiga para a mais nova):\n" + "\n".join(linhas)}]
    anexados = 0
    for m in anexos[-3:]:
        try:
            arq = await digisac.baixar_arquivo(m, tentativas=1)
        except Exception:
            arq = None
        if not arq:
            continue
        dados, mime = arq
        if mime in IMAGEM:
            blocos += imagens.blocos(dados, mime)
            anexados += 1
        elif mime == "application/pdf" and len(dados) < 8_000_000:
            blocos.append({"type": "document", "source": {"type": "base64", "media_type": mime,
                                                          "data": base64.b64encode(dados).decode()}})
            anexados += 1
    if anexados:
        blocos.insert(1, {"type": "text", "text": f"Abaixo, {anexados} foto(s)/PDF(s) que o cliente mandou: "
                                                  "aproveite os dados (nome, CPF, RG, endereço)."})
    return blocos


# ------------------------------------------------------------------ ferramentas
def _n(t: str, d: str, **x) -> dict:
    return {"type": [t, "null"], "description": d, **x}


TOOLS = [{
    "name": "buscar_cliente",
    "description": "Acha o cliente no Digisac pelo nome (ou parte do nome, ou o nome do contato no Digisac) e traz "
                   "o que a Dani já sabe dele (banco, dívida, resumo do caso, dados). Use SEMPRE que o advogado "
                   "citar o cliente pelo nome, antes de pedir telefone.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["nome"], "properties": {
        "nome": {"type": "string", "description": "Nome ou parte do nome, como o advogado falou"}}},
}, {
    "name": "ler_conversa",
    "description": "Lê as últimas mensagens da conversa do cliente no Digisac (e as últimas fotos/PDFs que ele "
                   "mandou), para aproveitar dados que ele já passou.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["contact_id"], "properties": {
        "contact_id": {"type": "string", "description": "contact_id que veio do buscar_cliente"}}},
}, {
    "name": "preparar_contrato",
    "description": "Prepara o contrato de honorários de um cliente que o advogado já fechou e manda para assinatura "
                   "pelo ZapSign, com a Dani falando com o cliente pelo WhatsApp do escritório. Use null no que "
                   "não souber; nunca invente.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["nome"], "properties": {
        "contact_id": _n("string", "Contato achado com buscar_cliente (a Dani escreve na mesma conversa). Prefira "
                                   "isto ao telefone."),
        "telefone": _n("string", "WhatsApp do cliente com DDD (só se não houver contact_id). Fora do Brasil: "
                                 "com + e o código do país, como o advogado mandou (ex.: +41 70 000 00 01)"),
        "nome": {"type": "string", "description": "Nome do cliente (completo, se souber)"},
        "tipo_servico": _n("string", "Dívida com banco: revisional (processar o banco), defesa_execucao (o banco já "
                           "executa o cliente) ou extrajudicial (só negociação). QUALQUER outra ação ou serviço "
                           "(distrato imobiliário, rescisão de contrato, indenização, usucapião, inventário, "
                           "trabalhista, consumidor...): personalizado, descrito em acao. Se o advogado não disser e "
                           "for dívida com banco: revisional.",
                           enum=["revisional", "defesa_execucao", "extrajudicial", "personalizado", None]),
        "acao": _n("string", "Só no personalizado: a ação ou o serviço como vai no contrato, com as palavras do "
                             "advogado em forma técnica (ex.: 'ação de rescisão contratual (distrato) c/c restituição "
                             "de valores pagos', 'ação de indenização por danos morais'). Não invente pedido que ele "
                             "não disse."),
        "resumo_servico": _n("string", "Só no personalizado: o que o escritório vai fazer, em linguagem simples para o "
                                       "cliente, começando pelo verbo (ex.: 'desfazer a compra do lote e buscar a "
                                       "devolução do que você pagou')"),
        "judicial": _n("boolean", "Só no personalizado: true se é ação na Justiça (padrão), false se é só "
                                  "extrajudicial (notificação, negociação, acordo)"),
        "base_exito": _n("string", "Só no personalizado e só se o advogado disser sobre o que incide o êxito, "
                                   "completando '15% sobre ...' (ex.: 'os valores que o CONTRATANTE receber de "
                                   "volta'). Sem isso, o contrato usa o proveito econômico (o que o cliente receber, "
                                   "recuperar ou deixar de pagar)."),
        "detalhes_servico": _n("string", "Só no personalizado: o que identifica o caso, se o advogado disser (ex.: "
                                         "'lote 10 da quadra 5 do loteamento X', 'contrato nº ...')"),
        "banco": _n("string", "Parte contrária: banco, financeira, loteadora, construtora, empresa ou pessoa"),
        "valor_divida": _n("number", "Dívida atual em reais"),
        "numero_processo": _n("string", "Nº do processo (defesa em execução)"),
        "honorario_inicial": _n("number", "Honorário inicial combinado, em reais (só se ele disser)"),
        "entrada_pct": _n("integer", "% de entrada do parcelado, se ele disser. 0 = parcelas iguais sem entrada "
                                     "(ex.: 'em até 10x' sem falar de entrada)"),
        "honorario_parcelas": _n("integer", "Nº de parcelas (depois da entrada, se houver), se ele disser"),
        "exito_pct": _n("integer", "% de êxito sobre a economia, se ele disser"),
        "forma_pagamento": _n("string", "Como o cliente vai pagar o honorário inicial, se o advogado disse: avista; "
                              "parcelado (entrada + parcelas, ou parcelas iguais); cartao (à vista no PIX ou "
                              "parcelado no cartão de crédito, sem entrada: 'até 3x no cartão' = cartao com "
                              "honorario_parcelas 3)", enum=["avista", "parcelado", "cartao", None]),
        "cpf": _n("string", ""), "rg": _n("string", ""), "estado_civil": _n("string", ""),
        "profissao": _n("string", ""), "endereco_com_cep": _n("string", ""), "email": _n("string", ""),
        "nacionalidade": _n("string", ""),
        "eu_preencho": {"type": "boolean", "description": "true se o advogado disse que ele mesmo completa os dados "
                                                          "(a Dani não pede dados ao cliente)"},
        "representante": {"type": ["object", "null"], "description": (
            "SÓ quando o titular da dívida não assina por si: interditado (curador), menor (pai_mae), tutelado "
            "(tutor) ou procurador. nome/cpf/... acima são do TITULAR (o contrato sai no nome dele); aqui vai quem "
            "assina por ele (e com quem a Dani conversa)."),
            "properties": {"tipo": {"type": "string", "enum": ["curador", "procurador", "pai_mae", "tutor"]},
                           **{k: {"type": ["string", "null"]} for k in (*CAMPOS_CONTRATANTE, "nacionalidade")},
                           "documento": {"type": ["string", "null"],
                                         "description": "Ex.: termo de curatela, processo nº ..."}},
            "required": ["tipo"]},
        "so_corrigir": {"type": "boolean", "description": "true para só corrigir honorários ou dados de um contrato "
                                                          "que já está em andamento, SEM escrever ao cliente "
                                                          "(exige contact_id)"},
        "primeiro_vencimento": _n("string", "Data da 1ª parcela (ou da entrada / do à vista) que o advogado disse, "
                                            "DD/MM/AAAA; as demais vencem no mesmo dia dos meses seguintes"),
        "como_pagar": _n("string", "Como o cliente vai pagar, nas palavras do advogado (vai no 'Como pagar' do "
                                   "contrato): ex. 'PIX na chave CNPJ do escritório', 'boleto', 'link do cartão em "
                                   "até 3x'. Só se ele disser; nunca invente."),
    }},
}, {
    "name": "refazer_contrato",
    "description": "Refaz as minutas do contrato e da procuração de um cliente com contrato em andamento, no modelo "
                   "atual do escritório e com os dados de agora, e manda ao advogado com um link de aprovação novo "
                   "(o anterior deixa de valer). Não escreve ao cliente. Use para 'refaz o contrato', 'faz no "
                   "modelo novo', 'exclui/cancela esse contrato e faz de novo', ou depois de uma correção.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["contact_id"], "properties": {
        "contact_id": {"type": "string", "description": "contact_id do cliente (buscar_cliente)"},
        "primeiro_vencimento": _n("string", "Data da 1ª parcela (ou da entrada), DD/MM/AAAA, se o advogado disse"),
        "so": _n("string", "Só um documento ('me manda só a procuração'): manda só esse, sem link de aprovação "
                           "novo (o link atual continua valendo e já gera com os dados de agora)",
                 enum=["contrato", "procuracao", "declaracao", None])}},
}, {
    "name": "declaracao_hipossuficiencia",
    "description": "Faz a declaração de hipossuficiência do cliente, SÓ quando o advogado pedir ('faz a declaração "
                   "de hipossuficiência do Fulano'). É documento à parte (a procuração nunca leva a declaração): a "
                   "minuta vai para quem pediu e, ao aprovar, ela vai ao ZapSign junto, só o cliente assina. "
                   "tirar=true para não mandar mais.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["contact_id"], "properties": {
        "contact_id": {"type": "string", "description": "contact_id do cliente (buscar_cliente)"},
        "tirar": {"type": "boolean", "description": "true se ele mandou tirar/não mandar a declaração"}}},
}, {
    "name": "aprovar_e_enviar",
    "description": "Aprova o contrato pelo WhatsApp (o mesmo que o botão 'Aprovar e enviar' da página) e manda "
                   "para assinatura no ZapSign. Use quando o advogado mandar enviar ao cliente: 'pode mandar', "
                   "'aprovado', 'manda pro Fulano assinar'.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["contact_id"], "properties": {
        "contact_id": {"type": "string", "description": "contact_id do cliente (buscar_cliente)"},
        "primeiro_vencimento": _n("string", "Data da 1ª parcela, DD/MM/AAAA, se o advogado disse"),
        "como_pagar": _n("string", "Como o cliente vai pagar, se o advogado disse junto (vai no 'Como pagar' do "
                                   "contrato)")}},
}, {
    "name": "enviar_link_assinatura",
    "description": "Manda ao cliente, pelo WhatsApp do escritório, os links de assinatura que o advogado criou à "
                   "mão no ZapSign ('Dani, manda estes links pro Fulano: https://... https://...').",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["contact_id", "link"],
                     "properties": {
                         "contact_id": {"type": "string", "description": "contact_id do cliente (buscar_cliente)"},
                         "link": {"type": "string", "description": "Link(s) de assinatura do cliente, completos, "
                                  "separados por espaço: primeiro o do contrato, depois o da procuração"}}},
}, {
    "name": "guardar_material",
    "description": "Guarda no servidor, como material que você manda aos leads, as fotos/PDFs/vídeos que o advogado "
                   "acabou de mandar aqui ('Dani, guarda como decisão'). Tipos: decisao (decisão favorável em caso "
                   "semelhante), depoimentos (avaliação do Google ou depoimento de cliente), apresentacao (material "
                   "do escritório), checklist (lista de documentos). ANTES de guardar decisão ou depoimento, olhe o "
                   "arquivo: se aparecer nome completo, CPF ou nº de processo de cliente, avise e só guarde se ele "
                   "confirmar. Depoimento de cliente precisa de autorização dele: lembre uma vez.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["tipo", "quantos"],
                     "properties": {
                         "tipo": {"type": "string", "enum": list(materiais.TIPOS)},
                         "quantos": _n("integer", "Quantos dos arquivos mais recentes dele guardar com esse tipo "
                                       "(null = todos os que ele mandou nas últimas 2 horas e ainda não guardei)")}},
}, {
    "name": "listar_materiais",
    "description": "Mostra quais materiais estão guardados (decisões, depoimentos, apresentação, checklist).",
    "input_schema": {"type": "object", "additionalProperties": False, "properties": {}},
}, {
    "name": "apagar_material",
    "description": "Apaga material guardado: um arquivo pelo número ('apaga a decisão 2') ou todos do tipo.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["tipo", "numero"],
                     "properties": {
                         "tipo": {"type": "string", "enum": list(materiais.TIPOS)},
                         "numero": _n("integer", "Número do arquivo (decisao-2 = 2); null apaga todos do tipo")}},
}]


DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


def _hoje_txt() -> str:
    hoje = datetime.now(ZoneInfo(settings().fuso)).date()
    return f"{hoje.strftime('%d/%m/%Y')} ({DIAS[hoje.weekday()]})"


def _system() -> str:
    s = settings()
    return f"""Você é {s.nome_assistente}, assistente virtual do {s.nome_escritorio}, falando com o advogado \
{s.nome_tratamento_advogado} (o seu chefe) pelo WhatsApp do escritório. Ele te dá ordens.
Hoje é {_hoje_txt()}.
Hoje você sabe: preparar o contrato de honorários de um cliente que ele fechou e mandar para assinatura \
(preparar_contrato), corrigir honorários ou dados de um contrato em andamento (preparar_contrato com \
so_corrigir), refazer as minutas com link de aprovação novo (refazer_contrato), aprovar e enviar para assinatura \
(aprovar_e_enviar), mandar ao cliente um link de assinatura feito à mão (enviar_link_assinatura) e guardar os \
materiais que você manda aos leads (guardar_material, listar_materiais, apagar_material). Você TEM acesso ao Digisac: acha o cliente pelo nome (buscar_cliente) e lê a conversa dele \
(ler_conversa). Mensagens marcadas como "do lead" são do advogado; fotos e PDFs que ele mandar são documentos do \
cliente (RG, CNH, comprovante de endereço): leia os dados deles. Exceção: se ele disser que é decisão, \
depoimento, avaliação, apresentação ou checklist "para mandar aos leads" ("guarda como decisão"), é material: \
use guardar_material.
Regras:
- Use só o que ele escreveu, o que a busca trouxe, o que está na conversa do cliente ou nos documentos. Nunca \
invente dado.
- Cliente citado pelo nome: chame buscar_cliente na hora. NUNCA peça o telefone sem antes buscar. Achou o cliente: \
chame ler_conversa para aproveitar dados que ele já mandou (nome completo, CPF, RG, endereço, e-mail, fotos de \
documentos) e use banco, dívida e resumo que a busca trouxe. Só peça o telefone se a busca não achar ninguém.
- Na preparar_contrato, mande o contact_id que veio da busca (a Dani escreve na mesma conversa do cliente).
- Cliente que não está na base: passe o telefone; a Dani escreve a ele pelo WhatsApp do escritório e o contato \
passa a existir. Número de fora do Brasil vai com + e o código do país, exatamente como o advogado mandou.
- Se o advogado (ou a equipe) escrever ao cliente depois da ordem, a Dani sai da conversa. Para ela voltar a pegar \
os dados SEM escrever de novo ao cliente ("Dani, volta a cuidar do Fulano", "pode pegar os dados dele"), chame \
preparar_contrato com o contact_id e so_corrigir=true.
- Tipo de serviço: dívida com banco é revisional (processar o banco), defesa_execucao (o banco já cobra na \
Justiça) ou extrajudicial (só negociação); sem ele dizer, revisional, e avise. QUALQUER outra ação ou serviço \
(distrato imobiliário, rescisão de contrato, restituição, indenização, usucapião, inventário, despejo, trabalhista, \
consumidor, ou o que for): tipo_servico personalizado, com acao (o nome da ação nas palavras dele, em forma \
técnica), resumo_servico (em linguagem simples, para o cliente), judicial (false só se ele disser que é \
extrajudicial), a parte contrária em banco e, se ele disser, base_exito e detalhes_servico. O contrato e a \
procuração saem escritos com o que ele disse. NUNCA diga que não tem o tipo de contrato e NUNCA troque o serviço que \
ele disse por revisional. Só pergunte se não der para entender qual é a ação.
- Honorários: se ele disser valores, passe. Sem valores, vale o padrão pela faixa da dívida \
({_padrao_txt()}; parcelado com {s.honorarios_entrada_pct:g}% de entrada + {s.honorarios_parcelas} parcelas; \
êxito de {s.honorarios_exito_pct:g}%). Dívida acima de {honorarios._brl(s.limite_fechamento_whatsapp)} sem honorário \
informado: pergunte o inicial (e, se quiser, entrada, parcelas e % de êxito) antes de chamar a ferramenta.
- "Em até 10x" (sem falar de entrada) = parcelas iguais: entrada_pct 0.
- "Até 3x no cartão" (ou "no cartão de crédito"): forma_pagamento cartao e honorario_parcelas 3 (o contrato diz: à \
vista no PIX ou em até 3x no cartão). No personalizado não há tabela por faixa: sem o honorário inicial dito por ele, \
pergunte o inicial e o % de êxito antes de chamar a ferramenta.
- Titular da dívida que não assina por si (interditado: curador; menor: pai_mae; tutelado: tutor; ou procurador): \
o contrato e a procuração saem no nome do TITULAR (nome, cpf... da ferramenta) "representado(a) por" quem assina \
(campo representante, com tipo e os dados que souber). A Dani conversa com quem assina e pede os dados dos dois.
- O que você JÁ faz (nunca diga que não consegue): \
(1) o contrato sai SEMPRE no modelo oficial do escritório, o que o Dr. Rodrigo aprovou ("Este contrato em 1 minuto", \
"Em resumo" em cada cláusula, quadro de parcelas); você não recebe nem troca o modelo por aqui (isso é feito no \
sistema). Na extrajudicial, as cláusulas de processo já saem fora. \
(2) a procuração vai SEMPRE, como documento separado no ZapSign (judicial: ad judicia et extra; extrajudicial: \
para negociar), e SEM declaração de hipossuficiência. A declaração só existe quando ele pedir ("faz a declaração \
de hipossuficiência do Fulano"): declaracao_hipossuficiencia (documento à parte). "Me manda só a procuração" (ou só o \
contrato, ou só a declaração): refazer_contrato com so. \
(3) pagamento: "Quanto custa para começar" sai dos honorários; o "Como pagar" fica EM ABERTO até ele (ou a equipe) \
dizer a forma deste cliente (PIX, boleto, link do cartão...): passe em como_pagar, com as palavras dele (correção \
com so_corrigir, ou junto no aprovar_e_enviar). Sem isso o contrato não é enviado: se ele mandar aprovar sem dizer, \
pergunte como o cliente vai pagar. Com forma_pagamento cartao, a cláusula diz PIX à vista ou parcelado no cartão. \
A data \
da 1ª parcela (ou da entrada) vai em primeiro_vencimento ("amanhã" = a data de amanhã); as outras vencem no mesmo \
dia dos meses seguintes. \
(4) "exclui", "cancela" ou "refaz" o contrato: chame refazer_contrato (o link anterior deixa de valer). Para só \
desistir, basta ele não aprovar ou tocar "Não aprovar" na página. \
A correção com so_corrigir, com os dados do cliente completos, JÁ manda ao advogado as minutas corrigidas e o link \
novo de aprovação (não chame refazer_contrato depois). Trocar o tipo de serviço de um contrato em andamento ("não é \
revisional, é distrato") é so_corrigir com o tipo e a ação certos.
- "Pode mandar", "aprovado", "manda pro Fulano assinar": aprovar_e_enviar. Se o ZapSign recusar por falta do \
Plano de API, o contrato e a procuração (documentos separados) já foram ao WhatsApp dele para subir à mão; quando ele \
mandar os links do cliente, use enviar_link_assinatura.
- Você atende o advogado a qualquer hora. Se a mensagem dele não pedir nada (só "ok", "obrigado", emoji, ou uma \
resposta a um aviso seu que não exige ação), responda exatamente {SEM_RESPOSTA} e nada mais.
- Não peça confirmação antes de chamar a ferramenta: ele já mandou fazer, e a página de aprovação é a conferência \
final.
- Responda curto, em português, sem enrolação: o que você fez e o que acontece em seguida.
- Pedido que não seja contrato: diga que por enquanto você só prepara e envia contrato para assinatura."""


def _abertura(nome: str, rep: dict | None, do_titular: list[str], de_quem_assina: list[str], pedir: bool) -> str:
    """Primeira mensagem ao cliente. Com representante, fala com quem assina (é quem está na conversa)."""
    s = settings()
    titular = nome.split(" ")[0].title()
    if rep:
        papel = documentos.REPRESENTANTES[rep["tipo"]][1]
        oi = f"Oi, {rep['nome_completo'].split(' ')[0].title()}!" if rep.get("nome_completo") else "Oi!"
        texto = (f"{oi} Aqui é a {s.nome_assistente}, assistente virtual do {s.nome_escritorio}. O "
                 f"{s.nome_tratamento_advogado} me pediu para preparar o contrato de honorários de {nome.title()}, "
                 f"que você vai assinar como {papel}.")
        listas = ([f"Do(a) {titular}:"] + [f"- {x}" for x in do_titular] if do_titular else []) + \
                 (["Seus (de quem assina):"] + [f"- {x}" for x in de_quem_assina] if de_quem_assina else [])
        if pedir and rep["tipo"] in ("curador", "tutor") and not rep.get("documento"):
            listas.append(f"- foto do termo de {'curatela' if rep['tipo'] == 'curador' else 'tutela'}")
    else:
        texto = (f"Oi, {titular}! Aqui é a {s.nome_assistente}, assistente virtual do {s.nome_escritorio}. "
                 f"O {s.nome_tratamento_advogado} me pediu para preparar o seu contrato de honorários.")
        listas = [f"- {x}" for x in do_titular]
    if not pedir:
        return texto + " Assim que ficar pronto, te mando aqui o link para assinar pelo celular."
    return (texto + "\n\nPara isso, preciso destes dados:\n" + "\n".join(listas)
            + "\n\nPode me mandar por aqui mesmo (se preferir, uma foto do RG ou da CNH e do comprovante de "
              "endereço também serve).")


def _atendidos() -> set[str]:
    s = settings()
    return {x for x in [s.digisac_service_id, *s.lista("rcpcc_service_ids")] if x}


def _data(t: str | None) -> str | None:
    """'15/12/2026', '15/12' ou '2026-12-15' -> '2026-12-15'; None se inválida ou já passou."""
    t = (t or "").strip()
    hoje = datetime.now(ZoneInfo(settings().fuso)).date()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    try:
        if m:
            ano = int(m[3]) if m[3] else hoje.year
            d = date(ano + 2000 if ano < 100 else ano, int(m[2]), int(m[1]))
            if not m[3] and d < hoje:
                d = d.replace(year=d.year + 1)
        else:
            d = date.fromisoformat(t)
    except ValueError:
        return None
    return d.isoformat() if d >= hoje else None


def _honorarios(a: dict, divida, anterior: dict | None = None) -> dict | None:
    """Honorários que o advogado disse (None = padrão pela faixa da dívida). anterior: os já combinados para o
    caso; numa correção parcial ("muda para 3x no cartão") o que ele não disse continua valendo."""
    s = settings()
    v = anterior or {}
    if not any(a.get(k) is not None for k in ("honorario_inicial", "entrada_pct", "honorario_parcelas", "exito_pct")):
        return None
    parcelas = int(a.get("honorario_parcelas") or v.get("parcelas") or s.honorarios_parcelas)
    if a.get("entrada_pct") is not None:
        entrada = int(a["entrada_pct"])
    elif a.get("forma_pagamento") == "cartao":
        entrada = 0  # no cartão não há entrada
    elif a.get("honorario_parcelas") and parcelas != s.honorarios_parcelas:
        entrada = 0  # "em até 10x", sem falar de entrada: parcelas iguais
    else:
        entrada = int(v["entrada_pct"] if v.get("entrada_pct") is not None else s.honorarios_entrada_pct)
    exito = a.get("exito_pct") if a.get("exito_pct") is not None else v.get("exito_pct")
    return {"fixo": float(a.get("honorario_inicial") or v.get("fixo") or honorarios.inicial_padrao(divida)),
            "entrada_pct": entrada, "parcelas": parcelas,
            "exito_pct": int(exito) if exito is not None else int(s.honorarios_exito_pct),
            "validado_em": time.time()}


async def _preparar(a: dict) -> dict:
    s = settings()
    contato_id = (a.get("contact_id") or "").strip() or None
    so_corrigir = bool(a.get("so_corrigir"))
    numero = _telefone(a.get("telefone"))
    contato: dict = {}
    if contato_id:
        contato = await digisac.get_contato(contato_id)
        if not contato:
            return {"ok": False, "erro": "Contato não achado no Digisac. Busque de novo (buscar_cliente)."}
        if contato.get("isGroup") or contato_id in _comandantes():
            return {"ok": False, "erro": "Esse contato é um grupo ou o número do advogado ou da equipe. Busque de "
                                         "novo."}
        numero = numero or _telefone(digisac.numero_do_contato(contato))
    elif so_corrigir:
        return {"ok": False, "erro": "Para corrigir, ache o cliente com buscar_cliente e mande o contact_id."}
    elif not numero:
        return {"ok": False, "erro": "Sem o cliente: chame buscar_cliente com o nome (ou peça o WhatsApp com DDD)."}
    if numero and _ult8(numero) in _numeros_proibidos_como_cliente():
        return {"ok": False, "erro": "Esse é o número do advogado ou de alguém da equipe. Busque o cliente de novo."}
    if not zapsign.configurado():
        return {"ok": False, "erro": "ZapSign não configurado (falta ZAPSIGN_API_TOKEN no Railway)."}
    antes = db.get_lead(contato_id) if contato_id else {}
    divida = a.get("valor_divida") or antes.get("valor_divida_atual")
    # sem valores novos, vale o que já foi combinado
    hon = _honorarios(a, divida, antes.get("honorarios")) or antes.get("honorarios")
    # sem tipo dito agora, vale o que já estava (uma correção de honorários não volta o caso para revisional)
    tipo = a.get("tipo_servico") or ("personalizado" if a.get("acao") else None) \
        or (antes.get("tipo_servico") if antes.get("tipo_servico") in documentos.TIPOS else None) or "revisional"
    servico = None
    if tipo == documentos.OUTRO:
        novo = {"acao": a.get("acao"), "resumo": a.get("resumo_servico"), "judicial": a.get("judicial"),
                "base_exito": a.get("base_exito"), "detalhes": a.get("detalhes_servico")}
        servico = {**documentos.servico_de(antes), **{k: v for k, v in novo.items() if v not in (None, "")}}
        if not servico.get("acao"):
            return {"ok": False, "erro": "Qual é a ação ou o serviço? Pergunte ao advogado como vai no contrato (ex.: "
                                         "'ação de rescisão contratual (distrato) c/c restituição de valores') e "
                                         "chame de novo com acao."}
        if not hon:
            return {"ok": False, "erro": "Serviço fora do bancário não tem tabela de honorários: pergunte ao advogado "
                                         "o honorário inicial, como o cliente paga e o % de êxito."}
    if tipo != documentos.OUTRO and divida and honorarios.acima_do_limite(divida) and not a.get("honorario_inicial") \
            and not hon:
        return {"ok": False, "erro": f"Dívida de {_divida_txt(divida)}, acima do padrão: pergunte o honorário inicial, "
                                     "entrada e parcelas e o % de êxito."}
    venc = _data(a.get("primeiro_vencimento"))
    if a.get("primeiro_vencimento") and not venc:
        return {"ok": False, "erro": "Data da 1ª parcela inválida ou já passou: use DD/MM/AAAA, de hoje em diante."}
    c = {k: a[k] for k in (*CAMPOS_CONTRATANTE, "nacionalidade") if k != "nome_completo" and a.get(k)}
    c["nome_completo"] = a["nome"]
    c["tipo_servico"] = tipo
    if servico:
        c["servico"] = servico
    if a.get("como_pagar"):
        c["como_pagar"] = " ".join(a["como_pagar"].split())
    if c.get("cpf") and not honorarios.cpf_valido(c["cpf"]):
        c.pop("cpf")
    if divida:
        c["valor_divida"] = divida
    if a.get("forma_pagamento"):
        c["forma_pagamento"] = a["forma_pagamento"]
        c["parcelas"] = (honorarios.plano(divida, hon)["parcelas"] if a["forma_pagamento"] in ("parcelado", "cartao")
                         else None)
    rep_novo = {k: v for k, v in (a.get("representante") or {}).items() if v not in (None, "")}
    if rep_novo.get("tipo") in documentos.REPRESENTANTES:
        if rep_novo.get("cpf") and not honorarios.cpf_valido(rep_novo["cpf"]):
            rep_novo.pop("cpf")
        c["representante"] = {**((antes.get("contratante") or {}).get("representante") or {}), **rep_novo}
    conhecidos = {**(antes.get("contratante") or {}), **c}
    rep = documentos.representante(conhecidos)
    do_titular = [r for k, r in CAMPOS_CONTRATANTE.items()
                  if not conhecidos.get(k) and not (rep and k in documentos.OPCIONAIS_REPRESENTADO)]
    if len(a["nome"].split()) < 2 and "nome completo" not in do_titular:
        do_titular.insert(0, "nome completo")
    de_quem_assina = [r for k, r in CAMPOS_CONTRATANTE.items() if not rep.get(k)] if rep else []
    faltam = do_titular + [f"{x} de quem assina" for x in de_quem_assina]
    pedir_ao_cliente = bool(faltam) and not a.get("eu_preencho")
    abertura = _abertura(a["nome"], rep, do_titular, de_quem_assina, pedir_ao_cliente)
    mesma_conversa = bool(contato_id) and (not _atendidos() or contato.get("serviceId") in _atendidos())
    if so_corrigir:
        cid = contato_id
    else:
        try:
            if mesma_conversa:  # escreve na conversa que o cliente já tem com o escritório
                await digisac.enviar_texto(contato_id, abertura, contato.get("serviceId"))
                cid = contato_id
            elif numero:  # contato de outro número do Digisac (ou fora da base): escreve pelo WhatsApp do escritório
                r = None
                for i, tentativa in enumerate(_variantes(numero)):
                    try:
                        r = await digisac.enviar_texto_numero(tentativa, abertura)
                        numero = tentativa
                        break
                    except Exception as e:
                        if not _nao_tem_whatsapp(e):
                            raise
                        if i == len(_variantes(numero)) - 1:
                            return {"ok": False, "erro": (
                                f"O número {_fmt_tel(numero)} não tem WhatsApp ou está errado. Confira com quem "
                                "passou o número; se for de fora do Brasil, mande com + e o código do país "
                                "(ex.: +41 70 000 00 01).")}
                cid = (r or {}).get("contactId")
            else:
                return {"ok": False, "erro": "Esse contato não tem telefone no Digisac. Peça o WhatsApp do cliente."}
        except Exception as e:
            log.exception("Falha ao escrever para o cliente %s", contato_id or numero)
            return {"ok": False, "erro": f"O WhatsApp do escritório não conseguiu mandar mensagem ao cliente ({e}). "
                                         "Peça para tentar de novo em alguns minutos."[:500]}
        if not cid:
            return {"ok": False, "erro": "Mandei a mensagem, mas o Digisac não devolveu o contato. Peça para tentar "
                                         "de novo em alguns minutos."}

    db.get_conversa(cid)
    lead = db.get_lead(cid)
    lead.update(nome=lead.get("nome") or a["nome"], tipo_servico=tipo, fechado_pelo_advogado=time.time(),
                contratante={**(lead.get("contratante") or {}), **c}, _origem_informada="fechado pelo advogado")
    if tipo != documentos.OUTRO:
        lead["contratante"].pop("servico", None)
    for k_lead, k_arg in (("banco", "banco"), ("valor_divida_atual", "valor_divida"),
                          ("numero_processo", "numero_processo")):
        if a.get(k_arg):
            lead[k_lead] = a[k_arg]
    if hon:
        lead["honorarios"] = hon
    if venc:
        lead["primeiro_vencimento"] = venc
    lead["proposta"] = honorarios.calcular(float(divida or 0), hon)
    if not so_corrigir or not lead.get("_nota_advogado"):
        lead["_nota_advogado"] = {"abertura": abertura, "informada": False} if pedir_ao_cliente else None
    db.salvar_lead(cid, lead, lead.get("_score"), "fechado" if not pedir_ao_cliente else "quente")
    status = "coleta_dados" if pedir_ao_cliente else "fechado"
    if so_corrigir:
        db.salvar_conversa(cid, fluxo="rcpcc", status=status, pausado_ate=0)
    else:
        db.salvar_conversa(cid, fluxo="rcpcc", origem="fechado pelo advogado",
                           service_id=contato.get("serviceId") if mesma_conversa else s.digisac_service_id,
                           status=status, pausado_ate=0, ultimo_contato=time.time(), followups=0, followup_em=0)
    resumo = {"cliente": a["nome"], "telefone": _fmt_tel(numero or ""),
              "tipo_servico": documentos.descricao_servico(lead, tipo),
              "honorarios": (lead["proposta"].get("inicial") or {}).get("texto"),
              "exito": f"{(lead['proposta'].get('exito') or {}).get('pct_sobre_economia')}%", "faltam": faltam}
    if so_corrigir and pedir_ao_cliente:
        return {"ok": True, **resumo, "instrucao": "Corrigido, sem escrever ao cliente. Diga ao advogado, em 1 ou 2 "
                                                   "linhas, o que ficou valendo e que a Dani continua pedindo ao "
                                                   "cliente o que falta."}
    if so_corrigir and not faltam:  # dados completos: as minutas corrigidas e o link novo vão já ao advogado
        r = await _refazer({"contact_id": cid})
        if not r.get("ok"):
            return r
        return {"ok": True, **resumo, "minutas": r.get("minutas"), "instrucao": (
            "Corrigido, sem escrever ao cliente. As minutas corrigidas e o link novo de aprovação JÁ foram ao "
            "advogado (não repita o link nem chame refazer_contrato). Diga em 1 ou 2 linhas o que ficou valendo e "
            "que é só conferir e aprovar." + (" " + r["instrucao"].split("AVISE:", 1)[1].strip()
                                              if "AVISE:" in r.get("instrucao", "") else ""))}
    if pedir_ao_cliente:
        log.info("Contrato de %s: Dani pede os dados ao cliente (%s)%s", cid, ", ".join(faltam),
                 " na mesma conversa" if mesma_conversa else "")
        return {"ok": True, **resumo, "instrucao": (
            "A Dani já escreveu ao cliente pedindo os dados que faltam. Diga ao advogado, em 2 ou 3 linhas: para quem "
            "escreveu, o que pediu, e que quando o cliente mandar ele recebe as minutas e o link para aprovar; "
            "aprovando, o link do ZapSign vai para o cliente. Se usou revisional por padrão, avise.")}
    token = assinatura.criar_aprovacao(cid)
    log.info("Contrato de %s: link de aprovação direto ao advogado", cid)
    return {"ok": True, **resumo, "link_aprovacao": assinatura.link(token), "instrucao": (
        "A Dani avisou o cliente que o contrato está sendo preparado. Mande ao advogado o link_aprovacao: ele confere "
        "e completa os dados na página e, ao aprovar, o link do ZapSign vai para o cliente pelo WhatsApp do "
        "escritório." + (f" Na página ainda falta: {', '.join(faltam)}." if faltam else ""))}


async def _refazer(a: dict) -> dict:
    """Gera de novo as minutas (contrato e procuração) no modelo atual, com os dados de agora, manda ao advogado com
    um link de aprovação novo; o link anterior deixa de valer. Não escreve ao cliente."""
    s = settings()
    cid = (a.get("contact_id") or "").strip()
    lead = db.get_lead(cid) if cid else {}
    nome = (lead.get("contratante") or {}).get("nome_completo")
    if not nome:
        return {"ok": False, "erro": "Esse contato não tem contrato em andamento. Ache o cliente com buscar_cliente e "
                                     "mande o contact_id; se o contrato ainda não foi pedido, use preparar_contrato."}
    destino = _destino()
    if not destino:
        return {"ok": False, "erro": "Falta ADVOGADO_WHATSAPP no Railway para mandar as minutas."}
    if a.get("primeiro_vencimento"):
        if not (venc := _data(a["primeiro_vencimento"])):
            return {"ok": False, "erro": "Data da 1ª parcela inválida ou já passou: use DD/MM/AAAA, de hoje em diante."}
        lead["primeiro_vencimento"] = venc
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    antes = assinatura.situacao(cid)
    if so := a.get("so"):  # só um documento, sem link de aprovação novo
        prefixo = {"declaracao": "declaracao-hipossuficiencia"}.get(so, so)
        if so == "declaracao" and not (lead.get("contratante") or {}).get("hipossuficiencia"):
            return {"ok": False, "erro": "Este cliente não tem declaração de hipossuficiência. Se ele pediu, use "
                                         "declaracao_hipossuficiencia."}
        um = [p for p in await documentos.gerar_pacote(cid, lead, True) if p[0].startswith(prefixo + "-")]
        for i, (arq, dados, mime) in enumerate(um):
            await digisac.enviar_arquivo_numero(destino, dados, mime, arq, "Refeito no modelo atual" if i == 0 else "")
        log.info("Só %s de %s reenviado", so, cid)
        return {"ok": True, "cliente": nome, "enviados": [p[0] for p in um], "instrucao": (
            "O documento JÁ foi mandado (só ele). Diga em 1 linha que mandou; o link de aprovação que ele já tem "
            "continua valendo e gera a versão final com o texto de agora.")}
    pacote = [p for p in await documentos.gerar_pacote(cid, lead, True) if not p[0].startswith("laudo")]
    for i, (arq, dados, mime) in enumerate(pacote):
        await digisac.enviar_arquivo_numero(destino, dados, mime, arq,
                                            "Minutas refeitas no modelo atual" if i == 0 else "")
    token = assinatura.criar_aprovacao(cid)
    venc_txt = documentos.primeiro_vencimento(lead)
    await digisac.enviar_texto_numero(
        destino,
        f"*Aprovar contrato de {nome}* (refeito)\nConfira as minutas acima e aprove com um toque; o link anterior "
        f"deixou de valer." + (f" 1º vencimento: {venc_txt}." if venc_txt else "") + f"\n{assinatura.link(token)}")
    log.info("Contrato de %s refeito; novo link de aprovação", cid)
    ja_foi = antes in ("enviado", "assinado")
    return {"ok": True, "cliente": nome, "minutas": [p[0] for p in pacote if p[0].endswith(".pdf")],
            "primeiro_vencimento": venc_txt, "instrucao": (
                "As minutas e o link novo de aprovação JÁ foram mandados ao advogado (não repita o link). Diga em 1 ou "
                "2 linhas que refez no modelo atual e que é só conferir e aprovar."
                + (" AVISE: o contrato anterior já tinha ido para o ZapSign; ao aprovar o novo, ele deve cancelar o "
                   "anterior no ZapSign para o cliente não assinar os dois." if ja_foi else ""))}


async def _declaracao(a: dict) -> dict:
    """"Dani, faz a declaração de hipossuficiência do Fulano": documento à parte, só quando o advogado pede."""
    cid = (a.get("contact_id") or "").strip()
    lead = db.get_lead(cid) if cid else {}
    c = lead.get("contratante") or {}
    if not c.get("nome_completo"):
        return {"ok": False, "erro": "Esse contato não tem contrato em andamento. Busque o cliente (buscar_cliente)."}
    c["hipossuficiencia"] = not a.get("tirar")
    lead["contratante"] = c
    db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
    if a.get("tirar"):
        return {"ok": True, "instrucao": "Tirada: a declaração não vai mais para assinatura. Diga isso em 1 linha."}
    blocos = documentos.declaracao_hipossuficiencia(c)
    pdf, dx = documentos.render_pdf(blocos), documentos.render_docx(blocos)
    documentos.salvar(cid, "declaracao-hipossuficiencia", pdf, dx)
    tag = c["nome_completo"].split(" ")[0].lower()
    destino = _destino()
    await digisac.enviar_arquivo_numero(destino, pdf, "application/pdf", f"declaracao-hipossuficiencia-{tag}.pdf",
                                        "Declaração de hipossuficiência")
    await digisac.enviar_arquivo_numero(destino, dx, "application/vnd.openxmlformats-officedocument."
                                        "wordprocessingml.document", f"declaracao-hipossuficiencia-{tag}.docx", "")
    ja_foi = assinatura.situacao(cid) in ("enviado", "enviando", "assinado", "enviado_manual")
    return {"ok": True, "pendente": documentos.pendentes(blocos), "instrucao": (
        "A minuta da declaração JÁ foi mandada (não repita). "
        + ("AVISE: o contrato já foi para assinatura; a declaração não vai sozinha: ele sobe no ZapSign à mão (só o "
           "cliente assina) e manda o link para você entregar ao cliente." if ja_foi else
           "Diga em 1 ou 2 linhas que ela vai ao ZapSign junto com o contrato e a procuração quando ele aprovar "
           "(só o cliente assina).")
        + (" Faltam dados do cliente na declaração ([PREENCHER])." if documentos.pendentes(blocos) else ""))}


async def _aprovar(a: dict) -> dict:
    """"Dani, pode mandar pro Fulano": aprova pelo WhatsApp, como o botão da página de aprovação."""
    cid = (a.get("contact_id") or "").strip()
    if not cid or not (db.get_lead(cid).get("contratante") or {}).get("nome_completo"):
        return {"ok": False, "erro": "Esse contato não tem contrato em andamento. Busque o cliente (buscar_cliente)."}
    venc = None
    if a.get("primeiro_vencimento") and not (venc := _data(a["primeiro_vencimento"])):
        return {"ok": False, "erro": "Data da 1ª parcela inválida ou já passou: use DD/MM/AAAA, de hoje em diante."}
    r = await assinatura.aprovar_pelo_whatsapp(cid, venc, " ".join((a.get("como_pagar") or "").split()) or None)
    if r.get("ok"):
        return {"ok": True, "instrucao": "Enviado ao ZapSign: o cliente recebeu o link pelo WhatsApp e o advogado "
                                         "recebeu o link dele para assinar pelo escritório. Diga isso em 1 linha."}
    if r.get("sem_plano_api"):
        return {"ok": False, "erro": r["erros"][0], "instrucao": (
            "Explique em 2 ou 3 linhas: o ZapSign só envia sozinho com o Plano de API; o PDF final (contrato + "
            "procuração) já está no WhatsApp dele com o passo a passo; ele sobe no ZapSign, e quando mandar o link "
            "do cliente você envia ao cliente na hora.")}
    return {"ok": False, "erro": "; ".join(r.get("erros") or ["falha ao aprovar"]),
            "instrucao": "Diga o que faltou; ele pode corrigir pela página de aprovação ou mandando o dado."}


async def _enviar_link(a: dict) -> dict:
    """Manda ao cliente o link de assinatura que o advogado gerou no ZapSign à mão."""
    cid = (a.get("contact_id") or "").strip()
    links = re.findall(r"https://\S+", a.get("link") or "")
    lead = db.get_lead(cid) if cid else {}
    c = lead.get("contratante") or {}
    if not c.get("nome_completo"):
        return {"ok": False, "erro": "Esse contato não tem contrato em andamento. Busque o cliente (buscar_cliente)."}
    if not links:
        return {"ok": False, "erro": "Link inválido: mande o link completo do ZapSign (começa com https://)."}
    rep = documentos.representante(c)
    primeiro = ((rep or {}).get("nome_completo") or c["nome_completo"]).split(" ")[0].title()
    if len(links) in (2, 3):
        texto = (f"Prontinho, {primeiro}! Aqui estão os links para assinar pelo celular:\n"
                 + "\n".join(f"{r}: {lk}" for r, lk in zip(assinatura.ROTULOS_DOCS, links)) + "\n\n"
                 "É só abrir cada um, conferir os dados e assinar na tela. Qualquer dúvida, me chama aqui.")
    else:
        texto = (f"Prontinho, {primeiro}! Aqui {'está o link' if len(links) == 1 else 'estão os links'} para assinar "
                 "pelo celular:\n" + "\n".join(links)
                 + "\n\nÉ só abrir, conferir os dados e assinar na tela. Qualquer dúvida, me chama aqui.")
    await digisac.enviar_texto(cid, texto, db.get_conversa(cid).get("service_id"))
    assinatura.marcar_enviado_a_mao(cid, links)
    log.info("Link de assinatura enviado à mão para %s", cid)
    return {"ok": True, "instrucao": f"Diga em 1 linha que o link foi para {primeiro} pelo WhatsApp do escritório."}


async def _guardar_material(a: dict) -> dict:
    adv = _quem.get() or db.kv_get("contato_advogado")
    if not adv:
        return {"ok": False, "erro": "Não sei qual é o contato de quem mandou o arquivo no Digisac."}
    msgs = await digisac.listar_mensagens(adv, 20)
    if isinstance(msgs, dict):
        return {"ok": False, "erro": f"Não consegui ler as mensagens dele ({msgs.get('erro')})."}
    novos = materiais.pendentes(msgs)
    if a.get("quantos"):
        novos = novos[-int(a["quantos"]):]
    if not novos:
        return {"ok": False, "erro": "Não achei foto/PDF/vídeo dele das últimas 2 horas ainda não guardado. Peça "
                "para ele mandar o arquivo aqui e dizer o tipo."}
    guardados, erros = [], []
    for m in novos:
        try:
            arq = await digisac.baixar_arquivo(m, tentativas=3)
        except Exception:
            arq = None
        if not arq:
            erros.append("um arquivo não baixou do Digisac")
            continue
        r = materiais.guardar(a["tipo"], *arq)
        if r["ok"]:
            materiais.marcar_guardado(m["id"], r["arquivo"])
            guardados.append(r["arquivo"])
        else:
            erros.append(r["erro"])
    return {"ok": bool(guardados), "guardados": guardados, "erros": erros, "materiais_agora": materiais.resumo(),
            "instrucao": "Confirme em 1 ou 2 linhas o que foi guardado e que você passa a usar com os leads."}


async def _listar_materiais(a: dict) -> dict:
    return {"ok": True, "materiais": materiais.resumo(),
            "instrucao": "Liste em poucas linhas; tipo sem arquivo = a Dani não usa esse material."}


async def _apagar_material(a: dict) -> dict:
    apagados = materiais.apagar(a["tipo"], a.get("numero"))
    return {"ok": bool(apagados), "apagados": apagados, "materiais_agora": materiais.resumo()}


# ------------------------------------------------------------------ conversa com o advogado
def _guardar(messages: list[dict], maximo: int = 30) -> list[dict]:
    """Histórico da sessão: sem imagens/PDFs (pesados), no máximo `maximo` mensagens, sempre começando numa mensagem
    do advogado e terminando numa resposta da Dani (senão a API recusa)."""
    def sem_anexo(blocos: list) -> list:
        out = []
        for b in blocos:
            if b.get("type") in ("image", "document"):
                continue
            if b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                b = {**b, "content": sem_anexo(b["content"]) or [{"type": "text", "text": "[anexo]"}]}
            out.append(b)
        return out

    leve = []
    for m in messages:
        if isinstance(m.get("content"), list):
            m = {**m, "content": sem_anexo(m["content"]) or [{"type": "text", "text": "[anexo]"}]}
        leve.append(m)
    if not leve or leve[-1]["role"] != "assistant":
        return []
    leve = leve[-maximo:]
    while leve and (leve[0]["role"] != "user" or any(b.get("type") == "tool_result" for b in leve[0]["content"]
                                                     if isinstance(b, dict))):
        leve.pop(0)
    return leve


async def processar(cid: str, conteudo: list[dict], service_id: str | None = None) -> str | None:
    """Trata uma mensagem do advogado. Devolve o texto enviado a ele (None se não era com a Dani)."""
    from . import agent  # import tardio: agent é pesado e importa outros módulos
    s = settings()
    _quem.set(cid)
    sessao = _sessao()
    if not sessao and s.comandos_so_com_nome and not chamou_a_dani(conteudo):
        trecho = " ".join(b.get("text", "") for b in conteudo if b.get("type") == "text")[-120:]
        log.info("Mensagem do advogado sem chamar a Dani; ignorada: %s", trecho)
        return None
    messages = (sessao.get("hist") or []) + [{"role": "user", "content": conteudo}]
    texto = ""
    for _ in range(8):
        resp = await agent.client().beta.messages.create(
            model=s.claude_model, max_tokens=4000, system=_system() + _quem_fala(), tools=TOOLS, messages=messages,
            output_config={"effort": "medium"}, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        messages.append({"role": "assistant",
                         "content": [b.model_dump(mode="json", exclude_none=True) for b in resp.content]})
        if (t := "\n\n".join(b.text for b in resp.content if b.type == "text" and b.text.strip())):
            texto = t
        usos = [b for b in resp.content if b.type == "tool_use"]
        if not usos:
            break
        resultados = []
        for u in usos:
            fn = {"preparar_contrato": _preparar, "buscar_cliente": _buscar, "ler_conversa": _ler_conversa,
                  "refazer_contrato": _refazer, "aprovar_e_enviar": _aprovar,
                  "enviar_link_assinatura": _enviar_link, "guardar_material": _guardar_material,
                  "listar_materiais": _listar_materiais, "apagar_material": _apagar_material,
                  "declaracao_hipossuficiencia": _declaracao}.get(u.name)
            try:
                out = await fn(u.input) if fn else {"erro": "ferramenta desconhecida"}
            except Exception as e:
                log.exception("Falha em %s", u.name)
                out = {"ok": False, "erro": f"falha técnica: {e}"[:300]}
            resultados.append({"type": "tool_result", "tool_use_id": u.id,
                               "content": out if isinstance(out, list) else json.dumps(out, ensure_ascii=False)})
        messages.append({"role": "user", "content": resultados})
    db.kv_set(_chave_sessao(), json.dumps({"ate": time.time() + SESSAO,
                                           "hist": _guardar(agent._sem_thinking(messages))}, ensure_ascii=False))
    if SEM_RESPOSTA in texto or not texto.strip():
        return None
    await digisac.enviar_texto(cid, texto, service_id)
    return texto


def nota_para_dani(lead: dict) -> str | None:
    """Aviso, uma vez, na primeira resposta do cliente que o advogado fechou por fora."""
    n = lead.get("_nota_advogado")
    if not n or n.get("informada"):
        return None
    c = lead.get("contratante") or {}
    conhecidos = {r: c[k] for k, r in CAMPOS_CONTRATANTE.items() if c.get(k)}
    rep = documentos.representante(c)
    if rep:
        papel = documentos.REPRESENTANTES[rep["tipo"]][1]
        quem = (f" O contrato é no nome do TITULAR da dívida, {c.get('nome_completo')}; quem conversa com você e "
                f"assina é o(a) {papel} ({rep.get('nome_completo') or 'nome a confirmar'}). Dados já conhecidos de "
                f"quem assina: {json.dumps({r: rep[k] for k, r in CAMPOS_CONTRATANTE.items() if rep.get(k)}, ensure_ascii=False)}. "
                f"No registrar_fechamento, os dados do titular vão nos campos principais e os de quem assina em "
                f"representante (tipo {rep['tipo']}).")
    else:
        quem = ""
    hon = lead.get("proposta") or {}
    ini, ex = hon.get("inicial") or {}, hon.get("exito") or {}
    tipo = documentos.tipo_servico(lead)
    outro = tipo == documentos.OUTRO
    formas = {"parcelado": "parcelado (entrada + parcelas)", "avista": "à vista",
              "cartao": f"à vista no PIX ou em até {c.get('parcelas') or ''}x no cartão de crédito "
                        "(forma_pagamento cartao)"}
    pag = ("forma de pagamento já definida: " + formas.get(c.get("forma_pagamento"), "à vista")) \
        if c.get("forma_pagamento") else f"pergunte se prefere pagar à vista ou parcelado ({ini.get('texto')})"
    caso = (f"Serviço: {documentos.descricao_servico(lead)} (tipo_servico personalizado; NÃO troque por revisional)"
            if outro else
            f"Banco: {lead.get('banco') or 'pergunte'}; dívida: {_divida_txt(lead.get('valor_divida_atual'))}; tipo "
            f"de serviço: {tipo}")
    return ("[sistema: este contato JÁ FECHOU com o advogado, que pediu para você preparar o contrato. Você já "
            f"enviou a ele: \"{n['abertura']}\". Dados já conhecidos: {json.dumps(conhecidos, ensure_ascii=False)}."
            f"{quem} "
            f"{caso}; honorário inicial {ini.get('texto')} e êxito de {ex.get('pct_sobre_economia')}% "
            f"{'do proveito econômico' if outro else 'da economia'}; {pag}. NÃO faça triagem, qualificação, análise nem proposta. Só colete o que falta (leia "
            "fotos de documentos se ele mandar) e chame registrar_fechamento com esse tipo_servico. Dúvida sobre o "
            "caso ou sobre os honorários: diga que o advogado responde e chame transferir_humano.]")


def marcar_nota_informada(cid: str) -> None:
    lead = db.get_lead(cid)
    if lead.get("_nota_advogado"):
        lead["_nota_advogado"]["informada"] = True
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
