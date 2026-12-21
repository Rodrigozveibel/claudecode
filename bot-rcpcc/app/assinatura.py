"""Do "Vamos começar?" à assinatura: aprovação do advogado com um toque e envio pelo ZapSign.

1. Lead aceita e a Dani registra o fechamento: as minutas vão ao WhatsApp do advogado junto com um link de aprovação.
2. O link abre uma página com os dados do contrato (editáveis) e o vencimento da 1ª parcela. Abrir não muda nada
   (o WhatsApp abre links para gerar a prévia); só o botão "Aprovar e enviar" envia.
3. Aprovado: o contrato e a procuração finais vão para o ZapSign e a Dani manda o link de assinatura ao cliente.
4. Um laço confere de tempos em tempos se o cliente assinou e avisa o advogado (emitir a cobrança) e o cliente.
"""
from __future__ import annotations

import html
import json
import logging
import os
import secrets
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from . import asaas, db, digisac, documentos, honorarios, materiais, zapsign
from .config import settings

log = logging.getLogger("assinatura")

VALIDADE = 7 * 24 * 3600          # link de aprovação vale 7 dias
ACOMPANHAR = 30 * 24 * 3600       # confere a assinatura por até 30 dias
CAMPOS = [("nome_completo", "Nome completo"), ("cpf", "CPF"), ("rg", "RG"), ("nacionalidade", "Nacionalidade"),
          ("estado_civil", "Estado civil"), ("profissao", "Profissão"), ("endereco_com_cep", "Endereço com CEP"),
          ("email", "E-mail"), ("banco", "Parte contrária (banco, empresa ou pessoa)"),
          ("valor_divida", "Dívida atual (R$)")]
# serviço personalizado (qualquer ação fora das bancárias): o que vai escrito no contrato e na procuração
CAMPOS_SERVICO = [("acao", "Ação ou serviço (como vai no contrato)"),
                  ("resumo", "Resumo para o cliente (opcional)"),
                  ("detalhes", "O que identifica o caso (opcional: imóvel, lote, contrato nº...)"),
                  ("base_exito", "Êxito sobre (opcional; em branco: proveito econômico)")]
OPCIONAIS_OUTRO = ("banco", "valor_divida")
ROTULOS_DOCS = ("Contrato", "Procuração", "Declaração de hipossuficiência")  # ordem dos links ao cliente
# representante do contratante (curador, procurador, pai/mãe, tutor): é quem assina
CAMPOS_REP = [("nome_completo", "Nome completo"), ("cpf", "CPF"), ("rg", "RG"), ("nacionalidade", "Nacionalidade"),
              ("estado_civil", "Estado civil"), ("profissao", "Profissão"), ("endereco_com_cep", "Endereço com CEP"),
              ("email", "E-mail (recebe o link de assinatura)")]
TIPOS_REP = {"": "Não tem (o próprio cliente assina)", "curador": "Curador(a)", "procurador": "Procurador(a)",
             "pai_mae": "Pai ou mãe (menor de idade)", "tutor": "Tutor(a)"}


# ------------------------------------------------------------------ registro
def _carregar(token: str) -> dict | None:
    bruto = db.kv_get(f"aprov:{token}")
    return json.loads(bruto) if bruto else None


def _salvar(token: str, dados: dict) -> None:
    db.kv_set(f"aprov:{token}", json.dumps(dados, ensure_ascii=False))


def _acompanhando() -> list[str]:
    return json.loads(db.kv_get("zapsign_envios") or "[]")


def criar_aprovacao(cid: str) -> str:
    """Novo link de aprovação; o anterior deste cliente, se ainda pendente, deixa de valer (evita envio duplo)."""
    if (anterior := db.kv_get(f"aprov_cid:{cid}")) and (a := _carregar(anterior)) and a["status"] == "pendente":
        a["status"] = "substituido"
        _salvar(anterior, a)
    token = secrets.token_urlsafe(24)
    _salvar(token, {"cid": cid, "criado": time.time(), "status": "pendente"})
    db.kv_set(f"aprov_cid:{cid}", token)
    return token


def advogado_signatario() -> str:
    """Nome de quem assina pelo escritório no ZapSign (o sócio)."""
    return settings().advogado_nome_completo.title().replace(" De ", " de ").replace(" Da ", " da ")


def situacao(cid: str) -> str | None:
    """Status do último link de aprovação do cliente: pendente, enviando, enviado, assinado, nao_aprovado..."""
    token = db.kv_get(f"aprov_cid:{cid}")
    a = _carregar(token) if token else None
    return a["status"] if a else None


def url_base() -> str:
    s = settings()
    base = s.url_publica or (f"https://{os.environ['RAILWAY_PUBLIC_DOMAIN']}"
                             if os.environ.get("RAILWAY_PUBLIC_DOMAIN") else "")
    return base.rstrip("/")


def link(token: str) -> str:
    return f"{url_base()}/aprovar/{token}"


