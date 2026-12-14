"""Régua de follow-up para leads RCPCC que pararam de responder.

Calendário (definido pelo Dr. Rodrigo):
  1º  2 horas depois do silêncio (se cair fora das 8h-21h, vai às 8h seguintes)
  2º  dia seguinte ao 1º, às 10h
  3º  mesmo dia do 2º, às 16h: "ou vai ou racha". A Dani se despede e ENCERRA o chamado no Digisac (sai da fila).
      Se o lead responder depois, ela retoma de onde parou.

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
# A última de cada lista é a despedida: depois dela o chamado é encerrado.
MENSAGENS: dict[str, list[tuple[str, str | None]]] = {
    "triagem": [
        ("Oi{nome}! Conseguiu ver minha última mensagem? Se tiver uma foto do contrato ou um print do app do "
         "banco, pode me mandar que eu já adianto a análise.", None),
        ("Bom dia{nome}! Muitas vezes a cobrança acima da média só aparece quando alguém olha o contrato com calma. "
         "A análise inicial aqui é gratuita e sem compromisso. Podemos continuar?", None),
        ("Oi{nome}! Como não tive retorno, vou encerrar o seu atendimento por aqui para não te incomodar. Se ainda "
         "quiser a análise do seu contrato, é só responder esta mensagem que eu continuo de onde paramos.", None),
    ],
    "reuniao": [
        ("Oi{nome}! Conseguiu ver minha mensagem sobre a reunião online com o advogado? É gratuita e "
         "rapidinha. Qual dia e turno ficam melhores para você?", None),
        ("Bom dia{nome}! Na reunião o advogado mostra o que pode ser questionado no seu contrato e explica os "
         "caminhos, inclusive a negociação com o banco. É pelo celular mesmo, uns 30 minutos. Prefere de manhã ou "
         "à tarde?", None),
        ("Oi{nome}! Como não tive retorno, vou encerrar o seu atendimento por aqui. Se quiser marcar a reunião com "
         "o advogado, é só responder esta mensagem.", None),
    ],
    "oferta": [
        ("Oi{nome}! Conseguiu ver a proposta? Se ficou alguma dúvida sobre os valores ou sobre como funciona, "
         "pode me perguntar.", None),
        ("Bom dia{nome}! A negociação com o banco é feita o tempo todo, antes e, se for necessário entrar com o "
         "processo, também durante ele: você não fica sozinho em nenhuma etapa. Para conhecer melhor o escritório, "
         "este é o nosso Instagram: https://www.instagram.com/rodrigozveibel/", "apresentacao"),
        ("Oi{nome}! Como não tive retorno, entendo que agora não é o momento e vou encerrar o seu atendimento por "
         "aqui. Só lembrando: os juros e encargos continuam correndo todo mês. Se decidir começar, é só responder "
         "esta mensagem que eu retomo de onde paramos.", None),
    ],
    # cliente que o advogado fechou por fora e ainda não mandou os dados para o contrato
    "coleta_dados": [
        ("Oi{nome}! Conseguiu separar os dados para o seu contrato? Pode mandar por aqui mesmo, até foto do "
         "documento serve.", None),
        ("Bom dia{nome}! Seu contrato está quase pronto: só faltam os seus dados para eu finalizar e te mandar o "
         "link de assinatura pelo celular.", None),
        ("Oi{nome}! Vou encerrar os lembretes por aqui, mas o seu contrato segue reservado: assim que me mandar os "
         "dados, eu finalizo e te envio o link para assinar. Fico à disposição!", None),
    ],
}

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
