"""Proposta de honorários calculada em código. A IA só apresenta; nunca inventa valor.

Modelo do escritório: honorário inicial FIXO (parcelável) + êxito de X% sobre a economia gerada (parcelável).
Dívidas acima do limite não recebem proposta pelo WhatsApp: a conversa passa para um advogado da área bancária.
"""
from __future__ import annotations

import re

from .config import settings


def configurado() -> bool:
    return settings().honorarios_fixo > 0


def abaixo_do_minimo(valor_divida: float | None) -> bool:
    return bool(valor_divida) and valor_divida < settings().valor_minimo_caso


def acima_do_limite(valor_divida: float | None) -> bool:
    return bool(valor_divida) and valor_divida > settings().limite_fechamento_whatsapp


def _brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def valores(validados: dict | None = None) -> tuple[float, int, float]:
    """(inicial, parcelas máximas, % de êxito): os validados pelo advogado para o caso ou os da configuração."""
    s = settings()
    v = validados or {}
    return (float(v.get("fixo") or s.honorarios_fixo), int(v.get("parcelas_max") or s.honorarios_parcelas_max),
            float(v["exito_pct"] if v.get("exito_pct") is not None else s.honorarios_exito_pct))


def calcular(valor_divida: float, validados: dict | None = None) -> dict:
    """validados: honorários que o advogado definiu para este caso (dívida acima do limite). Com eles, o limite
    deixa de valer e a Dani pode apresentar e fechar."""
    s = settings()
    if acima_do_limite(valor_divida) and not validados:
        return {"transferir_para_advogado": True,
                "instrucao": f"Dívida acima de {_brl(s.limite_fechamento_whatsapp)}: NÃO apresente valores nem "
                             "marque reunião. Diga que, pelo tamanho e pela importância do caso, ele vai ser "
                             "conduzido por um advogado da nossa área bancária, que continua com ele aqui mesmo no "
                             "WhatsApp. Confirme o melhor horário para contato e chame transferir_humano (categoria "
                             f"comercial, motivo 'dívida acima de {_brl(s.limite_fechamento_whatsapp)}') com um "
                             "resumo completo: banco, tipo de contrato, valor, se está em dia, urgências, quem decide "
                             "e o horário preferido."}
    if not configurado() and not validados:
        return {"configurado": False,
                "instrucao": "Honorários não configurados. Não cite valores: chame transferir_humano com motivo "
                             "'enviar proposta de honorários'."}
    fixo, n, pct = valores(validados)
    n = max(1, n)
    exito_parc = (f"também pode ser parcelado em até {s.exito_parcelas_max}x" if s.exito_parcelas_max > 1
                  else "também pode ser parcelado, em condições combinadas quando o resultado vier")
    return {
        "configurado": True,
        "transferir_para_advogado": False,
        "validado_pelo_advogado": bool(validados),
        "inicial": {"valor": fixo, "valor_fmt": _brl(fixo), "parcelas_max": n, "valor_parcela_fmt": _brl(fixo / n)},
        "exito": {"pct_sobre_economia": pct, "parcelamento": exito_parc,
                  "definicao_economia": "Economia gerada = valor que o banco cobra hoje MENOS o valor que o cliente efetivamente vai pagar ao final, por acordo ou por decisão judicial.",
                  "exemplo_ilustrativo": "Só para entender o cálculo, sem ser previsão: se o banco cobra R$ 50 mil e "
                                         "ao final o valor a pagar fica em R$ 20 mil, a economia é R$ 30 mil e o êxito "
                                         "é 20% disso, R$ 6 mil. Se não houver economia, não há êxito."},
        "instrucao": "Apresente: honorário inicial (à vista ou parcelado, com estes valores) + êxito de X% sobre a "
                     "economia que for gerada, pago só se houver economia, e que também pode ser parcelado. Se o lead "
                     "perguntar o que é economia, use a definição e o exemplo ilustrativo, deixando claro que é só "
                     "exemplo de cálculo. Nunca estime a economia do caso dele. Termine com 'Vamos começar?'.",
    }


def cpf_valido(cpf: str) -> bool:
    d = re.sub(r"\D", "", cpf or "")
    if len(d) != 11 or d == d[0] * 11:
        return False
    for i in (9, 10):
        soma = sum(int(d[j]) * ((i + 1) - j) for j in range(i))
        if (soma * 10 % 11) % 10 != int(d[i]):
            return False
    return True