# ------------------------------------------------------------------ dados do formulário
def _brl_para_float(t: str) -> float | None:
    t = (t or "").replace("R$", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t) if t else None
    except ValueError:
        return None


def valores_iniciais(cid: str) -> dict:
    lead = db.get_lead(cid)
    c = lead.get("contratante") or {}
    s = settings()
    divida = c.get("valor_divida") or lead.get("valor_divida_atual")
    v = {k: c.get(k) or "" for k, _ in CAMPOS}
    rep = documentos.representante(c) or {}
    v.update({f"rep_{k}": rep.get(k) or "" for k, _ in CAMPOS_REP},
             rep_tipo=rep.get("tipo") or "", rep_documento=rep.get("documento") or "")
    if rep:
        v["rep_nacionalidade"] = rep.get("nacionalidade") or "brasileiro(a)"
    sv = documentos.servico_de(lead)
    v.update({f"servico_{k}": sv.get(k) or "" for k, _ in CAMPOS_SERVICO},
             servico_judicial="nao" if sv.get("judicial") is False else "sim")
    v.update(nacionalidade=c.get("nacionalidade") or "brasileiro(a)", banco=lead.get("banco") or c.get("banco") or "",
             valor_divida=(f"{divida:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if divida else ""),
             forma_pagamento=c.get("forma_pagamento") or "parcelado",
             como_pagar=c.get("como_pagar") or "",
             tipo_servico=documentos.tipo_servico(c) if c.get("tipo_servico") else documentos.tipo_servico(lead),
             numero_processo=lead.get("numero_processo") or "",
             parcelas=str(c.get("parcelas") or honorarios.plano(divida, lead.get("honorarios"))["parcelas"]),
             vencimento=_vencimento_inicial(lead))
    return v


def _vencimento_inicial(lead: dict) -> str:
    """A data que o advogado combinou (se ainda não passou) ou hoje + vencimento_dias."""
    s = settings()
    hoje = datetime.now(ZoneInfo(s.fuso)).date()
    try:
        combinado = date.fromisoformat(lead.get("primeiro_vencimento") or "")
    except ValueError:
        combinado = None
    return (combinado if combinado and combinado >= hoje else hoje + timedelta(days=s.vencimento_dias)).isoformat()


def ler_formulario(corpo: bytes) -> dict:
    q = parse_qs(corpo.decode("utf-8", "replace"), keep_blank_values=True)
    extras = [("forma_pagamento", ""), ("parcelas", ""), ("vencimento", ""), ("tipo_servico", ""),
              ("numero_processo", ""), ("rep_tipo", ""), ("rep_documento", ""), ("servico_judicial", ""),
              ("como_pagar", "")]
    extras += [(f"rep_{k}", "") for k, _ in CAMPOS_REP] + [(f"servico_{k}", "") for k, _ in CAMPOS_SERVICO]
    f = {k: (q.get(k) or [""])[0].strip() for k, _ in CAMPOS + extras}
    f["tipo_servico"] = f["tipo_servico"] or "revisional"
    return f


def validar(f: dict, hon: dict | None = None) -> list[str]:
    """hon: honorários validados pelo advogado para o caso. No padrão (com entrada) o nº de parcelas é fixo."""
    s = settings()
    p = honorarios.plano(None, hon)
    max_parc = p["parcelas"]
    com_rep = bool(f.get("rep_tipo"))
    opcionais = (documentos.OPCIONAIS_REPRESENTADO if com_rep else ()) + \
        (OPCIONAIS_OUTRO if f.get("tipo_servico") == documentos.OUTRO else ())
    erros = [f"Preencha: {rotulo}" for k, rotulo in CAMPOS if not f.get(k) and k not in opcionais]
    if f.get("cpf") and not honorarios.cpf_valido(f["cpf"]):
        erros.append("CPF inválido")
    if f.get("rep_tipo") and f["rep_tipo"] not in documentos.REPRESENTANTES:
        erros.append("Escolha o tipo de representante")
    elif com_rep:
        erros += [f"Preencha (representante): {rotulo}" for k, rotulo in CAMPOS_REP if not f.get(f"rep_{k}")]
        if f.get("rep_cpf") and not honorarios.cpf_valido(f["rep_cpf"]):
            erros.append("CPF do representante inválido")
    if f.get("valor_divida") and not _brl_para_float(f["valor_divida"]):
        erros.append("Dívida atual: use um valor como 45.000,00")
    if f.get("tipo_servico") not in documentos.TIPOS:
        erros.append("Escolha o tipo de serviço")
    elif f["tipo_servico"] == documentos.OUTRO and not f.get("servico_acao"):
        erros.append("Preencha: ação ou serviço (como vai no contrato)")
    if not f.get("como_pagar"):
        erros.append("Preencha: como o cliente vai pagar (PIX, boleto, link do cartão...)")
    if f.get("forma_pagamento") not in ("avista", "parcelado", "cartao"):
        erros.append("Escolha a forma de pagamento")
    if f.get("forma_pagamento") == "cartao":
        try:
            n = int(f.get("parcelas") or 0)
        except ValueError:
            n = 0
        if not 1 <= n <= 12:
            erros.append("Cartão: de 1 a 12 vezes")
    elif f.get("forma_pagamento") == "parcelado" and not p["entrada_pct"]:
        try:
            n = int(f.get("parcelas") or 0)
        except ValueError:
            n = 0
        if not 2 <= n <= max(2, max_parc):
            erros.append(f"Parcelas: de 2 a {max_parc}")
    try:
        if date.fromisoformat(f.get("vencimento") or "") < datetime.now(ZoneInfo(s.fuso)).date():
            erros.append("O vencimento não pode ser antes de hoje")
    except ValueError:
        erros.append("Informe o vencimento da 1ª parcela")
    falta = documentos.pendencias_escritorio()
    if falta:
        erros.append(f"Falta no Railway (Variables): {', '.join(falta)}")
    return erros


# ------------------------------------------------------------------ envio
async def aprovar(token: str, f: dict) -> dict:
    """Gera a versão final, cria o envelope no ZapSign e manda o link ao cliente. Devolve {"ok"} ou {"erros"}."""
    a = _carregar(token)
    if not a or a["status"] != "pendente" or time.time() - a["criado"] > VALIDADE:
        return {"erros": ["Este link já foi usado ou expirou."]}
    if not zapsign.configurado():
        return {"erros": ["ZapSign não configurado: falta ZAPSIGN_API_TOKEN no Railway."]}
    cid = a["cid"]
    if erros := validar(f, db.get_lead(cid).get("honorarios")):
        return {"erros": erros}
    a["status"] = "enviando"  # trava contra clique duplo
    _salvar(token, a)
    try:
        return await _enviar(token, a, cid, f)
    except zapsign.SemPlanoAPI:
        log.warning("ZapSign sem plano de API: contrato de %s vai ao advogado para subir à mão", cid)
        a["status"] = "pendente"
        _salvar(token, a)
        return {"erros": [SEM_PLANO], "sem_plano_api": True}
    except Exception as e:
        log.exception("Falha ao enviar contrato de %s para o ZapSign", cid)
        a["status"] = "pendente"
        _salvar(token, a)
        return {"erros": [f"Não consegui enviar ao ZapSign: {e}"[:400]]}


SEM_PLANO = ("O ZapSign recusou o envio automático: a conta ainda não tem o Plano de API (Equipe ou Enterprise). "
             "Mandei no seu WhatsApp o contrato e a procuração finais, em PDFs separados: suba cada um no ZapSign "
             "(a procuração só com o cliente assinando) e mande os links do cliente para a Dani "
             "(\"Dani, manda estes links pro Fulano: ...\").")


async def aprovar_pelo_whatsapp(cid: str, vencimento_iso: str | None = None, como_pagar: str | None = None) -> dict:
    """"Dani, pode mandar": aprova com os dados que estão na página de aprovação (e a data e a forma de pagar, se
    vierem)."""
    token = db.kv_get(f"aprov_cid:{cid}")
    a = _carregar(token) if token else None
    if a and a["status"] in ("enviado", "enviando", "assinado", "enviado_manual"):
        return {"erros": [f"Esse contrato já foi enviado ({a['status']})."]}
    if not a or a["status"] != "pendente" or time.time() - a["criado"] > VALIDADE:
        token = criar_aprovacao(cid)
    f = valores_iniciais(cid)
    if vencimento_iso:
        f["vencimento"] = vencimento_iso
    if como_pagar:
        f["como_pagar"] = como_pagar
    return await aprovar(token, f)


async def _mandar_para_subir_a_mao(cid: str, nome: str, quem_assina: str, pdf_c: bytes, pdf_p: bytes | None,
                                   pdf_d: bytes | None = None) -> None:
    """Sem plano de API no ZapSign: o advogado recebe a versão final para subir no ZapSign pelo app."""
    s = settings()
    if not s.advogado_whatsapp:
        return
    primeiro = nome.split(" ")[0].lower()
    await digisac.enviar_arquivo_numero(s.advogado_whatsapp, pdf_c, "application/pdf", f"contrato-{primeiro}.pdf",
                                        f"Contrato - {nome}")
    if pdf_p:
        await digisac.enviar_arquivo_numero(s.advogado_whatsapp, pdf_p, "application/pdf",
                                            f"procuracao-{primeiro}.pdf", f"Procuração - {nome}")
    if pdf_d:
        await digisac.enviar_arquivo_numero(s.advogado_whatsapp, pdf_d, "application/pdf",
                                            f"declaracao-hipossuficiencia-{primeiro}.pdf",
                                            f"Declaração de hipossuficiência - {nome}")
    quem = quem_assina.split(" ")[0].title()
    await digisac.enviar_texto_numero(
        s.advogado_whatsapp,
        f"*Contrato de {nome} pronto para assinar*\nO ZapSign recusou o envio automático porque a conta ainda não "
        "tem o Plano de API. Por enquanto, à mão, no ZapSign (app ou site) > Novo documento:\n"
        f"1. Contrato: signatários {quem_assina} e você.\n"
        + (f"2. Procuração (outro documento): signatário só {quem_assina}.\n" if pdf_p else "")
        + (f"3. Declaração de hipossuficiência (outro documento): signatário só {quem_assina}.\n" if pdf_d else "")
        + f"Depois me mande o{'s links' if pdf_p else ' link'} do cliente: *Dani, manda "
        f"{'estes links' if pdf_p else 'este link'} pro {quem}:* (cole{' o do contrato e o da procuração' if pdf_p else ' o link'})")


def marcar_enviado_a_mao(cid: str, links: str | list[str]) -> None:
    token = db.kv_get(f"aprov_cid:{cid}")
    a = (_carregar(token) if token else None) or {"cid": cid, "criado": time.time()}
    a.update(status="enviado_manual", enviado=time.time(), links=[links] if isinstance(links, str) else links)
    token = token or secrets.token_urlsafe(24)
    _salvar(token, a)
    db.kv_set(f"aprov_cid:{cid}", token)


async def _enviar(token: str, a: dict, cid: str, f: dict) -> dict:
    s = settings()
    lead = db.get_lead(cid)
    c = {**(lead.get("contratante") or {}), **{k: f[k] for k, _ in CAMPOS if k not in ("banco", "valor_divida")}}
    plano = honorarios.plano(_brl_para_float(f["valor_divida"]), lead.get("honorarios"))
    parcelas = None
    if f["forma_pagamento"] == "parcelado":  # com entrada, o nº de parcelas é o do plano
        parcelas = plano["parcelas"] if plano["entrada_pct"] else int(f["parcelas"])
    elif f["forma_pagamento"] == "cartao":
        parcelas = int(f.get("parcelas") or plano["parcelas"])
    c.update(forma_pagamento=f["forma_pagamento"], parcelas=parcelas, valor_divida=_brl_para_float(f["valor_divida"]),
             como_pagar=f.get("como_pagar") or None)
    venc = date.fromisoformat(f["vencimento"]).strftime("%d/%m/%Y")
    tipo, processo = f["tipo_servico"], f.get("numero_processo") or None
    c.update(tipo_servico=tipo, numero_processo=processo)
    if tipo == documentos.OUTRO:
        c["servico"] = {**(c.get("servico") or {}),
                        **{k: f.get(f"servico_{k}") or None for k, _ in CAMPOS_SERVICO},
                        "judicial": f.get("servico_judicial") != "nao"}
    else:
        c.pop("servico", None)
    if f.get("rep_tipo"):
        c["representante"] = {"tipo": f["rep_tipo"], "documento": f.get("rep_documento") or None,
                              **{k: f.get(f"rep_{k}") or None for k, _ in CAMPOS_REP}}
    else:
        c.pop("representante", None)
    lead.update(contratante=c, banco=f["banco"] or None, tipo_servico=tipo, numero_processo=processo,
                proposta=honorarios.calcular(c["valor_divida"] or 0, lead.get("honorarios")))
    db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))

    contrato = documentos.contrato(c, f["banco"] or None, c["valor_divida"], vencimento=venc, final=True, tipo=tipo,
                                   processo=processo, hon=lead.get("honorarios"))
    procuracao = documentos.procuracao(c, f["banco"] or None, final=True, tipo=tipo, processo=processo)  # sempre
    declaracao = documentos.declaracao_hipossuficiencia(c) if c.get("hipossuficiencia") else None  # se ele pediu
    if documentos.pendentes(contrato) or (procuracao and documentos.pendentes(procuracao)) \
            or (declaracao and documentos.pendentes(declaracao)):
        a["status"] = "pendente"
        _salvar(token, a)
        return {"erros": ["Ainda há campos [PREENCHER] no documento; confira os dados."]}
    pdf_c = documentos.render_pdf(contrato)
    pdf_p = documentos.render_pdf(procuracao) if procuracao else None
    pdf_d = documentos.render_pdf(declaracao) if declaracao else None
    documentos.salvar(cid, "contrato-final", pdf_c)
    if pdf_p:
        documentos.salvar(cid, "procuracao-final", pdf_p)
    if pdf_d:
        documentos.salvar(cid, "declaracao-hipossuficiencia-final", pdf_d)

    contato = await digisac.get_contato(cid)
    telefone = (contato.get("data") or {}).get("number") or c.get("telefone")
    nome = c["nome_completo"]
    rep = documentos.representante(c)
    quem_assina = rep["nome_completo"] if rep else nome  # com representante, é ele quem assina
    sigs = [zapsign.signatario(quem_assina, telefone, (rep or c).get("email"))]
    pelo_escritorio = advogado_signatario()  # o advogado assina pelo escritório; o link vai ao WhatsApp dele
    sigs.append(zapsign.signatario(pelo_escritorio, None, s.zapsign_email_escritorio or None,
                                   email_automatico=bool(s.zapsign_email_escritorio)))
    try:
        doc = await zapsign.criar_documento(f"Contrato de honorários - {nome}", pdf_c, sigs, cid)
    except zapsign.SemPlanoAPI:
        await _mandar_para_subir_a_mao(cid, nome, quem_assina, pdf_c, pdf_p, pdf_d)
        raise
    docs = [doc["token"]]
    links = [zapsign.link_do_signatario(doc, quem_assina)]
    # procuração (e a declaração, se pedida) são outros documentos: só o cliente assina (o advogado, só o contrato)
    for rotulo, pdf in [("Procuração", pdf_p), ("Declaração de hipossuficiência", pdf_d)]:
        if not pdf:
            continue
        try:
            outro = await zapsign.criar_documento(f"{rotulo} - {nome}", pdf, sigs[:1], cid)
        except Exception:
            for t in docs:  # nada foi ao cliente: desfaz, para um novo envio não duplicar
                await zapsign.apagar(t)
            raise
        docs.append(outro["token"])
        links.append(zapsign.link_do_signatario(outro, quem_assina))

    link_adv = zapsign.link_do_signatario(doc, pelo_escritorio, exato=True)
    if s.advogado_whatsapp:
        try:
            await digisac.enviar_texto_numero(
                s.advogado_whatsapp,
                f"*Assine o contrato de {nome}* (pelo escritório)\n"
                + (f"{link_adv}\n" if link_adv else "O ZapSign não devolveu o seu link: assine pelo painel do ZapSign.\n")
                + f"O link do cliente já foi para {quem_assina.split(' ')[0].title()} pelo WhatsApp.")
        except Exception:
            log.exception("Falha ao mandar ao advogado o link de assinatura de %s", cid)

    pag = ("à vista" if c["forma_pagamento"] == "avista" else
           f"entrada + {c['parcelas']}x" if plano["entrada_pct"] else f"{c['parcelas']}x")
    a.update(status="enviado", enviado=time.time(), docs=docs, links=links, nome=nome, pagamento=pag,
             vencimento=venc, signatario=quem_assina, escritorio=pelo_escritorio, link_escritorio=link_adv)
    _salvar(token, a)
    db.kv_set("zapsign_envios", json.dumps(_acompanhando() + [token]))

    primeiro = quem_assina.split(" ")[0].title()
    if len(links) == 1:
        texto = (f"Prontinho, {primeiro}! Aqui está o link para assinar "
                 f"{'o contrato e a procuração' if pdf_p else 'o contrato'} pelo celular:\n"
                 f"{links[0]}\n\nÉ só abrir, conferir os dados e assinar na tela. Qualquer dúvida, me chama aqui.")
    else:
        texto = (f"Prontinho, {primeiro}! Aqui estão os links para assinar pelo celular:\n"
                 + "\n".join(f"{r}: {lk}" for r, lk in zip(ROTULOS_DOCS, links)) + "\n\n"
                 "É só abrir cada um, conferir os dados e assinar na tela. Qualquer dúvida, me chama aqui.")
    await digisac.enviar_texto(cid, texto, db.get_conversa(cid).get("service_id"))
    log.info("Contrato de %s enviado ao ZapSign (%s)", cid, ", ".join(docs))
    return {"ok": True, "nome": nome}


