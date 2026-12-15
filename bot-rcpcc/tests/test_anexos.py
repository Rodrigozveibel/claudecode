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


def test_foto_vem_completa_da_api_mesmo_com_miniatura_no_aviso(monkeypatch):
    monkeypatch.setenv("DIGISAC_API_URL", "https://conta.digisac.app/api/v1")
    config.settings.cache_clear()
    chamadas = {"n": 0}

    def handler(req):
        if req.url.path.endswith("/messages/m2"):
            chamadas["n"] += 1  # na 1ª consulta o Digisac ainda está baixando a foto
            return httpx.Response(200, json={"id": "m2", "data": {"fileDownload": {"isDownloading": chamadas["n"] < 2}},
                                             "file": {"url": "https://cdn.x/completa", "mimetype": "image/jpeg"}})
        if req.url.host == "cdn.x":
            return httpx.Response(200, content=b"\xff\xd8\xff" + req.url.path.encode())
        return httpx.Response(404)

    transporte = httpx.MockTransport(handler)
    original = httpx.AsyncClient
    monkeypatch.setattr(digisac.httpx, "AsyncClient", lambda *a, **k: original(*a, transport=transporte, **k))

    async def sem_espera(_):
        return None
    monkeypatch.setattr(digisac.asyncio, "sleep", sem_espera)
    aviso = {"id": "m2", "type": "image", "file": {"url": "https://cdn.x/miniatura", "mimetype": "image/jpeg"}}
    dados, mime = asyncio.run(digisac.baixar_arquivo(aviso))
    assert dados.endswith(b"/completa") and mime == "image/jpeg" and chamadas["n"] == 2


def test_historico_com_miniatura_recebe_a_foto_original(monkeypatch):
    import base64
    import io
    from PIL import Image
    from app import main

    def jpeg(w, h):
        b = io.BytesIO()
        Image.new("RGB", (w, h), "white").save(b, "JPEG")
        return b.getvalue()
    mini = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(jpeg(72, 72)).decode()}}
    hist = [{"role": "user", "content": [{"type": "text", "text": "segue"}, mini]},
            {"role": "assistant", "content": [{"type": "text", "text": "A imagem chegou pequena"}]}]

    async def listar(cid, n=10):
        return [{"id": "agora", "type": "image", "isFromMe": False}, {"id": "antes", "type": "image", "isFromMe": False},
                {"id": "x", "type": "chat", "isFromMe": True}]

    async def baixar(m, tentativas=6):
        assert m["id"] == "antes"  # a foto desta rodada já vai completa no conteúdo
        return jpeg(910, 1600), "image/jpeg"
    monkeypatch.setattr(digisac, "listar_mensagens", listar)
    monkeypatch.setattr(digisac, "baixar_arquivo", baixar)
    novo, fotos = asyncio.run(main._trocar_miniaturas("c", hist, {"agora"}))
    assert not any(b.get("type") == "image" for m in novo for b in m["content"])
    assert "versão original" in novo[0]["content"][1]["text"]
    assert "miniatura" in fotos[0]["text"] and sum(b["type"] == "image" for b in fotos) == 2  # 910x1600 em 2 partes
    assert asyncio.run(main._trocar_miniaturas("c", novo, set())) == (novo, [])  # só uma vez
