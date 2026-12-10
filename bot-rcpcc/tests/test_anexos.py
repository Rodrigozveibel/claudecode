import asyncio

import httpx

from app import config, digisac


def test_encontra_url_em_qualquer_formato():
    assert digisac._url_arquivo({"file": {"url": "https://x/a.pdf", "mimetype": "application/pdf"}}) == \
        ("https://x/a.pdf", "application/pdf")
    assert digisac._url_arquivo({"data": {"file": {"publicUrl": "https://x/b.ogg"}}})[0] == "https://x/b.ogg"
    assert digisac._url_arquivo({"files": [{"name": "c"}, {"downloadUrl": "https://x/c.jpg"}]})[0] == "https://x/c.jpg"
    assert digisac._url_arquivo({"files": None, "text": "oi"}) == (None, None)


def test_tipo_pelos_bytes():
    assert digisac._mime_pelos_bytes(b"%PDF-1.7 ...") == "application/pdf"
    assert digisac._mime_pelos_bytes(b"OggS\x00\x02") == "audio/ogg"
    assert digisac._mime_pelos_bytes(b"\xff\xd8\xff\xe0") == "image/jpeg"


def test_espera_o_digisac_terminar_de_baixar(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGISAC_API_URL", "https://conta.digisac.app/api/v1")
    config.settings.cache_clear()
    chamadas = {"n": 0}

    def handler(req):
        if req.url.path.endswith("/messages/m1"):
            chamadas["n"] += 1
            if chamadas["n"] < 3:  # nas duas primeiras consultas o arquivo ainda não existe
                return httpx.Response(200, json={"id": "m1", "file": None})
            return httpx.Response(200, json={"id": "m1", "file": {"url": "https://cdn.x/arquivo"}})
        if req.url.host == "cdn.x":
            return httpx.Response(200, content=b"%PDF-1.4 conteudo", headers={"content-type": "application/octet-stream"})
        return httpx.Response(404)

    transporte = httpx.MockTransport(handler)
    original = httpx.AsyncClient
    monkeypatch.setattr(digisac.httpx, "AsyncClient", lambda *a, **k: original(*a, transport=transporte, **k))

    async def sem_espera(_):
        return None
    monkeypatch.setattr(digisac.asyncio, "sleep", sem_espera)
    dados, mime = asyncio.run(digisac.baixar_arquivo({"id": "m1", "type": "document"}))
    assert dados.startswith(b"%PDF") and mime == "application/pdf" and chamadas["n"] == 3