def recusar(token: str) -> bool:
    a = _carregar(token)
    if not a or a["status"] != "pendente":
        return False
    a["status"] = "nao_aprovado"
    _salvar(token, a)
    return True


# ------------------------------------------------------------------ acompanhamento
def lista_documentos(lead: dict) -> list[str]:
    """O que pedir ao cliente DEPOIS da assinatura (antes dela, a Dani não pede documento nenhum)."""
    if documentos.tipo_servico(lead) == documentos.OUTRO:
        judicial = documentos.tem_processo(documentos.OUTRO, documentos.servico_de(lead))
        return ["Foto do RG ou da CNH",
                "Comprovante de residência (conta de luz, água ou telefone)",
                *(["Comprovante de renda (holerite, extrato do benefício ou outro)"] if judicial else []),
                "O contrato ou os documentos do caso (por exemplo, o contrato assinado com a outra parte)",
                "Comprovantes de pagamento (boletos pagos, recibos, extratos), se houver",
                "Conversas, e-mails ou notificações trocados com a outra parte, se houver"]
    itens = ["Foto do RG ou da CNH",
             "Comprovante de residência (conta de luz, água ou telefone)",
             "Comprovante de renda (holerite, extrato do benefício ou outro)",
             "Contrato do banco ou print do app com os dados da dívida (se não tiver, a gente pede ao banco)",
             "Extrato da conta dos últimos 6 meses",
             "Últimas 3 faturas, se a dívida for de cartão",
             "Contratos anteriores, se você já renegociou ou juntou dívidas com o banco"]
    if documentos.tipo_servico(lead) == "defesa_execucao":
        itens.append("Foto da citação ou de qualquer papel do processo que você recebeu")
    return itens


