"""Testa as integrações configuradas no .env:  python -m app.diagnostico"""
import asyncio

import httpx

from . import agenda, bacen
from .config import settings


async def main():
    s = settings()
    k = s.anthropic_api_key or ""
    print("Claude key: tamanho", len(k), "| começa com 'sk-ant-':", k.startswith("sk-ant-"),
          "| espaços/aspas nas pontas:", k != k.strip().strip('"').strip("'"))
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get("https://api.anthropic.com/v1/models",
                        headers={"x-api-key": k, "anthropic-version": "2023-06-01"})
        print("Claude API:", r.status_code, "ok" if r.status_code == 200 else r.text[:300])
    tok = s.digisac_token or ""
    print("Digisac URL:", repr(s.digisac_api_url))
    print("Digisac token: tamanho", len(tok),
          "| espaços/aspas nas pontas:", tok != tok.strip().strip('"').strip("'"),
          "| começa com 'Bearer':", tok.lower().startswith("bearer"))
    async with httpx.AsyncClient(base_url=s.digisac_api_url.rstrip("/"),
                                 headers={"Authorization": f"Bearer {s.digisac_token}"}, timeout=20) as c:
        try:
            r = await c.get("/services")
            print("Digisac /services:", r.status_code)
            if r.status_code != 200:
                print("   resposta:", r.text[:400])
            if r.status_code == 200:
                for sv in (r.json().get("data") or r.json() or [])[:20]:
                    print("   conexão:", sv.get("id"), sv.get("name"), sv.get("type"))
            r = await c.get("/departments")
            print("Digisac /departments:", r.status_code)
            if r.status_code != 200:
                print("   resposta:", r.text[:400])
            if r.status_code == 200:
                for d in (r.json().get("data") or r.json() or [])[:20]:
                    print("   departamento:", d.get("id"), d.get("name"))
        except Exception as e:
            print("Digisac ERRO:", e)
    print("BACEN veículo set/2026:", await bacen.taxa_media_bacen("veiculo", "09/2026"))
    print("Agenda Google:", "ok" if agenda.agenda_configurada() else "não configurada (usa fallback)")
    print("Ouvir áudio:", "ok" if s.groq_api_key else "DESLIGADO - falta GROQ_API_KEY (a Dani pede para o lead escrever)")
    print("Responder em áudio:", "ok" if s.elevenlabs_api_key and s.elevenlabs_voice_id else "desligado (opcional)")
    print("Valor mínimo do caso:", s.valor_minimo_caso, "| transfere para advogado acima de:", s.limite_fechamento_whatsapp)


if __name__ == "__main__":
    asyncio.run(main())
