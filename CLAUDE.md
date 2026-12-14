# Instruções do projeto

## Criativos e qualquer peça visual (regra permanente do cliente)

Sempre que criar um criativo, de qualquer tipo (post, carrossel, story, Reel ou outro vídeo, anúncio, capa, slide, página, PDF, imagem):

1. **Use o logo do escritório R Zveibel Advogados**, que está em `marca/` (SVG vetorial). Fundo vermelho → `rz-horizontal-branco.svg`; fundo branco → `rz-horizontal.svg`.
2. **Padrão branco e vermelho, majoritariamente.** Vermelho `#BF1A2C` e branco `#FFFFFF` dominam. O azul-petróleo `#1A3E51` do logotipo só aparece como cor de texto. Não usar outras cores de destaque.
3. Siga `marca/MARCA.md` (cores, tipografia, aplicação do logo).
4. Toda publicidade do escritório leva nome + nº de inscrição na OAB e segue o Provimento 205/2021 do CFOAB.

Geradores prontos para reaproveitar (já aplicam a marca):
- Imagens (carrossel, post, story): `criativos-bancario/render.mjs`
- Vídeos (Reels animados, capas, vinheta, encerramento, tarjas): `criativos-bancario/video/render-video.mjs`