def boas_vindas_com_documentos(primeiro: str, lead: dict) -> str:
    s = settings()
    return (f"Recebemos a sua assinatura, {primeiro}! Seja muito bem-vindo(a) ao {s.nome_escritorio}.\n\n"
            "Para começarmos o seu caso, me mande por aqui, quando puder (foto pelo celular serve):\n"
            + "\n".join(f"- {i}" for i in lista_documentos(lead))
            + "\n\nSe não tiver algum, me avisa que a gente te ajuda a conseguir. As instruções de pagamento a "
            "nossa equipe envia por aqui.")


async def verificar_assinaturas() -> int:
    """Confere no ZapSign os envelopes enviados. Devolve quantos foram assinados nesta rodada."""
    from . import agent  # import tardio: agent importa este módulo
    assinados, seguir = 0, []
    for token in _acompanhando():
        a = _carregar(token)
        if not a or a.get("status") != "enviado":
            continue
        if time.time() - a.get("enviado", 0) > ACOMPANHAR:
            continue
        try:
            detalhes = [await zapsign.detalhe(d) for d in a["docs"]]
        except Exception:
            log.exception("Falha ao consultar o ZapSign (%s)", token)
            seguir.append(token)
            continue
        cliente = a.get("signatario") or a["nome"]
        status = [zapsign.status_do_signatario(d, cliente) for d in detalhes]  # vale a assinatura do cliente
        falta_escritorio = bool(a.get("escritorio")) and \
            zapsign.status_do_signatario(detalhes[0], a["escritorio"]) != "signed"
        ctx = agent.Contexto(contact_id=a["cid"], nome=a.get("nome", ""))
        if any(d.get("status") == "refused" for d in detalhes) or any(x == "refused" for x in status):
            a["status"] = "recusado_pelo_cliente"
            _salvar(token, a)
            await agent._avisar_advogado(ctx, "Cliente RECUSOU a assinatura no ZapSign",
                                         f"{a['nome']}: confira o motivo no ZapSign e fale com ele.")
        elif all(x == "signed" for x in status):
            assinados += 1
            a["status"] = "assinado"
            _salvar(token, a)
            lead = db.get_lead(a["cid"])
            inicial = ((lead.get("proposta") or {}).get("inicial") or {}).get("valor_fmt") \
                or honorarios._brl(honorarios.plano(None, lead.get("honorarios"))["fixo"])
            await agent._avisar_advogado(ctx, "CONTRATO ASSINADO - emitir a cobrança",
                                         f"{a['nome']}\nHonorário inicial: {inicial} ({a['pagamento']}), "
                                         f"1º vencimento {a['vencimento']}."
                                         + ("\nA cobrança vai para o Asaas automaticamente." if asaas.configurado() else "")
                                         + f"\nPara o Astrea (cadastro manual): cliente {a['nome']}, contrato "
                                           f"assinado, honorários {inicial} ({a['pagamento']}), 1º vencimento "
                                           f"{a['vencimento']}."
                                         + (f"\nFalta a sua assinatura: {a.get('link_escritorio') or 'veja no ZapSign'}"
                                            if falta_escritorio else ""))
            primeiro = (a.get("signatario") or a["nome"]).split(" ")[0].title()
            sid = db.get_conversa(a["cid"]).get("service_id")
            await digisac.enviar_texto(a["cid"], boas_vindas_com_documentos(primeiro, lead), sid)
            for f in materiais.listar("checklist")[:1]:  # se o escritório guardou um checklist próprio
                try:
                    await digisac.enviar_arquivo(a["cid"], f.read_bytes(), materiais.mime(f), f.name, sid)
                except Exception:
                    log.exception("Falha ao enviar o checklist a %s", a["cid"])
            lead["documentos_pedidos_em"] = time.time()
            db.salvar_lead(a["cid"], lead, lead.get("_score"), lead.get("_classificacao"))
            await _lancar_cobranca(token, a, lead, ctx)
        else:
            seguir.append(token)
    db.kv_set("zapsign_envios", json.dumps(seguir))
    return assinados


