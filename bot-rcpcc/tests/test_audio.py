"""Diagnóstico da transcrição de áudio (Groq e Digisac simulados)."""
import asyncio

import httpx
from fastapi.testclient import TestClient

from app import audio, config, db, digisac


def _cfg(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "au.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "x")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.settings.cache_clear(); db._conn = None


def _groq(monkeypatch, status, texto="olá, quero revisar meu contrato"):
    enviados = []

    async def falso(dados, mime):
        enviados.append((mime, dados[:4]))
        return httpx.Response(status, text=texto)
    monkeypatch.setattr(audio, "_groq", falso)
    return enviados


def test_sem_chave_diz_o_que_falta(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path)
    r = asyncio.run(audio.diagnostico())
    assert r["ok"] is False and "GROQ_API_KEY" in r["problema"]
    assert asyncio.run(audio.transcrever(b"x", "audio/ogg")) is None


def test_chave_recusada_e_chave_boa(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, GROQ_API_KEY="gsk_teste")
    _groq(monkeypatch, 401)
    assert "recusou a chave" in asyncio.run(audio.diagnostico())["problema"]
    enviados = _groq(monkeypatch, 200)
    assert asyncio.run(audio.diagnostico())["ok"] is True and enviados[0] == ("audio/wav", b"RIFF")


def test_endpoint_baixa_o_ultimo_audio_do_contato(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, GROQ_API_KEY="gsk_teste")
    enviados = _groq(monkeypatch, 200)
    from app import main

    async def listar(cid, n): return [{"id": "m2", "type": "chat", "text": "oi"},
                                      {"id": "m1", "type": "audio", "isFromMe": False}]
    async def baixar(m, tentativas=6): return (b"OggS...", "audio/ogg")
    monkeypatch.setattr(digisac, "listar_mensagens", listar)
    monkeypatch.setattr(digisac, "baixar_arquivo", baixar)
    r = TestClient(main.app).get("/teste-audio?secret=x&contact_id=c1").json()
    assert r["ok"] and r["mime"] == "audio/ogg" and "revisar" in r["transcricao"]
    assert enviados == [("audio/ogg", b"OggS")]
    assert TestClient(main.app).get("/teste-audio?secret=errado").status_code == 403


def test_aceita_o_nome_grok_e_identifica_o_tipo_da_chave(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, GROK_API_KEY="xai-abc")
    from app import main
    assert config.settings().groq_api_key == "xai-abc"
    monkeypatch.delenv("GROK_API_KEY"); config.settings.cache_clear()
    monkeypatch.setenv("GROK_API_KEY", "")
    monkeypatch.setenv("OUTRA", "xai-123")
    r = TestClient(main.app).get("/teste-audio?secret=x").json()
    assert r["variaveis_parecidas"] == {"GROK_API_KEY": "vazia", "OUTRA": "chave do Grok/xAI (xai-): serviço errado, não transcreve áudio"}
    assert "xai-123" not in str(r)


def test_exemplo_colado_inteiro_vira_so_a_chave_e_erro_nao_mostra_chave(monkeypatch, tmp_path):
    colado = ('curl https://api.groq.com/openai/v1/chat/completions -s \\\n-H "Content-Type: application/json" \\\n'
              '-H "Authorization: Bearer gsk_ABC123def" \\\n-d \'{"model": "x"}\'')
    _cfg(monkeypatch, tmp_path, GROK_API_KEY=colado)
    assert config.settings().groq_api_key == "gsk_ABC123def"

    async def quebra(dados, mime):
        raise httpx.ConnectError("Illegal header value b'Bearer gsk_ABC123def'")
    monkeypatch.setattr(audio, "_groq", quebra)
    r = asyncio.run(audio.diagnostico())
    assert r["ok"] is False and "ABC123def" not in r["problema"] and "***" in r["problema"]


def test_frase_fantasma_do_whisper_vira_audio_nao_entendido(monkeypatch, tmp_path):
    _cfg(monkeypatch, tmp_path, GROQ_API_KEY="gsk_teste")
    for fantasma in ("Legenda Adriana Zanotto", "Legendas pela comunidade Amara.org", "Obrigado por assistir!"):
        _groq(monkeypatch, 200, fantasma)
        assert asyncio.run(audio.transcrever(b"x", "audio/ogg")) is None, fantasma
    _groq(monkeypatch, 200, "Oi, quero saber da revisão do meu financiamento, obrigado")
    assert "financiamento" in asyncio.run(audio.transcrever(b"x", "audio/ogg"))
