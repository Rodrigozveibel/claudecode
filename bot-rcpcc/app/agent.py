"""Cérebro do robô: Claude + ferramentas de triagem, cálculo, agenda e transferência."""
from __future__ import annotations

import json
import re
import time
import logging
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic

from . import (agenda, assinatura, audio, bacen, clientes, db, digisac, documentos, honorarios, materiais, processos,
               validacao, zapsign)
from .config import settings
from .prompts import system_prompt
from .score import pontuar

log = logging.getLogger("agent")
_client: anthropic.AsyncAnthropic | None = None


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=settings().anthropic_api_key or None, max_retries=4)
    return _client


def _nullable(t: str, desc: str, **extra) -> dict:
    return {"type": [t, "null"], "description": desc, **extra}


LEAD_FIELDS = {
    "nome": _nullable("string", "Nome do lead"),
    "cidade_uf": _nullable("string", "Cidade/UF"),
    "banco": _nullable("string", "Banco/financeira"),
    # o modo strict da API não aceita enum com tipo ["string","null"]: "nao_informada" faz o papel do null
    "modalidade": {"type": "string", "description": "Modalidade (nao_informada se ainda não souber). Várias dívidas: "
                   "a de maior valor. Confissão de dívida, renegociação ou refinanciamento feito com o banco "
                   "(juntou cheque especial, cartão e empréstimo): pessoal_nao_consignado",
                   "enum": [*bacen.SERIES.keys(), "outro", "nao_informada"]},
    "mes_contratacao": _nullable("string", "MM/AAAA"),
    "ano_contrato": _nullable("integer", "Ano do contrato"),
    "valor_financiado": _nullable("number", "Valor liberado/financiado em R$"),
    "parcela": _nullable("number", "Valor da parcela em R$"),
    "n_parcelas": _nullable("integer", "Total de parcelas"),
    "parcelas_pagas": _nullable("integer", "Parcelas já pagas"),
    "parcelas_restantes": _nullable("integer", "Parcelas a vencer"),
    "taxa_mensal_contrato": _nullable("number", "Taxa mensal % do contrato, se conhecida"),
    "em_dia": _nullable("boolean", "Está em dia com as parcelas"),
    "risco_busca_apreensao": _nullable("boolean", "Veículo atrasado com notificação/ação de busca e apreensão"),
    "tem_contrato_em_maos": _nullable("boolean", "Já tem/enviou o contrato"),
    "consegue_obter_contrato": _nullable("boolean", "Consegue obter o contrato"),
    "tem_seguro_ou_tarifas": _nullable("boolean", "Seguro prestamista/tarifas embutidos"),
    "decisor": _nullable("boolean", "Quem conversa é o titular do contrato"),
    "ja_tem_advogado_ou_acao": _nullable("boolean", "Já tem advogado ou ação sobre o contrato"),
    "quitado_ha_mais_de_10_anos": _nullable("boolean", "Contrato quitado há mais de 10 anos"),
    "superendividado": _nullable("boolean", "Várias dívidas comprometendo o mínimo existencial"),
    "tipos_contrato": _nullable("string", "Tipos de contrato com dívida (cartão, pessoal, veículo...)"),
    "valor_divida_atual": _nullable("number", "Valor total da dívida acumulada hoje em R$"),
    "inadimplente_desde": _nullable("string", "Desde quando está inadimplente (MM/AAAA ou texto)"),
    "cobranca_administrativa": _nullable("boolean", "Já recebeu cobrança administrativa"),
    "cobranca_judicial": _nullable("boolean", "Já recebeu cobrança/ação judicial"),
    "cartoes_bloqueados": _nullable("boolean", "Cartões de crédito/débito bloqueados pelo banco"),
    "motivo_inadimplencia": _nullable("string", "O que impediu de pagar (desemprego, doença...) - vai para a ação"),
    "tipo_servico": _nullable("string", "revisional: o lead quer processar o banco; defesa_execucao: o banco já "
                                        "cobra na Justiça (execução, citação, penhora); extrajudicial: só negociação, "
                                        "sem processo", enum=["revisional", "defesa_execucao", "extrajudicial"]),
    "numero_processo": _nullable("string", "Nº do processo, se o banco já processou o lead"),
    "numero_contrato": _nullable("string", "Nº do contrato bancário, se aparecer no documento"),
    "observacoes": _nullable("string", "Resumo livre do caso"),
}


def _strict(name: str, desc: str, props: dict) -> dict:
    return {
        "name": name, "description": desc, "strict": True,
        "input_schema": {"type": "object", "properties": props, "required": list(props),
                         "additionalProperties": False},
    }


def _livre(name: str, desc: str, props: dict) -> dict:
    """Ferramenta sem modo strict: a API limita a 16 os campos anuláveis em ferramentas strict.
    Campos anuláveis viram opcionais (o que vier ausente é tratado como null em executar_tool)."""
    simples, obrig = {}, []
    for k, v in props.items():
        v = dict(v)
        if isinstance(v.get("type"), list):
            v["type"] = [t for t in v["type"] if t != "null"][0]
        else:
            obrig.append(k)
        simples[k] = v
    return {"name": name, "description": desc,
            "input_schema": {"type": "object", "properties": simples, "required": obrig}}