async def _lancar_cobranca(token: str, a: dict, lead: dict, ctx) -> None:
    """Contrato assinado: cria as cobranças no Asaas e manda o link da primeira ao cliente."""
    from . import agent
    if not asaas.configurado():
        return
    try:
        r = await asaas.lancar(token, a, lead)
        if r.get("ja_lancado") or not r.get("cobrancas"):
            return
        primeira = r["cobrancas"][0]
        primeiro = (a.get("signatario") or a["nome"]).split(" ")[0].title()
        await digisac.enviar_texto(
            a["cid"], f"{primeiro}, já deixei a cobrança dos honorários pronta: {honorarios._brl(primeira['valor'])}, "
                      f"vencimento em {asaas._fmt_data(primeira['venc'])}. Pode pagar por PIX por este link: "
                      f"{primeira['link']}\nAs demais parcelas chegam no seu e-mail e eu te aviso por aqui.",
            db.get_conversa(a["cid"]).get("service_id"))
        total = " + ".join(f"{honorarios._brl(c['valor'])} em {asaas._fmt_data(c['venc'])}" for c in r["cobrancas"])
        await agent._avisar_advogado(ctx, "Cobrança lançada no Asaas", f"{a['nome']}: {total}.")
    except Exception as e:
        log.exception("Falha ao lançar a cobrança no Asaas (%s)", token)
        await agent._avisar_advogado(ctx, "FALHA ao lançar a cobrança no Asaas",
                                     f"{a['nome']}: lance a mão no Asaas. Motivo: {str(e)[:200]}")


