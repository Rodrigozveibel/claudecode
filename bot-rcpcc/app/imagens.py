"""Prepara fotos e prints para a Dani ler.

O modelo reduz toda imagem com mais de ~1,15 megapixel ou lado maior que 1568 px. Um print de celular (1080 x 2400)
ou a foto de um contrato (3000 x 4000) chega encolhido e os números ficam miúdos: a Dani confundia algarismos e
pedia outra foto ao lead. Aqui a imagem é cortada em faixas de cima para baixo, cada uma dentro do limite, sem perder
resolução, com um pedaço repetido entre uma faixa e outra para não cortar uma linha ao meio.
"""
from __future__ import annotations

import io
import logging
import math

log = logging.getLogger("imagens")

LADO_MAX = 1568           # acima disso o modelo reduz a imagem
PIXELS_MAX = 1_150_000    # ... ou acima disso
LARGURA_LEITURA = 1400    # largura boa para ler texto de documento (foto de câmera é reduzida até aqui)
SOBRA = 90                # faixa repetida entre um pedaço e o seguinte
MAX_PEDACOS = 4
QUALIDADE = 90


def _abrir(dados: bytes):
    from PIL import Image, ImageOps
    im = Image.open(io.BytesIO(dados))
    im = ImageOps.exif_transpose(im)  # foto de celular "deitada" fica em pé
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        fundo = Image.new("RGB", im.size, (255, 255, 255))
        fundo.paste(im, mask=im.split()[-1])
        return fundo
    return im if im.mode in ("RGB", "L") else im.convert("RGB")


def medir(dados: bytes) -> tuple[int, int] | None:
    try:
        return _abrir(dados).size
    except Exception:
        return None


def _jpeg(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=QUALIDADE, optimize=True)
    return buf.getvalue()


def _cabe(w: int, h: int) -> bool:
    return max(w, h) <= LADO_MAX and w * h <= PIXELS_MAX


def _faixas(h: int, alt: int) -> list[tuple[int, int]]:
    if h <= alt:
        return [(0, h)]
    n = math.ceil((h - SOBRA) / (alt - SOBRA))
    passo = (h - alt) / (n - 1)
    return [(round(i * passo), round(i * passo) + alt) for i in range(n)]


def preparar(dados: bytes, mime: str) -> list[tuple[bytes, str]]:
    """Devolve as partes (bytes, mime) que vão para o modelo, de cima para baixo. Se não conseguir abrir, devolve a
    imagem como veio (o modelo tenta do jeito antigo)."""
    try:
        from PIL import Image
        im = _abrir(dados)
    except Exception:
        log.warning("Não consegui abrir a imagem (%s, %s bytes); vai como veio", mime, len(dados))
        return [(dados, mime)]
    w, h = im.size
    ampliou = False
    if max(w, h) < 1000:  # imagem pequena (miniatura, print recortado): amplia para o texto não ficar miúdo
        f = min(2.0, LADO_MAX / max(w, h), math.sqrt(PIXELS_MAX / (w * h)))
        if f > 1.15:
            im = im.resize((int(w * f), int(h * f)), Image.LANCZOS)  # int: arredondar para cima estoura o limite
            w, h = im.size
            ampliou = True
    if _cabe(w, h):
        if not ampliou and mime in ("image/jpeg", "image/png"):
            return [(dados, mime)]
        return [(_jpeg(im), "image/jpeg")]
    if w >= h:  # paisagem grande: uma imagem só (o modelo reduz), mas leve o bastante para a API aceitar
        f = min(LADO_MAX / w, math.sqrt(PIXELS_MAX / (w * h)))
        return [(_jpeg(im.resize((int(w * f), int(h * f)), Image.LANCZOS)), "image/jpeg")]
    # retrato (print de celular, foto de página): largura de leitura e faixas de cima para baixo
    largura = min(w, LARGURA_LEITURA)
    while True:
        alt = min(LADO_MAX, PIXELS_MAX // largura)
        h_novo = round(h * largura / w)
        faixas = _faixas(h_novo, alt)
        if len(faixas) <= MAX_PEDACOS or largura <= 700:
            break
        largura = round(largura * 0.9)
    if largura != w:
        im = im.resize((largura, round(h * largura / w)), Image.LANCZOS)
    partes = [(_jpeg(im.crop((0, a, largura, min(b, im.size[1])))), "image/jpeg") for a, b in faixas[:MAX_PEDACOS]]
    log.info("Imagem %sx%s cortada em %s partes de %s px de largura", w, h, len(partes), largura)
    return partes


def blocos(dados: bytes, mime: str) -> list[dict]:
    """Blocos de conteúdo para a API (imagem ou imagens + aviso de que é um print em partes)."""
    import base64
    partes = preparar(dados, mime)
    out: list[dict] = []
    if len(partes) > 1:
        out.append({"type": "text", "text": f"[a imagem é comprida e veio em {len(partes)} partes, de cima para "
                                            "baixo, na resolução original; um pedaço se repete entre uma parte e a "
                                            "seguinte. Leia todas antes de responder.]"})
    for d, m in partes:
        if len(d) > 4_500_000:  # a API recusa imagem acima de 5 MB (só acontece se nem deu para abrir a imagem)
            out.append({"type": "text", "text": "[o lead mandou uma imagem que não pôde ser aberta]"})
            continue
        out.append({"type": "image", "source": {"type": "base64", "media_type": m,
                                                "data": base64.b64encode(d).decode()}})
    return out