TOOLS = [
    _strict("analisar_taxa",
            "Compara a taxa do contrato com a média do BACEN da modalidade no mês da contratação. "
            "Se não souber a taxa, passe valor_financiado+parcela+n_parcelas e ela é calculada.",
            {
                "modalidade": {"type": "string", "enum": list(bacen.SERIES)},
                "mes_contratacao": {"type": "string", "description": "MM/AAAA"},
                "taxa_mensal_contrato": _nullable("number", "% ao mês"),
                "valor_financiado": _nullable("number", "R$"),
                "parcela": _nullable("number", "R$"),
                "n_parcelas": _nullable("integer", "total de parcelas"),
            }),
    _livre("registrar_lead",
            "Salva a ficha do lead com TODOS os dados conhecidos até agora (omita o que não souber) e "
            "devolve score, classificação (quente/morno/frio/desqualificado) e motivos.",
            LEAD_FIELDS),
    _strict("consultar_horarios", "Lista horários livres na agenda do advogado.", {}),
    _strict("agendar_reuniao",
            "Marca a reunião com o advogado. Só para leads quente/morno que aceitaram.",
            {
                "inicio_iso": _nullable("string", "Horário escolhido, exatamente como veio de consultar_horarios"),
                "preferencia": _nullable("string", "Se não houver agenda automática: dia/turno preferido"),
                "resumo_caso": {"type": "string", "description": "Resumo objetivo do caso para o advogado"},
                "email": _nullable("string", "E-mail do lead, se ele informou"),
            }),
    _strict("calcular_honorarios",
            "Calcula a proposta de honorários a partir da dívida total. Use SÓ na etapa de oferta. Se a dívida "
            "passar do limite, devolve transferir_para_advogado=true e não traz valores.",
            {"valor_divida": {"type": "number", "description": "Dívida total atual em R$"}}),
    _strict("enviar_material",
            "Envia ao lead um material do escritório: decisao (decisão judicial semelhante, anonimizada), "
            "depoimentos, apresentacao (material do escritório) ou checklist (documentos para a ação).",
            {"tipo": {"type": "string", "enum": ["decisao", "depoimentos", "apresentacao", "checklist"]},
             "legenda": _nullable("string", "Texto curto que acompanha o arquivo")}),
    _livre("registrar_fechamento",
            "Lead aceitou a proposta: salva os dados do contratante e passa para a equipe emitir contrato, "
            "procuração e cobrança. Chame quando tiver todos os dados (null no que faltar, e peça o resto).",
            {
                "nome_completo": {"type": "string"},
                "nacionalidade": _nullable("string", "Padrão: brasileiro(a)"),
                "banco": _nullable("string", "Banco/financeira contra quem será a ação"),
                "profissao": _nullable("string", ""),
                "estado_civil": _nullable("string", ""),
                "rg": _nullable("string", ""),
                "cpf": {"type": "string"},
                "endereco_com_cep": _nullable("string", ""),
                "email": _nullable("string", ""),
                "telefone": _nullable("string", ""),
                "valor_divida": _nullable("number", ""),
                "forma_pagamento": {"type": "string", "enum": ["avista", "parcelado", "cartao"],
                                    "description": "parcelado = entrada + parcelas, como em calcular_honorarios; "
                                                   "cartao = PIX à vista ou parcelado no cartão, SÓ quando o "
                                                   "advogado combinou assim"},
                "parcelas": _nullable("integer", "Nº de parcelas depois da entrada, se parcelado (o de "
                                                 "calcular_honorarios)"),
                "documentos_recebidos": {"type": "boolean", "description": "Já mandou os documentos do checklist"},
                "tipo_servico": {"type": "string", "enum": ["revisional", "defesa_execucao", "extrajudicial"],
                                 "description": "revisional: vamos processar o banco (contrato + procuração + "
                                                "laudo); defesa_execucao: o banco já executa o cliente na Justiça "
                                                "(contrato + procuração + laudo); extrajudicial: só negociação, sem "
                                                "processo (contrato + procuração para negociar)"},
                "numero_processo": _nullable("string", "Nº do processo de execução, se houver"),
                "representante": _nullable("object", (
                    "SÓ quando o titular da dívida não assina por si: interditado (curador), menor de idade (pai ou "
                    "mãe), tutelado (tutor) ou quem deu procuração (procurador). Os campos acima são do TITULAR (o "
                    "contrato sai no nome dele); aqui vão os dados de quem assina por ele."),
                    properties={
                        "tipo": {"type": "string", "enum": ["curador", "procurador", "pai_mae", "tutor"]},
                        "nome_completo": {"type": "string"}, "cpf": {"type": "string"}, "rg": {"type": "string"},
                        "estado_civil": {"type": "string"}, "profissao": {"type": "string"},
                        "endereco_com_cep": {"type": "string"}, "email": {"type": "string"},
                        "nacionalidade": {"type": "string"},
                        "documento": {"type": "string", "description": "Ex.: termo de curatela, processo nº ..."}},
                    required=["tipo"]),
            }),
    _strict("transferir_atendimento",
            "Transferência acolhedora para a equipe da área (depois de pegar nome e um resumo curto).",
            {"area": {"type": "string", "enum": ["atendimento", "cobranca", "imobiliario"],
                      "description": "cobranca: devedor ou cliente da cobrança; imobiliario: assunto imobiliário "
                                     "que não é triado; atendimento: todo o resto"},
             "resumo": {"type": "string", "description": "Nome da pessoa e uma ou duas frases sobre o caso"}}),
    _livre("registrar_caso",
           "Salva a ficha de um lead das áreas imobiliária ou de cobrança (credor) com o que já sabe. Chame a "
           "cada informação nova. potencial segue os critérios de 07_imobiliario.md / 08_cobranca.md.",
           {
               "area": {"type": "string", "enum": ["imobiliario", "cobranca"]},
               "tipo": {"type": "string", "description": "atraso_obra, distrato, cobranca_credor ou outro"},
               "potencial": {"type": "string", "enum": ["alto", "medio", "baixo"]},
               "resumo": {"type": "string", "description": "Resumo objetivo do caso para o advogado"},
               "nome": _nullable("string", "Nome do lead"),
               "parte_contraria": _nullable("string", "Construtora, loteadora ou devedor"),
               "valor_envolvido": _nullable("number", "Valor do imóvel, valor pago ou valor da dívida, em R$"),
               "datas": _nullable("string", "Datas importantes (contrato, entrega prevista, vencimento...)"),
               "documentos": _nullable("string", "Documentos que o lead tem ou enviou"),
           }),
    _livre("registrar_analise",
           "Depois de LER contrato, extrato, print, boleto, notificação ou outro documento do caso que o lead "
           "mandou: registre a análise. O sistema gera o parecer preliminar para o advogado e, quando a própria "
           "Dani conduz a venda (dívida bancária até o limite), manda ao lead a análise preliminar em PDF. No "
           "bancário, antes registre os números com registrar_lead e analisar_taxa. Só o que estiver ESCRITO no "
           "documento; nada de suposição.",
           {
               "documentos_analisados": {"type": "array", "items": {"type": "string"},
                                         "description": "Ex.: 'contrato de crédito pessoal (4 páginas)', "
                                                        "'print do app do banco'"},
               "legivel": {"type": "boolean", "description": "Os números estão nítidos o bastante para confiar?"},
               "achados": {"type": "array", "description": (
                   "Cobranças e cláusulas que podem ser questionadas, com o valor quando estiver escrito. Bancário: "
                   "seguro prestamista ou outro seguro, tarifa de cadastro/avaliação/registro, capitalização diária, "
                   "comissão de permanência, juros de mora acima de 1% a.m., multa acima de 2%, IOF financiado. "
                   "Imobiliário: prazo de entrega e tolerância, multa por atraso, retenção no distrato, correção. "
                   "Cobrança: título, vencimento, valor, assinaturas, garantias."),
                   "items": {"type": "object", "properties": {
                       "item": {"type": "string"}, "valor": {"type": ["number", "null"]},
                       "onde": {"type": "string", "description": "Cláusula ou página"},
                       "observacao_tecnica": {"type": "string", "description": "Para o advogado"}},
                       "required": ["item"]}},
               "pontos_de_atencao": {"type": "array", "items": {"type": "string"},
                                     "description": "Riscos: renegociação, contrato antigo, busca e apreensão, "
                                                    "atraso, documento incompleto..."},
               "teses_sugeridas": {"type": "array", "items": {"type": "string"}, "description": "Uso interno"},
               "documentos_faltantes": {"type": "array", "items": {"type": "string"}},
               "resumo_para_advogado": {"type": "string"},
           }),
    _strict("verificar_cliente",
            "Confere no cadastro do escritório se a pessoa (ou a empresa) já é cliente, pelo nome completo ou "
            "nome da empresa que ela informou. Use quando a pessoa disser que é cliente ou quando o sistema "
            "indicar que o nome parece com o de um cliente. Nunca conte à pessoa que existe um cadastro ou lista.",
            {"nome": {"type": "string", "description": "Nome completo da pessoa ou nome da empresa"}}),
    _livre("consultar_andamento",
            "Busca o andamento do caso de um CLIENTE do escritório: as notas de andamento que a equipe deixou no "
            "contato dele e as últimas movimentações públicas dos processos anotados (DataJud/CNJ). Use só "
            "quando um cliente pedir notícia do caso. Não recebe número de processo: só consulta o que a equipe "
            "anotou no contato desta conversa.",
            {}),
    _strict("transferir_humano",
            "Passa a conversa para a equipe humana e avisa o advogado.",
            {
                "categoria": {"type": "string", "enum": ["comercial", "urgente", "pedido_do_lead", "reclamacao_ou_cliente",
                                                       "outro_assunto_bancario"],
                              "description": "comercial = proposta/desconto/superendividamento/caso para o advogado; "
                                             "urgente = busca e apreensão, leilão, prazo; pedido_do_lead = pediu humano; "
                                             "reclamacao_ou_cliente = reclamação, cliente atual ou parceiro; "
                                             "outro_assunto_bancario = golpe/Pix, conta bloqueada, empréstimo não "
                                             "reconhecido (não é revisional)"},
                "motivo": {"type": "string"},
                "urgente": {"type": "boolean"},
                "resumo_caso": {"type": "string"},
            }),
    _strict("encerrar_atendimento",
            "Encerra o atendimento depois de se despedir: lead fora do escopo, ou que só consegue pagar o escritório "
            "quando o caso for resolvido (motivo 'só paga no final'). Se o lead aceitou receber conteúdos do "
            "escritório, informe o e-mail para a newsletter.",
            {"motivo": {"type": "string"}, "email_newsletter": _nullable("string", "")}),
]


