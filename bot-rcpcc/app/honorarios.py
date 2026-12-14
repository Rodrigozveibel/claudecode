"""Proposta de honorários calculada em código. A IA só apresenta; nunca inventa valor.

Modelo do escritório: honorário inicial por FAIXA de dívida (até R$ 20 mil: R$ 1.970; até R$ 30 mil: R$ 2.470), à
vista ou com 30% de entrada + 5 parcelas, mais êxito de 30% sobre a economia gerada (parcelável).
Dívidas acima do limite: o advogado valida os honorários do caso (validacao.py).
"""
from __future__ import annotations

import re

from .config import settings


def faixas() -> list[tuple[float, float]]:
    """[(teto da dívida, honorário inicial)] em ordem crescente, da configuração "20000:1970;30000:2470"."""
    out = []
    for parte in (settings().honorarios_faixas or "").split(";"):
        teto, _, valor = parte.partition(":")
        try:
            out.append((float(teto), float(valor)))
        except ValueError:
            continue
    return sorted(out)


def inicial_padrao(valor_divida: float | None) -> float:
    fx = faixas()
    if not fx:
        return settings().honorarios_fixo
    return next((valor for teto, valor in fx if (valor_divida or 0) <= teto), fx[-1][1])


def configurado() -> bool:
    return bool(faixas()) or settings().honorarios_fixo > 0


def abaixo_do_minimo(valor_divida: float | None) -> bool:
    return bool(valor_divida) and valor_divida < settings().valor_minimo_caso


def acima_do_limite(valor_divida: float | None) -> bool:
    return bool(valor_divida) and valor_divida > settings().limite_fechamento_whatsapp


def _brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def plano(valor_divida: float | None = None, validados: dict | None = None) -> dict:
    """Honorários do caso: {fixo, entrada_pct, parcelas, exito_pct}. validados: os que o advogado definiu (dívida
    acima do limite); sem eles, a faixa da dívida e o padrão do escritório."""
    s = settings()
    v = validados or {}
    if not v:
        return {"fixo": inicial_padrao(valor_divida), "entrada_pct": s.honorarios_entrada_pct,
                "parcelas": s.honorarios_parcelas, "exito_pct": s.honorarios_exito_pct}
    return {"fixo": float(v.get("fixo") or inicial_padrao(valor_divida)),
            "entrada_pct": float(v.get("entrada_pct") or 0),  # validação antiga, sem entrada: parcelas iguais
            "parcelas": int(v.get("parcelas") or v.get("parcelas_max") or s.honorarios_parcelas),
            "exito_pct": float(v["exito_pct"] if v.get("exito_pct") is not None else s.honorarios_exito_pct)}


def parcelamento(p: dict, n: int | None = None) -> dict:
    """Parcelado: entrada + n parcelas iguais do saldo (a entrada absorve os centavos, o total fecha exato).
    Sem entrada (validação antiga): n parcelas iguais."""
    n = max(1, int(n or p["parcelas"]))
    if not p["entrada_pct"]:
        return {"entrada": 0.0, "n": n, "parcela": round(p["fixo"] / n, 2)}
    parcela = round(p["fixo"] * (1 - p["entrada_pct"] / 100) / n, 2)
    return {"entrada": round(p["fixo"] - parcela * n, 2), "n": n, "parcela": parcela}


def texto_inicial(p: dict) -> str:
    """Ex.: 'R$ 1.970,00 à vista ou 30% de entrada (R$ 591,00) + 5x de R$ 275,80'."""
    pc = parcelamento(p)
    if p["entrada_pct"]:
        return (f"{_brl(p['fixo'])} à vista ou {p['entrada_pct']:g}% de entrada ({_brl(pc['entrada'])}) + "
                f"{pc['n']}x de {_brl(pc['parcela'])}")
    if pc["n"] > 1:
        return f"{_brl(p['fixo'])} à vista ou em até {pc['n']}x de {_brl(pc['parcela'])}"
    return f"{_brl(p['fixo'])} à vista"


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
    p = plano(valor_divida, validados)
    pc = parcelamento(p)
    pct = p["exito_pct"]
    exito_parc = (f"também pode ser parcelado em até {s.exito_parcelas_max}x" if s.exito_parcelas_max > 1
                  else "também pode ser parcelado, em condições combinadas quando o resultado vier")
    return {
        "configurado": True,
        "transferir_para_advogado": False,
        "validado_pelo_advogado": bool(validados),
        "inicial": {"valor": p["fixo"], "valor_fmt": _brl(p["fixo"]), "entrada_pct": p["entrada_pct"],
                    "entrada_fmt": _brl(pc["entrada"]), "parcelas": pc["n"],
                    "valor_parcela_fmt": _brl(pc["parcela"]), "texto": texto_inicial(p)},
        "exito": {"pct_sobre_economia": pct, "parcelamento": exito_parc,
                  "definicao_economia": "Economia gerada = valor que o banco cobra hoje MENOS o valor que o cliente efetivamente vai pagar ao final, por acordo ou por decisão judicial.",
                  "exemplo_ilustrativo": "Só para entender o cálculo, sem ser previsão: se o banco cobra R$ 50 mil e "
                                         "ao final o valor a pagar fica em R$ 20 mil, a economia é R$ 30 mil e o êxito "
                                         f"é {pct:g}% disso, {_brl(30000 * pct / 100)}. Se não houver economia, não há "
                                         "êxito."},
        "instrucao": "Apresente: honorário inicial exatamente como em inicial.texto (à vista, ou a entrada mais as "
                     "parcelas) + êxito de X% sobre a economia que for gerada, pago só se houver economia, e que "
                     "também pode ser parcelado. Se o lead perguntar o que é economia, use a definição e o exemplo "
                     "ilustrativo, deixando claro que é só exemplo de cálculo. Nunca estime a economia do caso dele. "
                     "Termine com 'Vamos começar?'.",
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
