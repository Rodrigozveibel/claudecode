"""Linha de comando.

    python -m orquestrador "texto da demanda"
    python -m orquestrador -f demanda.txt
    echo "texto" | python -m orquestrador
    python -m orquestrador --so-rotear "texto"      # só mostra o plano (barato)
    python -m orquestrador --agente jur_operacao "texto"   # pula o roteador
    python -m orquestrador --listar                 # lista os especialistas
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import agentes


def _ler_demanda(args: argparse.Namespace) -> str:
    if args.arquivo:
        return Path(args.arquivo).read_text(encoding="utf-8")
    if args.demanda:
        return " ".join(args.demanda)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="orquestrador", description="Orquestrador central: hotel + escritório.")
    p.add_argument("demanda", nargs="*", help="texto da demanda")
    p.add_argument("-f", "--arquivo", help="ler a demanda de um arquivo")
    p.add_argument("--agente", help="força um especialista e pula o roteador")
    p.add_argument("--so-rotear", action="store_true", help="mostra o plano sem executar os especialistas")
    p.add_argument("--listar", action="store_true", help="lista os especialistas disponíveis")
    p.add_argument("--sem-registro", action="store_true", help="não grava log nem arquivo de saída")
    args = p.parse_args(argv)

    if args.listar:
        print(agentes.catalogo())
        return 0

    demanda = _ler_demanda(args)
    if not demanda.strip():
        p.error("informe a demanda (texto, -f arquivo ou stdin)")

    import anthropic

    from .orquestrador import processar

    try:
        ex = asyncio.run(
            processar(
                demanda,
                agente=args.agente,
                so_rotear=args.so_rotear,
                registrar=not args.sem_registro,
            )
        )
    except anthropic.AuthenticationError:
        print("Credencial da API inválida ou ausente. Rode `ant auth login` ou defina ANTHROPIC_API_KEY.", file=sys.stderr)
        return 2
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return 2

    print(ex.markdown())
    if ex.arquivos:
        print(f"\nSalvo em: {ex.arquivos['saida']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