@dataclass
class Contexto:
    contact_id: str
    telefone: str = ""
    nome: str = ""
    service_id: str | None = None
    status_novo: str | None = None
    eventos: list[str] = field(default_factory=list)


def _quem_continua(lead: dict, area: str | None = None) -> str:
    """Como a Dani apresenta quem assume a conversa. Nunca cita nome de advogado."""
    area = area or lead.get("area")
    if lead.get("_perfil") == "cliente":
        return "a nossa equipe"
    if area == "cobranca":
        return f"a {settings().responsavel_cobranca}, responsável pela nossa área de cobrança"
    if area == "imobiliario":
        return "um advogado da nossa área imobiliária"
    bancario = any(lead.get(k) for k in ("banco", "valor_divida_atual", "modalidade", "tipos_contrato"))
    if area == "bancario" or (area is None and bancario):
        return "um advogado da nossa área bancária"
    return "a nossa equipe"


def _instrucao_quem_continua(ctx: "Contexto", area: str | None = None) -> str:
    s = settings()
    quem = _quem_continua(db.get_lead(ctx.contact_id), area)
    return (f"Diga que {quem} vai continuar o atendimento aqui mesmo pelo WhatsApp. Não cite nome de advogado. "
            f"Fora do horário comercial (segunda a sexta, {s.horario_inicio}h às {s.horario_fim}h; veja "
            "[recebido em ...]), diga que o retorno é no próximo dia útil.")


def _analise_vai_ao_lead(ctx: "Contexto", lead: dict, args: dict) -> bool:
    """A própria Dani vende (bancário, dívida entre o mínimo e o limite) e o documento estava legível."""
    if not settings().enviar_analise_ao_lead or lead.get("_perfil") == "cliente" or not args.get("legivel"):
        return False
    bancario = db.get_conversa(ctx.contact_id).get("fluxo") == "rcpcc" or lead.get("area") in (None, "bancario")
    divida = _divida(ctx)
    return bool(bancario and divida and not honorarios.abaixo_do_minimo(divida)
                and (not honorarios.acima_do_limite(divida) or lead.get("honorarios")))


async def _registrar_analise(ctx: "Contexto", args: dict) -> str:
    s = settings()
    lead = db.get_lead(ctx.contact_id)
    lead["analise"] = {**args, "em": time.time()}
    db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
    nome = (lead.get("contratante") or {}).get("nome_completo") or lead.get("nome") or ctx.nome or "lead"
    tag = nome.split(" ")[0].lower()
    if s.advogado_whatsapp:
        try:
            pdf = documentos.render_pdf(documentos.parecer_interno(lead, args))
            documentos.salvar(ctx.contact_id, "parecer-preliminar", pdf)
            await digisac.enviar_arquivo_numero(s.advogado_whatsapp, pdf, "application/pdf",
                                                f"parecer-preliminar-{tag}.pdf",
                                                f"Parecer preliminar (uso interno) - {nome}")
        except Exception:
            log.exception("Falha ao gerar/enviar o parecer de %s", ctx.contact_id)
    if lead.get("area") in (None, "bancario"):
        await _enviar_documentos(ctx, fechamento=False)  # pré-laudo de juros, se houver números
    if _analise_vai_ao_lead(ctx, lead, args) and time.time() - lead.get("analise_lead_em", 0) > 300 \
            and (blocos := documentos.analise_para_lead(lead, args)):
        try:
            pdf = documentos.render_pdf(blocos)
            await digisac.enviar_arquivo(ctx.contact_id, pdf, "application/pdf", "analise-preliminar.pdf",
                                         ctx.service_id)
            lead = db.get_lead(ctx.contact_id)
            lead["analise_lead_em"] = time.time()
            db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
            return json.dumps({"ok": True, "enviado_ao_lead": True, "instrucao": (
                "O lead acabou de receber o PDF 'Análise preliminar do seu contrato'. Comente em 2 ou 3 frases "
                "curtas os pontos principais (só fatos do documento; nunca diga que é ilegal ou abusivo nem "
                "prometa resultado: 'pode ser questionado'). Em seguida vá para a proposta: geração de valor curta, "
                "calcular_honorarios e termine pedindo a decisão ('Vamos começar?').")}, ensure_ascii=False)
        except Exception:
            log.exception("Falha ao enviar a análise preliminar ao lead %s", ctx.contact_id)
    if not _divida(ctx) and args.get("legivel"):
        return json.dumps({"ok": True, "enviado_ao_lead": False, "instrucao": (
            "A análise foi para o advogado. Ainda falta o valor atual da dívida: pergunte agora (saldo devedor ou "
            "quanto falta pagar). Quando o lead responder, registre com registrar_lead e chame "
            "registrar_analise de novo, com os mesmos achados.")}, ensure_ascii=False)
    return json.dumps({"ok": True, "enviado_ao_lead": False, "instrucao": (
        "A análise foi para o advogado. Diga ao lead que recebeu os documentos e que eles vão ser analisados com "
        "cuidado; não mostre o parecer nem cite conclusões. Peça o que faltar (documentos_faltantes) e siga o "
        "fluxo (acima do limite: transferir_humano).")}, ensure_ascii=False)