# ------------------------------------------------------------------ página
_CSS = """body{font-family:system-ui,-apple-system,sans-serif;background:#f6f7f9;color:#1c2430;margin:0}
main{max-width:560px;margin:0 auto;padding:16px}h1{font-size:20px;margin:8px 0 4px}p{line-height:1.45}
.card{background:#fff;border:1px solid #e2e6ea;border-radius:12px;padding:16px;margin:12px 0}
label{display:block;font-size:13px;color:#566273;margin:10px 0 4px}
input,select{width:100%;box-sizing:border-box;font-size:16px;padding:10px;border:1px solid #cfd6dd;border-radius:8px}
button{width:100%;font-size:17px;padding:14px;border:0;border-radius:10px;margin-top:14px;cursor:pointer}
.ok{background:#1f7a4d;color:#fff}.nao{background:#fff;color:#9b1c1c;border:1px solid #e5b8b8}
.erro{background:#fdecec;border:1px solid #f3c0c0;color:#8a1c1c;border-radius:8px;padding:10px;margin:10px 0}
.dica{font-size:13px;color:#666;margin:6px 0 10px}
.caso{width:100%;border-collapse:collapse;font-size:15px}.caso td{padding:5px 0;border-bottom:1px solid #eef0f2}
.caso td:first-child{color:#566273;width:38%}
.linha{display:flex;gap:10px}.linha>div{flex:1}"""


