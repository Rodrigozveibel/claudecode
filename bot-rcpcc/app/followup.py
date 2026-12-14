"""Régua de follow-up para leads RCPCC que pararam de responder.

Calendário (definido pelo Dr. Rodrigo):
  1º  2 horas depois do silêncio (se cair fora das 8h-21h, vai às 8h seguintes)
  2º  dia seguinte ao 1º, às 10h
  3º  mesmo dia do 2º, às 16h
  4º  2 dias depois do 3º, às 16h
  5º  5 dias depois do 4º, às 16h (último: mensagem de despedida)

"Silêncio" começa na última mensagem da Dani sem resposta. Se o lead responde, a régua recomeça do zero.
Cada passo conta a partir do envio do passo anterior, então uma queda do servidor não acumula mensagens.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

INICIO_JANELA = 8   # não manda mensagem antes das 8h
FIM_JANELA = 21     # nem depois das 21h
TOTAL = 5

# Mensagens por etapa do funil. {nome} vira ", Fulana" (ou nada, se não souber o nome).
# Material: prefixo de arquivo em knowledge/materiais enviado junto (opcional).
MENSAGENS: dict[str, list[tuple[str, str | None]]] = {
    "triagem": [
        ("Oi{nome}! Conseguiu ver minha última mensagem? Se tiver uma foto do contrato ou um print do app do "
         "banco, pode me mandar que eu já adianto a análise.", None),
        ("Bom dia{nome}! Passando para retomar a análise do seu contrato. Com mais algumas informações eu consigo "
         "comparar a sua taxa com a média do Banco Central. Podemos continuar?", None),
        ("Oi{nome}! Muitas vezes a cobrança acima da média só aparece quando alguém olha o contrato com calma. A "
         "análise inicial aqui é gratuita e sem compromisso. Quer que eu continue? Se preferir que eu não envie "
         "mais mensagens, é só me avisar.", None),
        ("Oi{nome}, tudo bem? Os juros e encargos continuam correndo todo mês, então vale entender o seu contrato "
         "o quanto antes. Quando puder, me responde por aqui que eu sigo com a análise.", None),
        ("Oi{nome}! Como não tive retorno, vou encerrar o seu atendimento por aqui. Se quiser retomar a análise "
         "do seu contrato, é só mandar uma mensagem que eu continuo de onde paramos. Fico à disposição!", None),
    ],
    "reuniao": [
        ("Oi{nome}! Conseguiu ver minha mensagem sobre a reunião online com o advogado? É gratuita e "
         "rapidinha. Qual dia e turno ficam melhores para você?", None),
        ("Bom dia{nome}! Ainda dá para marcar a sua reunião online e gratuita com o advogado nos próximos "
         "dias. Prefere de manhã ou à tarde?", None),
        ("Oi{nome}! Na reunião o advogado mostra o que pode ser questionado no seu contrato e explica os "
         "caminhos, inclusive a negociação com o banco. É pelo celular mesmo, uns 30 minutos. Quer que eu "
         "reserve um horário? Se preferir que eu não envie mais mensagens, é só me avisar.", None),
        ("Oi{nome}, tudo bem? Os juros e encargos continuam correndo todo mês, então vale o advogado olhar o "
         "seu caso o quanto antes. Me diz um dia bom para a reunião que eu reservo.", None),
        ("Oi{nome}! Como não tive retorno, vou encerrar o seu atendimento por aqui. Se quiser marcar a reunião "
         "com o advogado, é só mandar uma mensagem. Fico à disposição!", None),
    ],
    "oferta": [
        ("Oi{nome}! Conseguiu ver a proposta? Se ficou alguma dúvida sobre os valores ou sobre como funciona, "
         "pode me perguntar.", None),
        ("Bom dia{nome}! Ainda não recebemos sua confirmação para iniciarmos a revisão dos seus contratos "
         "bancários. Entendemos que é uma decisão importante e estamos à disposição para esclarecer qualquer "
         "dúvida.", None),
        ("Oi{nome}! Um lembrete importante: a negociação com o banco é feita o tempo todo, antes e, se for "
         "necessário entrar com o processo, também durante ele. Você não fica sozinho em nenhuma etapa. Vamos "
         "começar? Se preferir que eu não envie mais mensagens, é só me avisar.", None),
        ("Oi{nome}, coloco nossa equipe novamente à disposição para esclarecer dúvidas sobre a revisão dos seus "
         "contratos e sobre o nosso formato de trabalho. Para conhecer um pouco mais o escritório, este é o "
         "nosso Instagram: https://www.instagram.com/rodrigozveibel/", "apresentacao"),
        ("Oi{nome}! Como não tive retorno, vou encerrar o seu atendimento por aqui. Se quiser retomar a revisão "
         "do seu contrato, é só mandar uma mensagem que eu continuo de onde paramos. Fico à disposição!", None),
    ],
}

# cliente que o advogado fechou por fora e ainda não mandou os dados para o contrato
MENSAGENS["coleta_dados"] = [
    ("Oi{nome}! Conseguiu separar os dados para o seu contrato? Pode mandar por aqui mesmo, até foto do documento "
     "serve.", None),
    ("Bom dia{nome}! Seu contrato está quase pronto: só faltam os seus dados para eu finalizar e te mandar o link "
     "de assinatura pelo celular.", None),
    ("Oi{nome}! Passando para lembrar dos dados do contrato. Se tiver qualquer dúvida, é só me perguntar.", None),
    ("Oi{nome}, tudo bem? Para darmos andamento ao seu caso, só preciso dos seus dados para o contrato. Quando "
     "puder, me manda por aqui.", None),
    ("Oi{nome}! Vou encerrar os lembretes por aqui, mas o seu contrato segue reservado: assim que me mandar os "
     "dados, eu finalizo e te envio o link para assinar. Fico à disposição!", None),
]

STATUS_COM_FOLLOWUP = tuple(MENSAGENS)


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


def mensagem(status: str, enviados: int, nome: str) -> tuple[str, str | None]:
    texto, material = MENSAGENS[status][enviados]
    primeiro = (nome or "").strip().split(" ")[0]
    return texto.format(nome=f", {primeiro}" if primeiro else ""), material