async def _enviar_proposta(ctx: "Contexto", divida: float) -> bool:
    """Proposta de honorários em PDF (visual law) para o lead. No máximo uma por hora, nunca para cliente."""
    lead = db.get_lead(ctx.contact_id)
    if not settings().enviar_proposta_pdf or lead.get("_perfil") == "cliente" \
            or time.time() - lead.get("proposta_pdf_em", 0) < 3600:
        return False
    try:
        pdf = documentos.render_pdf(documentos.proposta(lead, divida))
        documentos.salvar(ctx.contact_id, "proposta", pdf)
        nome = (lead.get("contratante") or {}).get("nome_completo") or lead.get("nome") or ctx.nome or "cliente"
        await digisac.enviar_arquivo(ctx.contact_id, pdf, "application/pdf",
                                     f"proposta-{nome.split(' ')[0].lower()}.pdf", ctx.service_id)
    except Exception:
        log.exception("Falha ao enviar a proposta em PDF para %s", ctx.contact_id)
        return False
    lead = db.get_lead(ctx.contact_id)
    lead["proposta_pdf_em"] = time.time()
    db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
    return True


async def _avisar_advogado(ctx: Contexto, titulo: str, corpo: str) -> None:
    s = settings()
    lead = db.get_lead(ctx.contact_id)
    cliente = lead.get("_perfil") == "cliente"
    texto = (f"*{titulo}*\n{corpo}\n\n{'Cliente/parceiro' if cliente else 'Lead'}: "
             f"{lead.get('nome') or ctx.nome or '-'} | {ctx.telefone or ctx.contact_id}")
    if lead.get("cliente_cadastro"):
        texto += f"\nNo cadastro de clientes: {lead['cliente_cadastro']}"
    if lead.get("_score") is not None or lead.get("_classificacao"):
        texto += (f"\nScore: {lead.get('_score')} ({lead.get('_classificacao')})\n"
                  f"Motivos: {', '.join(lead.get('_motivos', []))}")
    destinos = [s.advogado_whatsapp] if s.advogado_whatsapp else []
    if lead.get("area") == "cobranca" or "pagamento" in titulo.lower() or "cobrança" in titulo.lower():
        # assunto de cobrança e pagamento: a equipe (Regiane) também fica sabendo
        from . import comandos
        destinos += [n for n in comandos.numeros_equipe() if n and n not in destinos]
    for numero in destinos:
        try:
            await digisac.enviar_texto_numero(numero, texto)
        except Exception:
            log.exception("Falha ao avisar %s", "advogado" if numero == s.advogado_whatsapp else "equipe")


def _divida(ctx: Contexto, *valores) -> float:
    """Maior valor conhecido do caso (dívida atual, valor financiado ou o informado na chamada)."""
    lead = db.get_lead(ctx.contact_id)
    return max([float(v or 0) for v in valores] +
               [float(lead.get("valor_divida_atual") or 0), float(lead.get("valor_financiado") or 0)])


def fora_do_escopo(lead: dict) -> float:
    """Dívida bancária já informada e abaixo do mínimo, num lead que o advogado não pegou para si: o caso está fora
    do escopo e a conversa acaba. Devolve o valor da dívida (0 se não é o caso)."""
    if (lead.get("_perfil") in ("cliente", "parceiro") or lead.get("fechado_pelo_advogado") or lead.get("honorarios")
            or lead.get("area") not in (None, "bancario")):
        return 0
    divida = max(float(lead.get("valor_divida_atual") or 0), float(lead.get("valor_financiado") or 0))
    return divida if honorarios.abaixo_do_minimo(divida) else 0


def descartado(lead: dict) -> bool:
    """Lead dispensado: a Dani já disse que o caso está fora do escopo (ou chamou encerrar_atendimento), ou a
    dívida informada está abaixo do mínimo. Não recebe lembretes nem repescagem."""
    if lead.get("_perfil") in ("cliente", "parceiro") or lead.get("fechado_pelo_advogado"):
        return False
    return bool(lead.get("_descartado") or fora_do_escopo(lead))


def nota_descartado(lead: dict) -> str | None:
    """Lead já descartado (fora do escopo) que voltou a escrever: a Dani reconhece e não retoma o funil."""
    if not descartado(lead):
        return None
    divida = fora_do_escopo(lead)
    avisado = (lead.get("_fora_do_escopo") or {}).get("avisado") or lead.get("_descartado")
    inicio = ("ele JÁ RECEBEU a mensagem de fora do escopo" if avisado else
              "se ele ainda não recebeu a mensagem de fora do escopo, dê agora")
    motivo = (f"A dívida que ele informou ({honorarios._brl(divida)}) está abaixo do mínimo" if divida else
              "O caso dele já foi dispensado por estar fora do que o escritório faz")
    return (f"[sistema: LEAD DESCARTADO. {motivo}: "
            f"o caso está fora do escopo e {inicio}. NÃO retome a qualificação, NÃO pergunte de novo o valor da "
            "dívida nem dados do contrato, NÃO faça proposta, NÃO agende. Responda com educação e de forma curta só "
            "o que ele perguntou (por exemplo, o que o escritório faz), sem citar o valor mínimo, despeça-se e chame "
            "`encerrar_atendimento` (com o e-mail, se ele mandar para receber os conteúdos). Só saia disso se ele "
            "disser que a dívida total é bem maior (chame `registrar_lead` com o novo total) ou se pedir para falar "
            "com uma pessoa ou reclamar (`transferir_humano` categoria pedido_do_lead).]")


