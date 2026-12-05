"""Contabilidade de tokens e custo por chamada e por demanda."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from . import config


@dataclass
class Consumo:
    entrada: int = 0
    saida: int = 0
    cache_leitura: int = 0
    cache_escrita: int = 0
    buscas_web: int = 0

    def somar_usage(self, usage: Any) -> None:
        """Soma um `usage` da resposta da API (objeto do SDK)."""
        if usage is None:
            return
        self.entrada += getattr(usage, "input_tokens", 0) or 0
        self.saida += getattr(usage, "output_tokens", 0) or 0
        self.cache_leitura += getattr(usage, "cache_read_input_tokens", 0) or 0
        self.cache_escrita += getattr(usage, "cache_creation_input_tokens", 0) or 0
        servidor = getattr(usage, "server_tool_use", None)
        if servidor is not None:
            self.buscas_web += getattr(servidor, "web_search_requests", 0) or 0

    def __add__(self, outro: Consumo) -> Consumo:
        return Consumo(
            entrada=self.entrada + outro.entrada,
            saida=self.saida + outro.saida,
            cache_leitura=self.cache_leitura + outro.cache_leitura,
            cache_escrita=self.cache_escrita + outro.cache_escrita,
            buscas_web=self.buscas_web + outro.buscas_web,
        )

    def custo_usd(self, modelo: str = config.MODELO) -> float:
        p = config.PRECOS.get(modelo)
        if p is None:
            return 0.0
        tokens = (
            self.entrada * p["entrada"]
            + self.saida * p["saida"]
            + self.cache_leitura * p["cache_leitura"]
            + self.cache_escrita * p["cache_escrita"]
        ) / 1_000_000
        return round(tokens + self.buscas_web * config.PRECO_BUSCA_WEB, 6)

    def taxa_cache(self) -> float:
        """Fração da entrada servida do cache (0 a 1). Se ficar em zero em
        execuções repetidas, algo está invalidando o prefixo do prompt."""
        total = self.entrada + self.cache_leitura + self.cache_escrita
        return round(self.cache_leitura / total, 3) if total else 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["custo_usd"] = self.custo_usd()
        d["taxa_cache"] = self.taxa_cache()
        return d
