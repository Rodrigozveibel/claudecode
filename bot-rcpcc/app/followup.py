"""Régua de follow-up para leads RCPCC que pararam de responder.

Calendário (definido pelo Dr. Rodrigo):
  1º  2 horas depois do silêncio (se cair fora das 8h-21h, vai às 8h seguintes)
  2º  dia seguinte ao 1º, às 10h
  3º  mesmo dia do 2º, às 16h: despedida com alerta (texto do Dr. Rodrigo, escolhido pelo caso; veja despedida()).
      A Dani ENCERRA o chamado no Digisac (sai da fila). Se o lead responder depois, ela retoma de onde parou.

"Silêncio" começa na última mensagem da Dani sem resposta. Se o lead responde, a régua recomeça do zero.
Cada passo conta a partir do envio do passo anterior, então uma queda do servidor não acumula mensagens.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

INICIO_JANELA = 8   # não manda mensagem antes das 8h
FIM_JANELA = 21     # nem depois das 21h
TOTAL = 3

# Mensagens por etapa do funil. {nome} vira ", Fulana" (ou nada, se não souber o nome).
# Material: prefixo de arquivo em knowledge/materiais enviado junto (opcional).
# Leads (COM_ALERTA): 2 lembretes aqui; o 3º é a despedida com alerta de despedida(). Depois dela, o chamado é
# encerrado. coleta_dados (cliente já fechado) tem a despedida própria como 3ª mensagem.
MENSAGENS: dict[str, list[tuple[str, str | None]]] = {
    "triagem": [
        ("Oi{nome}! Conseguiu ver minha última mensagem? Me responde quando puder que eu já te explico o que dá "
         "para fazer no seu caso.", None),
        ("Bom dia{nome}! Em dívida de banco é comum haver cobrança acima da média de mercado. Me conta quanto está "
         "a sua dívida hoje, mais ou menos, que eu te digo o que dá para fazer. Podemos continuar?", None),
    ],
    "reuniao": [
        ("Oi{nome}! Conseguiu ver minha mensagem sobre a reunião online com o advogado? É gratuita e "
         "rapidinha. Qual dia e turno ficam melhores para você?", None),
        ("Bom dia{nome}! Na reunião o advogado mostra o que pode ser questionado no seu contrato e explica os "
         "caminhos, inclusive a negociação com o banco. É pelo celular mesmo, uns 30 minutos. Prefere de manhã ou "
         "à tarde?", None),
    ],
    "oferta": [
        ("Oi{nome}! Conseguiu ver a proposta? Se ficou alguma dúvida sobre os valores ou sobre como funciona, "
         "pode me perguntar.", None),
        ("Bom dia{nome}! A negociação com o banco é feita o tempo todo, antes e, se for necessário entrar com o "
         "processo, também durante ele: você não fica sozinho em nenhuma etapa. Para conhecer melhor o escritório, "
         "este é o nosso Instagram: https://www.instagram.com/rodrigozveibel/", "apresentacao"),
    ],
    # cliente que o advogado fechou por fora e ainda não mandou os dados para o contrato
    "coleta_dados": [
        ("Oi{nome}! Conseguiu separar os dados para o seu contrato? Pode digitar por aqui mesmo.", None),
        ("Bom dia{nome}! Seu contrato está quase pronto: só faltam os seus dados para eu finalizar e te mandar o "
         "link de assinatura pelo celular.", None),
        ("Oi{nome}! Vou encerrar os lembretes por aqui, mas o seu contrato segue reservado: assim que me mandar os "
         "dados, eu finalizo e te envio o link para assinar. Fico à disposição!", None),
    ],
}

STATUS_COM_FOLLOWUP = tuple(MENSAGENS)
COM_ALERTA = ("triagem", "reuniao", "oferta")  # leads; quem já fechou (coleta_dados) mantém a despedida própria


def _cobrado(lead: dict) -> bool:
    """Está sendo processado ou cobrado: ação/execução, cobrança do banco ou parcelas atrasadas."""
    return bool(lead.get("cobranca_judicial") or lead.get("tipo_servico") == "defesa_execucao"
                or lead.get("numero_processo") or lead.get("cobranca_administrativa")
                or lead.get("em_dia") is False or lead.get("inadimplente_desde"))


def _avancou(lead: dict, status: str) -> bool:
    """Já mandou documento (contrato lido: taxa/valor financiado extraídos, ou análise) ou pediu orçamento (recebeu
    proposta)."""
    return bool(status == "oferta" or lead.get("analise") or lead.get("proposta") or lead.get("proposta_pdf_em")
                or lead.get("documentos_recebidos") or lead.get("taxa_contrato_am") or lead.get("taxa_mensal_contrato")
                or lead.get("valor_financiado"))


def despedida(lead: dict, status: str, primeiro: str) -> tuple[str, str]:
    """3º follow-up: (texto, qual). Ordem: cobrado/processado (risco de bloqueio e revelia) > já mandou documentos
    ou pediu orçamento (custo da demora) > quer entrar com a ação (prescrição e provas)."""
    if _cobrado(lead):
        return (f"Olá{', ' + primeiro if primeiro else ''}. Diante da falta de retorno nas últimas tentativas, estou "
                "finalizando este chamado no nosso sistema.\n\nAntes de encerrar, preciso alertar que, em processos "
                "judiciais, a falta de manifestação dentro do prazo legal faz o processo correr sem a sua defesa "
                "(revelia) e pode resultar em bloqueio de contas bancárias, restrições ou penhora de bens. Caso queira "
                "evitar esse cenário e assumir o controle da situação, me avise ainda hoje.", "cobrado")
    if _avancou(lead, status):
        return (f"Oi{', ' + primeiro if primeiro else ''}, tudo bem? Como não conseguimos avançar após as últimas "
                "mensagens, vou encerrar seu atendimento por aqui para liberar a agenda do escritório.\n\nLembre-se "
                "apenas que, na Justiça, o tempo joga contra quem espera e a demora costuma tornar o problema mais "
                "caro e difícil de resolver. Se quiser retomar antes que a situação se agrave, é só me chamar!",
                "avancou")
    return (f"Olá{', ' + primeiro if primeiro else ''}. Como não tive retorno nas últimas mensagens, estou encerrando "
            "o seu protocolo de atendimento inicial hoje.\n\nSó deixo um alerta importante: demandas judiciais têm "
            "prazos legais rigorosos (prescrição e decadência) e, a cada dia que passa, o risco de você perder o "
            "direito de cobrar ou de não conseguir reunir provas aumenta. Se decidir avançar e proteger o seu direito "
            "antes que o prazo se esgote, me responda por aqui para reabrirmos sua análise.", "autor")


def _as(dia: datetime, hora: int) -> datetime:
    return dia.replace(hour=hora, minute=0, second=0, microsecond=0)


def _dentro_da_janela(dt: datetime) -> datetime:
    if dt.hour < INICIO_JANELA:
        return _as(dt, INICIO_JANELA)
    if dt.hour >= FIM_JANELA:
        return _as(dt + timedelta(days=1), INICIO_JANELA)
    return dt


def proximo_envio(enviados: int, silencio_desde: float, ultimo_envio: float, fuso: str) -> float | None:
    """Quando sai o próximo follow-up (timestamp). None = régua terminou.

    enviados: quantos follow-ups já foram enviados nesta sequência (0 a 5)
    silencio_desde: hora da última mensagem da Dani sem resposta
    ultimo_envio: hora do último follow-up enviado (0 se nenhum)
    """
    if enviados >= TOTAL:
        return None
    tz = ZoneInfo(fuso)
    if enviados == 0:
        return _dentro_da_janela(datetime.fromtimestamp(silencio_desde, tz) + timedelta(hours=2)).timestamp()
    ult = datetime.fromtimestamp(ultimo_envio or silencio_desde, tz)
    if enviados == 1:
        alvo = _as(ult + timedelta(days=1), 10)
    elif enviados == 2:
        alvo = _as(ult, 16)
        if alvo < ult + timedelta(hours=3):  # o 2º atrasou: o 3º fica para o dia seguinte
            alvo += timedelta(days=1)
    elif enviados == 3:
        alvo = _as(ult + timedelta(days=2), 16)
    else:
        alvo = _as(ult + timedelta(days=5), 16)
    return alvo.timestamp()


GERAL = [
    ("Oi{nome}! Conseguiu ver minha última mensagem? Me responde quando puder que eu já te ajudo por aqui.", None),
    ("Bom dia{nome}! Só passando para saber se ainda posso te ajudar. Me conta um pouco mais da sua situação que eu "
     "direciono você para a pessoa certa do escritório. Podemos continuar?", None),
]


def mensagem(status: str, enviados: int, nome: str, lead: dict | None = None,
             fluxo: str | None = None) -> tuple[str, str | None]:
    primeiro = (nome or "").strip().split(" ")[0]
    if enviados == TOTAL - 1 and status in COM_ALERTA:
        return despedida(lead or {}, status, primeiro)[0], None
    if fluxo and fluxo != "rcpcc" and status == "triagem":  # outras áreas: sem falar de dívida de banco
        texto, material = GERAL[enviados]
        return texto.format(nome=f", {primeiro}" if primeiro else ""), material
    texto, material = MENSAGENS[status][enviados]
    sabe_valor = (lead or {}).get("valor_divida_atual") or (lead or {}).get("valor_financiado")
    if status == "triagem" and enviados == 1 and sabe_valor:
        # já contou o valor: não pergunta de novo
        texto = ("Bom dia{nome}! Só passando para saber se posso te ajudar com o que falta. A análise inicial é "
                 "gratuita e sem compromisso. Podemos continuar?")
    return texto.format(nome=f", {primeiro}" if primeiro else ""), material