def _barrar_minimo(divida: float) -> str | None:
    s = settings()
    minimo = f"R$ {s.valor_minimo_caso:,.0f}".replace(",", ".")
    if not divida:
        return json.dumps({"ok": False, "erro": "Valor da dívida ainda desconhecido. Pergunte o valor total da dívida "
                           "antes de avançar."})
    if honorarios.abaixo_do_minimo(divida):
        return json.dumps({"ok": False, "abaixo_do_minimo": True,
                           "erro": f"Caso abaixo do mínimo de {minimo}: NÃO encaminhe, NÃO faça proposta, NÃO agende. "
                                   "Use a mensagem de fora do escopo (sem citar o valor mínimo), ofereça os conteúdos "
                                   "por e-mail e chame encerrar_atendimento."})
    return None


async def _enviar_documentos(ctx: Contexto, fechamento: bool) -> list[str]:
    """Gera contrato/procuração (no fechamento) e pré-laudo, e manda para o advogado revisar."""
    s = settings()
    lead = db.get_lead(ctx.contact_id)
    try:
        pacote = await documentos.gerar_pacote(ctx.contact_id, lead, fechamento)
    except Exception:
        log.exception("Falha ao gerar documentos de %s", ctx.contact_id)
        return []
    nomes = [n for n, _, _ in pacote]
    if s.advogado_whatsapp:
        for i, (nome, dados, mime) in enumerate(pacote):
            try:
                legenda = ""
                if i == 0:
                    falta = documentos.pendencias_escritorio()
                    legenda = ("Minutas para revisar" +
                               (f" (preencha no .env: {', '.join(falta)})" if falta else ""))
                await digisac.enviar_arquivo_numero(s.advogado_whatsapp, dados, mime, nome, legenda)
            except Exception:
                log.exception("Falha ao enviar %s ao advogado", nome)
    if fechamento and s.enviar_documentos_ao_cliente:
        for nome, dados, mime in pacote:
            if nome.endswith(".pdf") and not nome.startswith("laudo"):
                await digisac.enviar_arquivo(ctx.contact_id, dados, mime, nome, ctx.service_id)
    return nomes


