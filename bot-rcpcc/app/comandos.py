"""Ordens do advogado para a Dani, pelo WhatsApp do escritório.

O advogado escreve do número configurado em ADVOGADO_WHATSAPP para o número do escritório, começando com "Dani":
    "Dani, manda o contrato para o João Silva, 12 98888-7777, revisional contra o Pan, dívida de 28 mil."
Pode ser por texto, áudio (com a transcrição ligada) ou com fotos/PDF dos documentos do cliente.

Fluxo do contrato de um cliente que o advogado fechou por fora (no particular):
1. A Dani entende a ordem e chama `preparar_contrato`.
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
import time
import unicodedata

from . import assinatura, db, digisac, documentos, honorarios, zapsign
from .validacao import _padrao_txt
from .config import settings

log = logging.getLogger("comandos")

SESSAO = 30 * 60   # depois de uma ordem, as próximas mensagens do advogado em 30 min continuam a conversa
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


def _sessao() -> dict:
    s = json.loads(db.kv_get("admin_sessao") or "{}")
    return s if s.get("ate", 0) > time.time() else {}


def _telefone(t: str | None) -> str | None:
    d = re.sub(r"\D", "", t or "")
    if len(d) in (10, 11):
        d = "55" + d
    return d if len(d) in (12, 13) and d.startswith("55") else None


def _divida_txt(v) -> str:
    return honorarios._brl(float(v)) if v else "não informada"


# ------------------------------------------------------------------ ferramenta
def _n(t: str, d: str, **x) -> dict:
    return {"type": [t, "null"], "description": d, **x}


TOOLS = [{
    "name": "preparar_contrato",
    "description": "Prepara o contrato de honorários de um cliente que o advogado já fechou e manda para assinatura "
                   "pelo ZapSign, com a Dani falando com o cliente pelo WhatsApp do escritório. Use null no que "
                   "não souber; nunca invente.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["telefone", "nome"], "properties": {
        "telefone": {"type": "string", "description": "WhatsApp do cliente com DDD"},
        "nome": {"type": "string", "description": "Nome do cliente (completo, se souber)"},
        "tipo_servico": _n("string", "revisional: processar o banco; defesa_execucao: o banco já executa o cliente; "
                           "extrajudicial: só negociação, sem processo. Se o advogado não disser: revisional.",
                           enum=["revisional", "defesa_execucao", "extrajudicial", None]),
        "banco": _n("string", "Banco ou financeira (parte contrária)"),
        "valor_divida": _n("number", "Dívida atual em reais"),
        "numero_processo": _n("string", "Nº do processo (defesa em execução)"),
        "honorario_inicial": _n("number", "Honorário inicial combinado, em reais (só se ele disser)"),
        "entrada_pct": _n("integer", "% de entrada do parcelado, se ele disser"),
        "honorario_parcelas": _n("integer", "Nº de parcelas depois da entrada, se ele disser"),
        "exito_pct": _n("integer", "% de êxito sobre a economia, se ele disser"),
        "forma_pagamento": _n("string", "Como o cliente vai pagar o honorário inicial (à vista ou parcelado com "
                              "entrada), se o advogado disse", enum=["avista", "parcelado", None]),
        "cpf": _n("string", ""), "rg": _n("string", ""), "estado_civil": _n("string", ""),
        "profissao": _n("string", ""), "endereco_com_cep": _n("string", ""), "email": _n("string", ""),
        "nacionalidade": _n("string", ""),
        "eu_preencho": {"type": "boolean", "description": "true se o advogado disse que ele mesmo completa os dados "
                                                          "(a Dani não pede dados ao cliente)"},
    }},
}]


def _system() -> str:
    s = settings()
    return f"""Você é {s.nome_assistente}, assistente virtual do {s.nome_escritorio}, falando com o advogado \
{s.nome_tratamento_advogado} (o seu chefe) pelo WhatsApp do escritório. Ele te dá ordens.
Hoje você sabe fazer uma coisa: preparar o contrato de honorários de um cliente que ele fechou e mandar para \
assinatura (ferramenta preparar_contrato). Mensagens marcadas como "do lead" são dele; fotos e PDFs que ele mandar \
são documentos do cliente (RG, CNH, comprovante de endereço): leia os dados deles.
Regras:
- Use só o que ele escreveu ou o que está nos documentos. Nunca invente dado.
- Mínimo: telefone (WhatsApp com DDD) e nome do cliente. Se faltar, pergunte só isso.
- Tipo de serviço: revisional (processar o banco), defesa_execucao (o banco já cobra na Justiça), extrajudicial \
(só negociação). Se ele não disser, use revisional e avise na resposta.
- Honorários: se ele disser valores, passe. Sem valores, vale o padrão pela faixa da dívida \
({_padrao_txt()}; parcelado com {s.honorarios_entrada_pct:g}% de entrada + {s.honorarios_parcelas} parcelas; \
êxito de {s.honorarios_exito_pct:g}%). Dívida acima de {honorarios._brl(s.limite_fechamento_whatsapp)} sem honorário \
informado: pergunte o inicial (e, se quiser, entrada, parcelas e % de êxito) antes de chamar a ferramenta.
- Não peça confirmação antes de chamar a ferramenta: ele já mandou fazer, e a página de aprovação é a conferência \
final.
- Responda curto, em português, sem enrolação: o que você fez e o que acontece em seguida.
- Pedido que não seja contrato: diga que por enquanto você só prepara e envia contrato para assinatura."""


async def _preparar(a: dict) -> dict:
    s = settings()
    numero = _telefone(a.get("telefone"))
    if not numero:
        return {"ok": False, "erro": "Telefone inválido. Peça o WhatsApp do cliente com DDD."}
    if _telefone(s.advogado_whatsapp) == numero:
        return {"ok": False, "erro": "Esse é o número do próprio advogado. Peça o número do cliente."}
    if not zapsign.configurado():
        return {"ok": False, "erro": "ZapSign não configurado (falta ZAPSIGN_API_TOKEN no Railway)."}
    divida = a.get("valor_divida")
    hon = None
    if a.get("honorario_inicial"):
        hon = {"fixo": float(a["honorario_inicial"]),
               "entrada_pct": int(a["entrada_pct"]) if a.get("entrada_pct") is not None
               else int(s.honorarios_entrada_pct),
               "parcelas": int(a.get("honorario_parcelas") or s.honorarios_parcelas),
               "exito_pct": int(a["exito_pct"]) if a.get("exito_pct") is not None else int(s.honorarios_exito_pct),
               "validado_em": time.time()}
    elif divida and honorarios.acima_do_limite(divida):
        return {"ok": False, "erro": f"Dívida de {_divida_txt(divida)}, acima do padrão: pergunte o honorário inicial, "
                                     "em até quantas vezes e o % de êxito."}
    tipo = a.get("tipo_servico") or "revisional"
    c = {k: a[k] for k in (*CAMPOS_CONTRATANTE, "nacionalidade") if k != "nome_completo" and a.get(k)}
    c["nome_completo"] = a["nome"]
    if c.get("cpf") and not honorarios.cpf_valido(c["cpf"]):
        c.pop("cpf")
    if divida:
        c["valor_divida"] = divida
    if a.get("forma_pagamento"):
        c["forma_pagamento"] = a["forma_pagamento"]
        c["parcelas"] = (honorarios.plano(divida, hon)["parcelas"] if a["forma_pagamento"] == "parcelado"
                         else None)
    faltam = [r for k, r in CAMPOS_CONTRATANTE.items() if not c.get(k)]
    if len(a["nome"].split()) < 2:
        faltam.insert(0, "nome completo")
    pedir_ao_cliente = bool(faltam) and not a.get("eu_preencho")

    primeiro = a["nome"].split(" ")[0].title()
    abertura = (f"Oi, {primeiro}! Aqui é a {s.nome_assistente}, assistente virtual do {s.nome_escritorio}. "
                f"O {s.nome_tratamento_advogado} me pediu para preparar o seu contrato de honorários.")
    if pedir_ao_cliente:
        abertura += ("\n\nPara isso, preciso destes dados:\n" + "\n".join(f"- {x}" for x in faltam)
                     + "\n\nPode me mandar por aqui mesmo (se preferir, uma foto do RG ou da CNH e do comprovante de "
                       "endereço também serve).")
    else:
        abertura += " Assim que ficar pronto, te mando aqui o link para assinar pelo celular."
    try:
        r = await digisac.enviar_texto_numero(numero, abertura)
    except Exception as e:
        log.exception("Falha ao escrever para o cliente %s", numero)
        return {"ok": False, "erro": f"O WhatsApp do escritório não conseguiu mandar mensagem para {numero} ({e}). "
                                     "Se a conta for da API oficial do WhatsApp, o cliente precisa mandar um 'oi' "
                                     "para o número do escritório antes; depois é só me pedir de novo."[:500]}
    cid = (r or {}).get("contactId")
    if not cid:
        return {"ok": False, "erro": "Mandei a mensagem, mas o Digisac não devolveu o contato. Peça para tentar de "
                                     "novo em alguns minutos."}

    db.get_conversa(cid)
    lead = db.get_lead(cid)
    lead.update(nome=lead.get("nome") or a["nome"], tipo_servico=tipo, fechado_pelo_advogado=time.time(),
                contratante={**(lead.get("contratante") or {}), **c}, _origem_informada="fechado pelo advogado")
    for k_lead, k_arg in (("banco", "banco"), ("valor_divida_atual", "valor_divida"),
                          ("numero_processo", "numero_processo")):
        if a.get(k_arg):
            lead[k_lead] = a[k_arg]
    if hon:
        lead["honorarios"] = hon
    lead["proposta"] = honorarios.calcular(float(divida or 0), hon)
    lead["_nota_advogado"] = {"abertura": abertura, "informada": False} if pedir_ao_cliente else None
    db.salvar_lead(cid, lead, lead.get("_score"), "fechado" if not pedir_ao_cliente else "quente")
    db.salvar_conversa(cid, fluxo="rcpcc", origem="fechado pelo advogado", service_id=s.digisac_service_id,
                       status="coleta_dados" if pedir_ao_cliente else "fechado", pausado_ate=0,
                       ultimo_contato=time.time(), followups=0, followup_em=0)
    resumo = {"cliente": a["nome"], "telefone": numero, "tipo_servico": documentos.SERVICOS[tipo],
              "honorarios": (lead["proposta"].get("inicial") or {}).get("valor_fmt"), "faltam": faltam}
    if pedir_ao_cliente:
        log.info("Contrato de %s: Dani pede os dados ao cliente (%s)", cid, ", ".join(faltam))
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


# ------------------------------------------------------------------ conversa com o advogado
def _guardar(messages: list[dict], maximo: int = 30) -> list[dict]:
    """Histórico da sessão: sem imagens/PDFs (pesados), no máximo `maximo` mensagens, sempre começando numa mensagem
    do advogado e terminando numa resposta da Dani (senão a API recusa)."""
    leve = []
    for m in messages:
        if isinstance(m.get("content"), list):
            m = {**m, "content": [b for b in m["content"] if b.get("type") not in ("image", "document")]
                 or [{"type": "text", "text": "[anexo]"}]}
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
    sessao = _sessao()
    if not sessao and not chamou_a_dani(conteudo):
        trecho = " ".join(b.get("text", "") for b in conteudo if b.get("type") == "text")[-120:]
        log.info("Mensagem do advogado sem chamar a Dani; ignorada: %s", trecho)
        return None
    messages = (sessao.get("hist") or []) + [{"role": "user", "content": conteudo}]
    texto = ""
    for _ in range(5):
        resp = await agent.client().beta.messages.create(
            model=s.claude_model, max_tokens=4000, system=_system(), tools=TOOLS, messages=messages,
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
            try:
                out = await _preparar(u.input) if u.name == "preparar_contrato" else {"erro": "ferramenta desconhecida"}
            except Exception as e:
                log.exception("Falha em %s", u.name)
                out = {"ok": False, "erro": f"falha técnica: {e}"[:300]}
            resultados.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out, ensure_ascii=False)})
        messages.append({"role": "user", "content": resultados})
    db.kv_set("admin_sessao", json.dumps({"ate": time.time() + SESSAO, "hist": _guardar(agent._sem_thinking(messages))},
                                         ensure_ascii=False))
    if texto:
        await digisac.enviar_texto(cid, texto, service_id)
    return texto


def nota_para_dani(lead: dict) -> str | None:
    """Aviso, uma vez, na primeira resposta do cliente que o advogado fechou por fora."""
    n = lead.get("_nota_advogado")
    if not n or n.get("informada"):
        return None
    c = lead.get("contratante") or {}
    conhecidos = {r: c[k] for k, r in CAMPOS_CONTRATANTE.items() if c.get(k)}
    hon = lead.get("proposta") or {}
    ini, ex = hon.get("inicial") or {}, hon.get("exito") or {}
    tipo = documentos.tipo_servico(lead)
    pag = ("forma de pagamento já definida: " + ("parcelado (entrada + parcelas)" if c.get("forma_pagamento") ==
           "parcelado" else "à vista")) if c.get("forma_pagamento") else \
        f"pergunte se prefere pagar à vista ou parcelado ({ini.get('texto')})"
    return ("[sistema: este contato JÁ FECHOU com o advogado, que pediu para você preparar o contrato. Você já "
            f"enviou a ele: \"{n['abertura']}\". Dados já conhecidos: {json.dumps(conhecidos, ensure_ascii=False)}. "
            f"Banco: {lead.get('banco') or 'pergunte'}; dívida: {_divida_txt(lead.get('valor_divida_atual'))}; tipo "
            f"de serviço: {tipo}; honorário inicial {ini.get('texto')} e êxito de {ex.get('pct_sobre_economia')}% "
            f"da economia; {pag}. NÃO faça triagem, qualificação, análise nem proposta. Só colete o que falta (leia "
            "fotos de documentos se ele mandar) e chame registrar_fechamento com esse tipo_servico. Dúvida sobre o "
            "caso ou sobre os honorários: diga que o advogado responde e chame transferir_humano.]")


def marcar_nota_informada(cid: str) -> None:
    lead = db.get_lead(cid)
    if lead.get("_nota_advogado"):
        lead["_nota_advogado"]["informada"] = True
        db.salvar_lead(cid, lead, lead.get("_score"), lead.get("_classificacao"))