def _pagina(titulo: str, corpo: str) -> str:
    return (f"<!doctype html><html lang='pt-br'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><meta name='robots' content='noindex'>"
            f"<title>{html.escape(titulo)}</title><style>{_CSS}</style></head><body><main>{corpo}</main></body></html>")


def pagina_aviso(titulo: str, texto: str) -> str:
    return _pagina(titulo, f"<h1>{html.escape(titulo)}</h1><div class='card'><p>{html.escape(texto)}</p></div>")


def pagina_aprovacao(token: str, f: dict | None = None, erros: list[str] | None = None) -> str:
    a = _carregar(token)
    if not a or time.time() - a["criado"] > VALIDADE:
        return pagina_aviso("Link expirado", "Este link de aprovação não existe mais. Envie o contrato manualmente.")
    if a["status"] in ("enviado", "assinado", "enviado_manual"):
        return pagina_aviso("Já enviado", f"O contrato de {a.get('nome', 'cliente')} já foi enviado para assinatura.")
    if a["status"] == "nao_aprovado":
        return pagina_aviso("Não aprovado", "Você marcou este contrato como não aprovado. Nada foi enviado.")
    if a["status"] == "substituido":
        return pagina_aviso("Link substituído", "Chegou um link mais novo para este cliente no seu WhatsApp. "
                                                "Use o mais recente.")
    hon = db.get_lead(a["cid"]).get("honorarios")
    f = f or valores_iniciais(a["cid"])
    p = honorarios.plano(_brl_para_float(f.get("valor_divida") or ""), hon)
    max_parc = p["parcelas"]
    e = (lambda k: html.escape(str(f.get(k) or ""), quote=True))
    campos = "".join(f"<label for='{k}'>{html.escape(r)}</label><input id='{k}' name='{k}' value='{e(k)}'>"
                     for k, r in CAMPOS)
    campos_rep = "".join(f"<label for='rep_{k}'>{html.escape(r)} do representante</label>"
                         f"<input id='rep_{k}' name='rep_{k}' value='{e('rep_' + k)}'>" for k, r in CAMPOS_REP)
    tipos_rep = "".join(f"<option value='{k}'{' selected' if (f.get('rep_tipo') or '') == k else ''}>"
                        f"{html.escape(v)}</option>" for k, v in TIPOS_REP.items())
    sel = (lambda v: " selected" if f.get("forma_pagamento") == v else "")
    tipos = "".join(f"<option value='{k}'{' selected' if f.get('tipo_servico') == k else ''}>"
                    f"{html.escape(v[0].upper() + v[1:])}</option>" for k, v in documentos.TIPOS.items())
    outro = f.get("tipo_servico") == documentos.OUTRO
    campos_sv = "".join(f"<label for='servico_{k}'>{html.escape(r)}</label>"
                        f"<input id='servico_{k}' name='servico_{k}' value='{e('servico_' + k)}'>"
                        for k, r in CAMPOS_SERVICO)
    jud = (lambda v: " selected" if (f.get("servico_judicial") or "sim") == v else "")
    bloco_outro = (f"<div id='outro' style='display:{'block' if outro else 'none'}'>{campos_sv}"
                   f"<label for='servico_judicial'>Tem processo?</label><select id='servico_judicial' "
                   f"name='servico_judicial'><option value='sim'{jud('sim')}>Sim, ação na Justiça</option>"
                   f"<option value='nao'{jud('nao')}>Não, só extrajudicial</option></select>"
                   "<p class='dica'>O contrato e a procuração saem com este texto. Dívida atual e parte contrária "
                   "ficam opcionais.</p></div>")
    erro = "".join(f"<div class='erro'>{html.escape(x)}</div>" for x in erros or [])
    sem_zap = "" if zapsign.configurado() else \
        "<div class='erro'>ZapSign ainda não configurado (ZAPSIGN_API_TOKEN no Railway).</div>"
    parcelas_campo = (f"<div><label>Parcelado</label><p class='dica'>{p['entrada_pct']:g}% de entrada + "
                      f"{max_parc} parcelas</p><input type='hidden' name='parcelas' value='{max_parc}'></div>"
                      if p["entrada_pct"] else
                      f"<div><label for='parcelas'>Parcelas (até {max_parc})</label><input id='parcelas' "
                      f"name='parcelas' inputmode='numeric' value='{e('parcelas')}'></div>")
    corpo = f"""<h1>Aprovar contrato</h1>
<p>Confira os dados. Ao aprovar, o contrato e a procuração, com o mesmo texto das minutas que você recebeu,
vão para o ZapSign, a Dani manda o link de assinatura ao cliente e você recebe no WhatsApp o seu
link para assinar pelo escritório.</p>{sem_zap}{erro}
<form method='post' action='/aprovar/{html.escape(token)}'>
<div class='card'><label for='tipo_servico'>Tipo de serviço</label><select id='tipo_servico' name='tipo_servico'
onchange="document.getElementById('outro').style.display=this.value=='{documentos.OUTRO}'?'block':'none'">
{tipos}</select><p class='dica'>A procuração vai sempre: para o processo ou, na extrajudicial, para negociar com
a outra parte.</p>{bloco_outro}
<label for='numero_processo'>Nº do processo (só defesa em execução)</label>
<input id='numero_processo' name='numero_processo' value='{e('numero_processo')}'></div>
<div class='card'>{campos}</div>
<div class='card'><label for='rep_tipo'>Representante (quem assina pelo cliente)</label>
<select id='rep_tipo' name='rep_tipo'>{tipos_rep}</select>
<p class='dica'>Com representante, o contrato e a procuração saem no nome do cliente "representado(a) por" ele, e
quem assina no ZapSign é o representante. Do cliente, RG, estado civil, profissão e e-mail passam a ser
opcionais.</p>{campos_rep}
<label for='rep_documento'>Documento da representação (opcional)</label>
<input id='rep_documento' name='rep_documento' value='{e('rep_documento')}'
placeholder='ex.: termo de curatela, processo nº ...'></div>
<div class='card'><p class='dica'>Honorário inicial {html.escape(honorarios.texto_inicial(p))}; êxito de
{p['exito_pct']:g}% {'(valores que você validou para este caso)' if hon else
 '(padrão pela faixa da dívida; se mudar a dívida acima, o valor acompanha a faixa)'}.</p>
<div class='linha'><div><label for='forma_pagamento'>Honorário inicial</label>
<select id='forma_pagamento' name='forma_pagamento'><option value='parcelado'{sel('parcelado')}>Parcelado</option>
<option value='avista'{sel('avista')}>À vista</option>
<option value='cartao'{sel('cartao')}>PIX à vista ou parcelado no cartão</option></select></div>
{parcelas_campo}</div>
<label for='como_pagar'>Como pagar (vai no contrato)</label>
<input id='como_pagar' name='como_pagar' value='{e('como_pagar')}'
placeholder='ex.: PIX na chave CNPJ do escritório; boleto; link do cartão em até 3x'>
<p class='dica'>Fica em aberto até você (ou a equipe) definir a forma de pagamento deste cliente.</p>
<label for='vencimento'>Vencimento {'da entrada (ou à vista)' if p['entrada_pct'] else 'da 1ª parcela'}</label>
<input id='vencimento' name='vencimento' type='date' value='{e('vencimento')}'></div>
<button class='ok' type='submit'>Aprovar e enviar para assinatura</button></form>
<form method='post' action='/aprovar/{html.escape(token)}/nao'>
<button class='nao' type='submit'>Não aprovar (vou cuidar manualmente)</button></form>"""
    return _pagina("Aprovar contrato", corpo)