async def executar_tool(ctx: Contexto, nome: str, args: dict) -> str:
    esquema = next((t["input_schema"] for t in TOOLS if t["name"] == nome), {})
    args = {**{k: None for k in esquema.get("properties", {})}, **(args or {})}
    try:
        if nome == "analisar_taxa":
            r = await bacen.comparar(
                args["modalidade"], args["mes_contratacao"], args.get("taxa_mensal_contrato"),
                args.get("valor_financiado"), args.get("parcela"), args.get("n_parcelas"))
            if "erro" not in r:
                lead = db.get_lead(ctx.contact_id)
                lead.update({k: r[k] for k in ("potencial_juros", "multiplo_da_media", "taxa_contrato_am",
                                                "media_bacen_am", "mes_referencia_bacen")})
                db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
            return json.dumps(r, ensure_ascii=False)

        if nome == "registrar_lead":
            lead = db.get_lead(ctx.contact_id)
            lead.update({k: v for k, v in args.items() if v is not None and v != "nao_informada"})
            db.salvar_conversa(ctx.contact_id, fluxo="rcpcc")
            score, classe, motivos = pontuar(lead)
            lead.update({"_score": score, "_classificacao": classe, "_motivos": motivos})
            if lead.get("_descartado") and not honorarios.abaixo_do_minimo(_divida(ctx)) and _divida(ctx):
                lead.pop("_descartado", None)  # informou um total que passa do mínimo: volta ao funil
            db.salvar_lead(ctx.contact_id, lead, score, classe)
            faltando = [k for k in ("modalidade", "mes_contratacao", "valor_financiado", "parcela",
                                    "n_parcelas", "em_dia", "tem_contrato_em_maos")
                        if lead.get(k) is None]
            if lead.get("potencial_juros") is None:
                faltando.append("analisar_taxa ainda não rodou")
            return json.dumps({"score": score, "classificacao": classe, "motivos": motivos,
                               "faltando": faltando}, ensure_ascii=False)

        if nome == "consultar_horarios":
            if not agenda.agenda_configurada():
                return json.dumps({"agenda_automatica": False,
                                   "instrucao": "Pergunte dia e turno preferidos e use agendar_reuniao com 'preferencia'."})
            tz = ZoneInfo(settings().fuso)
            opcoes = await agenda.horarios_livres()
            legiveis = [datetime.fromisoformat(o).astimezone(tz).strftime("%a %d/%m %H:%M") for o in opcoes]
            return json.dumps({"opcoes": [{"inicio_iso": o, "legivel": l} for o, l in zip(opcoes, legiveis)],
                               "dica": "Ofereça 2 ou 3 opções, não todas."}, ensure_ascii=False)

        if nome == "agendar_reuniao":
            if (barrado := _barrar_minimo(_divida(ctx))):
                return barrado
            lead = db.get_lead(ctx.contact_id)
            if lead.get("_classificacao") in (None, "frio", "desqualificado"):
                return json.dumps({"ok": False, "erro": "Lead não qualificado. Rode registrar_lead primeiro; "
                                   "só agende quente ou morno."})
            if args.get("inicio_iso") and agenda.agenda_configurada():
                r = await agenda.criar_evento(args["inicio_iso"], lead.get("nome") or "Lead",
                                              ctx.telefone, args["resumo_caso"])
                if r.get("ok"):
                    ctx.status_novo = "agendado"
                    db.salvar_conversa(ctx.contact_id, reuniao_avisos=0,
                                       reuniao_inicio=datetime.fromisoformat(r["inicio"]).timestamp())
                    if args.get("email"):
                        lead["email"] = args["email"]
                        db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
                    if lead.get("area") in (None, "bancario"):
                        await _enviar_documentos(ctx, fechamento=False)  # pré-laudo de juros: só bancário
                    r["instrucao"] = ("Confirme dia e hora, envie AGORA o link da sala (campo local) e a mensagem de "
                                      "compromisso (agenda travada). O sistema envia lembrete 2h "
                                      "antes e o link 15 min antes, automaticamente.")
                    await _avisar_advogado(ctx, "Reunião agendada (RCPCC)",
                                           f"{r['inicio']} - {r['local']}\n{args['resumo_caso']}")
                    await digisac.transferir_ticket(ctx.contact_id, f"Reunião marcada {r['inicio']}. {args['resumo_caso']}")
                return json.dumps(r, ensure_ascii=False)
            ctx.status_novo = "agendar_manual"
            area_txt = {"imobiliario": " (IMOBILIÁRIO)", "cobranca": " (COBRANÇA)"}.get(lead.get("area"), "")
            await _avisar_advogado(ctx, f"Lead qualificado quer reunião{area_txt} - CONFIRMAR HORÁRIO",
                                   f"Preferência: {args.get('preferencia')} (online)\n{args['resumo_caso']}")
            await digisac.transferir_ticket(ctx.contact_id, f"Confirmar reunião: {args.get('preferencia')}")
            return json.dumps({"ok": True, "pendente_confirmacao": True,
                               "link_reuniao": settings().link_reuniao_online,
                               "instrucao": "Envie AGORA o link da sala da reunião (link_reuniao, Google Meet) "
                                            "e diga que é por ele que a reunião acontece, pelo celular ou "
                                            "computador. Diga que a equipe confirma o horário exato em breve por "
                                            "aqui mesmo. Não invente horário."})

        if nome == "calcular_honorarios":
            if (barrado := _barrar_minimo(_divida(ctx, args["valor_divida"]))):
                return barrado
            lead = db.get_lead(ctx.contact_id)
            divida = max(args["valor_divida"] or 0, lead.get("valor_divida_atual") or 0)
            r = honorarios.calcular(divida, lead.get("honorarios"))
            if r.get("validado_pelo_advogado"):
                r["instrucao"] = ("Valores VALIDADOS pelo advogado para este caso (o limite de valor não se aplica). "
                                  + r["instrucao"])
            if r.get("configurado"):
                ctx.status_novo = "oferta"
                lead = db.get_lead(ctx.contact_id)
                lead["proposta"] = r
                db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
                if await _enviar_proposta(ctx, divida):
                    r["proposta_pdf_enviada"] = True
                    r["instrucao"] = ("O lead acabou de receber a proposta em PDF. Na mensagem, NÃO repita o PDF: "
                                      "resuma em 2 a 4 linhas (inicial à vista ou parcelado e êxito só se houver "
                                      "economia) e peça a decisão. " + r["instrucao"])
            return json.dumps(r, ensure_ascii=False)

        if nome == "enviar_material":
            arquivos = materiais.listar(args["tipo"])
            if not arquivos:
                return json.dumps({"enviado": False, "instrucao": "Material indisponível. Não mencione que "
                                   "iria enviar; siga a conversa (para checklist, escreva a lista da base)."})
            for i, f in enumerate(arquivos):
                await digisac.enviar_arquivo(ctx.contact_id, f.read_bytes(), materiais.mime(f), f.name, ctx.service_id,
                                             (args.get("legenda") or "") if i == 0 else "")
            return json.dumps({"enviado": True, "arquivos": [f.name for f in arquivos],
                               "instrucao": "O arquivo já foi enviado; não repita o conteúdo dele."})

        if nome == "registrar_fechamento":
            # cliente que o advogado fechou por fora: sem trava de valor mínimo nem de limite
            por_fora = bool(db.get_lead(ctx.contact_id).get("fechado_pelo_advogado"))
            if not por_fora and (barrado := _barrar_minimo(_divida(ctx, args.get("valor_divida")))):
                return barrado
            divida_lead = max(args.get("valor_divida") or 0, db.get_lead(ctx.contact_id).get("valor_divida_atual") or 0)
            if not por_fora and honorarios.acima_do_limite(divida_lead) \
                    and not db.get_lead(ctx.contact_id).get("honorarios"):
                return json.dumps({"ok": False, "erro": "Dívida acima do limite: este caso não fecha pelo WhatsApp. "
                                   "Diga que um advogado da nossa área bancária vai conduzir e chame "
                                   "transferir_humano (categoria comercial)."})
            if not honorarios.cpf_valido(args["cpf"]):
                return json.dumps({"ok": False, "erro": "CPF inválido. Peça para o lead conferir e reenviar."})
            rep_args = {k: v for k, v in (args.get("representante") or {}).items() if v not in (None, "")}
            if rep_args.get("cpf") and not honorarios.cpf_valido(rep_args["cpf"]):
                return json.dumps({"ok": False, "erro": "CPF do representante inválido. Peça para conferir."})
            lead = db.get_lead(ctx.contact_id)
            antigo = lead.get("contratante") or {}
            lead["contratante"] = {**antigo, **{k: v for k, v in args.items()
                                                if v not in (None, "") and k != "representante"}}
            if rep_args.get("tipo") in documentos.REPRESENTANTES:
                lead["contratante"]["representante"] = {**(antigo.get("representante") or {}), **rep_args}
            if por_fora and lead.get("tipo_servico") == documentos.OUTRO:
                # serviço que o advogado descreveu (distrato, indenização...): o tipo e a forma de pagamento que
                # ele combinou valem; a Dani só coleta os dados
                lead["contratante"]["tipo_servico"] = documentos.OUTRO
                if antigo.get("forma_pagamento") == "cartao":
                    lead["contratante"].update(forma_pagamento="cartao", parcelas=antigo.get("parcelas"))
            else:
                lead["tipo_servico"] = args.get("tipo_servico") or lead.get("tipo_servico") or "revisional"
                lead["contratante"]["tipo_servico"] = lead["tipo_servico"]
            if args.get("numero_processo"):
                lead["numero_processo"] = args["numero_processo"]
            if args.get("banco"):
                lead["banco"] = args["banco"]
            db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), "fechado")
            rep = documentos.representante(lead["contratante"])
            faltam = [k for k in args if lead["contratante"].get(k) in (None, "")
                      and k not in ("nacionalidade", "parcelas", "numero_processo", "representante")
                      and not (lead["tipo_servico"] == documentos.OUTRO and k == "valor_divida")
                      and not (rep and k in documentos.OPCIONAIS_REPRESENTADO)]
            if rep:
                faltam += [f"{k} do representante" for k in ("nome_completo", "cpf", "rg", "estado_civil",
                                                              "profissao", "endereco_com_cep", "email")
                           if not rep.get(k)]
            papeis, os_papeis = "contrato e procuração", "o contrato e a procuração"  # procuração vai sempre
            preparando = "o contrato e a procuração estão sendo preparados"
            ctx.status_novo = "fechado"
            plano = honorarios.plano(divida_lead, lead.get("honorarios"))
            forma = lead["contratante"].get("forma_pagamento") or args["forma_pagamento"]
            if forma == "parcelado" and plano["entrada_pct"]:
                lead["contratante"]["parcelas"] = plano["parcelas"]  # com entrada, o nº de parcelas é o do plano
                db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), "fechado")
            lead["proposta"] = prop = honorarios.calcular(divida_lead, lead.get("honorarios"))
            db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), "fechado")
            pag = ("à vista" if forma == "avista" else
                   f"PIX à vista ou até {lead['contratante'].get('parcelas') or plano['parcelas']}x no cartão"
                   if forma == "cartao" else
                   f"entrada + {plano['parcelas']}x" if plano["entrada_pct"] else f"{args.get('parcelas') or ''}x")
            await _avisar_advogado(ctx, f"CONTRATO FECHADO - emitir {papeis} e cobrança",
                                   f"{args['nome_completo']} | CPF {args['cpf']}\n"
                                   + (f"Assina por ele: {documentos.REPRESENTANTES[rep['tipo']][1]} "
                                      f"{rep.get('nome_completo') or '(nome a confirmar)'}\n" if rep else "")
                                   + f"Serviço: {documentos.descricao_servico(lead)}"
                                   + (f" (processo {args['numero_processo']})" if args.get("numero_processo") else "")
                                   + "\n"
                                   f"Inicial: {(prop.get('inicial') or {}).get('valor_fmt') or 'a definir'} ({pag})\n"
                                   f"Êxito: {(prop.get('exito') or {}).get('pct_sobre_economia')}% "
                                   + ("do proveito econômico" if lead["tipo_servico"] == documentos.OUTRO
                                      else "da economia") + "\n"
                                   f"Documentos recebidos: {'sim' if args['documentos_recebidos'] else 'NÃO'}\n"
                                   f"Faltando: {', '.join(faltam) or 'nada'}")
            docs = await _enviar_documentos(ctx, fechamento=True)
            if zapsign.configurado():
                token = assinatura.criar_aprovacao(ctx.contact_id)
                s = settings()
                if s.advogado_whatsapp:
                    try:
                        await digisac.enviar_texto_numero(
                            s.advogado_whatsapp,
                            f"*Aprovar contrato de {args['nome_completo']}*\nRevisou as minutas? Confira os dados e "
                            f"aprove com um toque; a Dani manda o link de assinatura do ZapSign ao cliente:\n"
                            f"{assinatura.link(token)}")
                    except Exception:
                        log.exception("Falha ao mandar o link de aprovação")
                await digisac.transferir_ticket(ctx.contact_id, f"FECHADO ({pag}). Contrato aguardando aprovação "
                                                                "para ir ao ZapSign; depois, emitir a cobrança.")
                return json.dumps({"ok": True, "faltando": faltam, "instrucao": (
                    f"Agradeça e comemore a decisão. Diga que {preparando} e "
                    "que o link para assinar pelo celular chega aqui mesmo em breve (fora do horário comercial, "
                    "no próximo dia útil). Depois da assinatura, a equipe envia as instruções de pagamento. Se "
                    "faltar algum dado, peça agora.")}, ensure_ascii=False)
            await digisac.transferir_ticket(ctx.contact_id, f"FECHADO ({pag}). Emitir {papeis} e cobrança.")
            return json.dumps({"ok": True, "faltando": faltam,
                               "instrucao": f"Agradeça, diga que a equipe envia agora {os_papeis} "
                                            "para assinatura digital e as instruções de pagamento por aqui."})

        if nome == "transferir_atendimento":
            s = settings()
            ctx.status_novo = "humano"
            area = args.get("area") or "atendimento"
            lead = db.get_lead(ctx.contact_id)
            lead["resumo_outro_assunto"] = args["resumo"]
            lead["area"] = lead.get("area") or area
            db.salvar_lead(ctx.contact_id, lead, None, "outro_assunto")
            depto = {"cobranca": s.digisac_departamento_cobranca_id,
                     "imobiliario": s.digisac_departamento_imobiliario_id}.get(area) \
                or s.digisac_departamento_atendimento_id or None
            rotulo = {"cobranca": "Cobrança", "imobiliario": "Imobiliário"}.get(area, "Atendimento")
            await digisac.transferir_ticket(ctx.contact_id, f"{rotulo} (Dani): {args['resumo']}", depto)
            return json.dumps({"ok": True, "instrucao": _instrucao_quem_continua(ctx, area)}, ensure_ascii=False)

        if nome == "registrar_caso":
            lead = db.get_lead(ctx.contact_id)
            lead.update({k: v for k, v in args.items() if v not in (None, "")})
            classe = {"alto": "quente", "medio": "morno", "baixo": "frio"}[args["potencial"]]
            lead.update({"_classificacao": classe, "_motivos": [f"{args['area']}: {args['tipo']}"]})
            db.salvar_lead(ctx.contact_id, lead, None, classe)
            return json.dumps({"ok": True, "classificacao": classe})

        if nome == "registrar_analise":
            return await _registrar_analise(ctx, args)

        if nome == "verificar_cliente":
            r = clientes.reconhecer(args.get("nome"))
            if r and r["forca"] == "forte":
                lead = db.get_lead(ctx.contact_id)
                lead.update({"_perfil": "cliente", "cliente_cadastro": r["clientes"][0]})
                db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
                ctx.status_novo = "cliente"
                return json.dumps({"cliente": True, "cadastro": r["clientes"][0], "instrucao":
                                   "É cliente. Siga o MODO CLIENTE/PARCEIRO, sem funil de venda."}, ensure_ascii=False)
            if r:
                return json.dumps({"cliente": "talvez", "parecidos": r["clientes"], "instrucao":
                                   "Nome parecido com o de mais de um cliente ou incompleto. Peça com naturalidade "
                                   "o nome completo (ou o nome da empresa) e confira de novo."}, ensure_ascii=False)
            return json.dumps({"cliente": False, "instrucao":
                               "Não encontrado no cadastro, que pode estar incompleto. Se a pessoa afirma que é "
                               "cliente, trate como cliente (MODO CLIENTE/PARCEIRO) e diga no resumo da "
                               "transferência que o nome não foi achado no cadastro."}, ensure_ascii=False)

        if nome == "consultar_andamento":
            dados = await processos.andamento_do_contato(await digisac.get_contato(ctx.contact_id))
            if not dados["andamento_da_equipe"] and all("erro" in x for x in dados["processos"]):
                return json.dumps({"encontrado": False, "instrucao": "Não há andamento disponível agora (nada "
                                   "anotado pela equipe ou o tribunal não respondeu). Diga que vai pedir a atualização à equipe responsável e chame "
                                   "`transferir_humano` com o pedido."}, ensure_ascii=False)
            return json.dumps({"encontrado": True, **dados, "instrucao": (
                "Explique em linguagem simples, com as datas. Notas da equipe: repasse com suas palavras. "
                "Movimentações do tribunal: diga que é o registro público do processo e traduza o termo técnico "
                "(ex.: 'conclusos' = o processo está com o juiz para analisar). Se houver decisão, sentença, "
                "acórdão, liminar, audiência, intimação ou prazo: informe o fato e a data SEM interpretar se é bom "
                "ou ruim, diga que o advogado responsável pelo caso vai explicar e chame `transferir_humano`. Processo com 'erro': "
                "diga que a consulta ao tribunal não respondeu agora e que a equipe confirma. Nunca invente "
                "andamento e nunca preveja prazo ou resultado.")}, ensure_ascii=False)

        if nome == "transferir_humano":
            if args["categoria"] in ("comercial", "urgente") and (barrado := _barrar_minimo(_divida(ctx))):
                return barrado
            ctx.status_novo = "humano"
            if lead_d := db.get_lead(ctx.contact_id):
                if lead_d.pop("_descartado", None) is not None:  # pediu uma pessoa: sai do descarte
                    db.salvar_lead(ctx.contact_id, lead_d, lead_d.get("_score"), lead_d.get("_classificacao"))
            titulo = "URGENTE - " if args["urgente"] else ""
            corpo = f"{args['motivo']}\n{args['resumo_caso']}"
            lead = db.get_lead(ctx.contact_id)
            if args["categoria"] == "comercial" and honorarios.acima_do_limite(_divida(ctx)) \
                    and lead.get("_perfil") != "cliente" and not lead.get("honorarios"):
                # dívida acima do limite: o advogado define os honorários do caso com um toque e a Dani retoma
                token = validacao.criar(ctx.contact_id, corpo)
                corpo += (f"\n\n*Validar honorários* (dívida {honorarios._brl(_divida(ctx))}): defina o valor e a "
                          f"Dani manda a proposta em PDF e segue até o fechamento:\n{validacao.link(token)}")
            await _avisar_advogado(ctx, f"{titulo}Transferência para humano", corpo)
            await digisac.transferir_ticket(ctx.contact_id, f"{titulo}{args['motivo']}: {args['resumo_caso']}")
            area = "bancario" if args["categoria"] in ("comercial", "urgente") else None
            return json.dumps({"ok": True, "instrucao": _instrucao_quem_continua(ctx, area)}, ensure_ascii=False)

        if nome == "encerrar_atendimento":
            lead = db.get_lead(ctx.contact_id)
            lead["motivo_encerramento"] = args.get("motivo")
            if args.get("email_newsletter"):
                lead["email_newsletter"] = args["email_newsletter"]
            db.salvar_lead(ctx.contact_id, lead, lead.get("_score"),
                           "newsletter" if args.get("email_newsletter") else lead.get("_classificacao"))
            lead["_descartado"] = {"em": time.time(), "motivo": args.get("motivo")}
            db.salvar_lead(ctx.contact_id, lead, lead.get("_score"), lead.get("_classificacao"))
            ctx.status_novo = "encerrado"
            ctx.eventos.append("encerrar")
            return json.dumps({"ok": True})

        return json.dumps({"erro": f"ferramenta desconhecida {nome}"})
    except Exception as e:  # nunca derrube a conversa por erro de integração
        log.exception("Erro na ferramenta %s", nome)
        return json.dumps({"erro": f"falha técnica: {e}. Siga a conversa sem essa informação."})


