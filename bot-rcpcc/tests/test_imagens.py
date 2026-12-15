import asyncio
import io

from PIL import Image

from app import imagens


def _jpeg(w, h, fmt="JPEG"):
    b = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(b, fmt)
    return b.getvalue()


def _tam(d):
    return Image.open(io.BytesIO(d)).size


def _cabe(d):
    w, h = _tam(d)
    return max(w, h) <= imagens.LADO_MAX and w * h <= imagens.PIXELS_MAX


def test_print_comprido_vai_em_partes_sem_perder_resolucao():
    partes = imagens.preparar(_jpeg(1080, 2400), "image/jpeg")
    assert len(partes) == 3
    assert all(_tam(d)[0] == 1080 and _cabe(d) for d, _ in partes)  # mesma largura: nada encolhido
    assert sum(_tam(d)[1] for d, _ in partes) >= 2400  # cobre o print inteiro (com sobra entre as partes)


def test_foto_de_contrato_da_camera_vira_faixas_legiveis():
    partes = imagens.preparar(_jpeg(3000, 4000), "image/jpeg")
    assert 2 <= len(partes) <= imagens.MAX_PEDACOS
    assert all(_tam(d)[0] == imagens.LARGURA_LEITURA and _cabe(d) for d, _ in partes)


def test_imagem_que_ja_cabe_vai_como_veio_e_pequena_e_ampliada():
    d = _jpeg(800, 1200)
    assert imagens.preparar(d, "image/jpeg") == [(d, "image/jpeg")]
    (p, m), = imagens.preparar(_jpeg(300, 200), "image/jpeg")
    assert _tam(p) == (600, 400) and m == "image/jpeg"
    (p, m), = imagens.preparar(_jpeg(4000, 3000), "image/jpeg")  # paisagem grande: uma só, dentro do limite
    assert _cabe(p)


def test_png_transparente_e_arquivo_quebrado():
    b = io.BytesIO()
    Image.new("RGBA", (500, 900), (0, 0, 0, 0)).save(b, "PNG")
    (p, m), = imagens.preparar(b.getvalue(), "image/png")
    assert m in ("image/png", "image/jpeg")
    assert imagens.preparar(b"lixo", "image/jpeg") == [(b"lixo", "image/jpeg")]


def test_blocos_avisam_que_o_print_veio_em_partes():
    bl = imagens.blocos(_jpeg(1080, 2400), "image/jpeg")
    assert bl[0]["type"] == "text" and "3 partes" in bl[0]["text"]
    assert [b["type"] for b in bl[1:]] == ["image"] * 3
    assert [b["type"] for b in imagens.blocos(_jpeg(600, 800), "image/jpeg")] == ["image"]


def test_dani_recebe_o_print_em_partes(monkeypatch):
    from app import digisac, main

    async def baixar(m, tentativas=6):
        return _jpeg(1080, 2400), "image/jpeg"
    monkeypatch.setattr(digisac, "baixar_arquivo", baixar)
    blocos, _ = asyncio.run(main._montar_conteudo([{"id": "1", "type": "image", "contactId": "c"}]))
    assert sum(b["type"] == "image" for b in blocos) == 3