def _sem_thinking(historico: list[dict]) -> list[dict]:
    """Remove blocos de raciocínio de turnos ANTERIORES. Eles ficam presos à versão do prompt em que foram
    gerados: quando o prompt muda (atualização do robô), a API recusa a conversa inteira. A API não exige
    esses blocos em turnos já encerrados."""
    limpo = []
    for m in historico:
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            blocos = [b for b in m["content"] if b.get("type") not in ("thinking", "redacted_thinking")]
            if not blocos:
                continue
            m = {**m, "content": blocos}
        limpo.append(m)
    return limpo


_DISSE_QUE_PASSOU = re.compile(
    r"\b(j[áa] )?(passei|repassei|encaminhei|transferi)\b.{0,60}\b(equipe|eles|advogad|time)\b", re.I | re.S)


async def responder(ctx: Contexto, historico: list[dict], conteudo_usuario: list[dict]) -> tuple[str, list[dict]]:
    """Roda o loop de ferramentas. Devolve (texto final para o lead, histórico atualizado)."""
    s = settings()
    messages = _sem_thinking(historico) + [{"role": "user", "content": conteudo_usuario}]
    system = [{"type": "text", "text": system_prompt(audio.audio_disponivel(), agenda.agenda_configurada()),
               "cache_control": {"type": "ephemeral"}}]

    texto_final = ""
    corrigiu = False
    for _ in range(10):
        resp = await client().beta.messages.create(
            model=s.claude_model,
            max_tokens=16000,
            system=system,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": s.claude_effort},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            log.warning("Recusa do modelo para %s: %s", ctx.contact_id, resp.stop_details)
            await executar_tool(ctx, "transferir_humano", {
                "categoria": "pedido_do_lead", "motivo": "robô não conseguiu responder", "urgente": False, "resumo_caso": "ver conversa"})
            return "Vou pedir para alguém da equipe continuar com você por aqui, tudo bem?", messages

        messages.append({"role": "assistant",
                         "content": [b.model_dump(mode="json", exclude_none=True) for b in resp.content]})
        textos = [b.text for b in resp.content if b.type == "text" and b.text.strip()]
        if textos:
            texto_final = "\n\n".join(textos)

        if resp.stop_reason == "pause_turn":
            continue
        uses = [b for b in resp.content if b.type == "tool_use"]
        if not uses:
            if (not corrigiu and ctx.status_novo != "humano" and _DISSE_QUE_PASSOU.search(texto_final)):
                # alucinação: disse que passou para a equipe sem chamar transferir_humano (o lead ficaria no vácuo)
                corrigiu = True
                log.warning("Contato %s: Dani disse que passou para a equipe sem transferir; corrigindo",
                            ctx.contact_id)
                messages.append({"role": "user", "content": [{"type": "text", "text": (
                    "[sistema: você escreveu que passou o caso para a equipe/advogado, mas NÃO chamou "
                    "`transferir_humano`, então nada foi passado. Se o caso deve ir para a equipe, chame "
                    "`transferir_humano` agora e escreva a resposta final ao lead. Se não deve (por exemplo, "
                    "consignado ou fora do escopo), escreva a resposta final SEM dizer que passou para ninguém. "
                    "Não mencione esta nota.]")}]})
                texto_final = ""
                continue
            break
        resultados = []
        for u in uses:
            out = await executar_tool(ctx, u.name, u.input)
            resultados.append({"type": "tool_result", "tool_use_id": u.id, "content": out})
        messages.append({"role": "user", "content": resultados})
    return texto_final, messages
