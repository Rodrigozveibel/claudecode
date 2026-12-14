# Vídeos: Reels animados + kit para vídeos gravados

Tudo na identidade R Zveibel Advogados (logo, vermelho e branco). Formato 1080x1920, 30 fps, H.264, pronto para Reels, Stories e anúncios do Meta.

```
out/video/reels/reel-0X-*.mp4        5 Reels animados (26–27 s cada), prontos para postar
out/video/capas/reel-0X-*-capa.png   capa de cada Reel (suba como "capa" ao publicar)
out/video/kit/vinheta-abertura.mp4   1,8 s: abertura com logo, para vídeos gravados
out/video/kit/encerramento.mp4       4,5 s: fechamento com logo, OAB e aviso legal
out/video/kit/tarja-nome.png         tarja com logo e OAB (PNG transparente)
out/video/kit/faixa-r1..r5-*.png     faixa de título de cada roteiro gravado (PNG transparente)
out/video/revisao/                   quadros de conferência (não postar)
```

> ⚠️ A OAB ainda está como `OAB/UF 000.000`. Preencha em `config.json` e rode `node video/render-video.mjs` (cerca de 3 minutos).

---

## 1. Reels animados: como postar

1. Suba o MP4 como Reel e escolha a **capa** correspondente em `out/video/capas/`.
2. **Coloque áudio pelo próprio Instagram** (biblioteca de músicas, volume baixo). Os vídeos saem com trilha muda de propósito: música em alta adicionada no app ajuda no alcance, e assim você não corre risco de direito autoral.
3. Para **anúncio** no Meta Ads, a música da biblioteca do Instagram não pode ser usada. Use a "Coleção de sons" do Gerenciador de Anúncios.
4. Legenda: use as abaixo. A palavra-chave é a mesma dos carrosséis, então as **DMs automáticas de `LEGENDAS-E-DMS.md` servem para os dois formatos**.

| Reel | Palavra-chave | Função |
|---|---|---|
| reel-02-conta-bloqueada | BLOQUEIO | **Melhor para anúncio** (urgência + honorário fixo) |
| reel-01-golpe-pix | PIX | Volume de contatos (exige triagem) |
| reel-04-superendividamento | PLANO | Gancho STF 2026, cliente recorrente |
| reel-03-cartao-rotativo | CARTÃO | Alcance e compartilhamento |
| reel-05-cartao-consignado-rmc | RMC | Só orgânico (Tema 1.414 suspenso) |

### Legendas dos Reels

**reel-01 · PIX**
> O banco é obrigado a devolver o Pix do golpe? Depende, e o detalhe que decide está no seu extrato.
> 💬 Comente PIX e receba o checklist completo no direct.
> Conteúdo informativo. Cada caso exige análise individual. R Zveibel Advogados · OAB/UF 000.000
> #golpedopix #pix #direitobancario #direitodoconsumidor #advogadobancario

**reel-02 · BLOQUEIO**
> Conta bloqueada por dívida? Desde 2024 o juiz não libera sozinho o valor protegido, e o prazo é de 5 dias.
> 💬 Comente BLOQUEIO e receba a lista de documentos no direct.
> Conteúdo informativo. Cada caso exige análise individual. R Zveibel Advogados · OAB/UF 000.000
> #contabloqueada #sisbajud #penhora #direitobancario #advogadobancario

**reel-03 · CARTÃO**
> Sua dívida do rotativo não pode passar do dobro. É lei desde 2024, e quase ninguém confere.
> 💬 Comente CARTÃO e receba o passo a passo no direct.
> Conteúdo informativo. Cada caso exige análise individual. R Zveibel Advogados · OAB/UF 000.000
> #cartaodecredito #rotativo #dividas #direitodoconsumidor #direitobancario

**reel-04 · PLANO**
> As parcelas engolem seu salário? A Lei do Superendividamento existe para isso, e em 2026 o STF incluiu o consignado na conta.
> 💬 Comente PLANO e receba o roteiro para mapear suas dívidas.
> Conteúdo informativo. Cada caso exige análise individual. R Zveibel Advogados · OAB/UF 000.000
> #superendividamento #dividas #consignado #direitodoconsumidor #direitobancario

**reel-05 · RMC**
> Pediu empréstimo e está pagando um cartão que nunca acaba? Confira RMC e RCC no Meu INSS. O STJ ainda vai decidir o tema, então desconfie de quem garante resultado.
> 💬 Comente RMC e receba o passo a passo no direct.
> Conteúdo informativo. Cada caso exige análise individual. R Zveibel Advogados · OAB/UF 000.000
> #rmc #cartaoconsignado #aposentados #inss #direitobancario

---

## 2. Kit para vídeos gravados (você falando para a câmera)

Vídeo com o rosto do advogado gera mais confiança e mais contratos do que texto animado. Os Reels animados servem para manter a frequência; o que fecha caso é **você na câmera**. Grave os roteiros R1–R5 de `LEGENDAS-E-DMS.md` e monte no CapCut (ou no editor do Instagram):

1. **Grave** em pé, celular na vertical, à altura dos olhos, com luz de janela de frente. Até 40 s.
2. **Comece direto no gancho.** Não abra com a vinheta: os 2 primeiros segundos decidem se a pessoa fica. A vinheta pode entrar como transição rápida depois da primeira frase, ou ficar de fora.
3. **Faixa de título** (`faixa-rX-*.png`): sobreponha nos primeiros 3–5 s. Ela fica no topo, fora da área dos botões do Instagram.
4. **Tarja** (`tarja-nome.png`): sobreponha entre 2 s e 6 s. Ela fica no terço inferior, acima da legenda do Reel.
5. **Legendas automáticas** do CapCut, em branco com contorno, no meio da tela.
6. **Feche com `encerramento.mp4`** (4,5 s): logo, OAB e aviso legal. Isso atende ao art. 44 do Código de Ética.

| Roteiro | Faixa |
|---|---|
| R1 · Golpe do Pix | faixa-r1-golpe-pix.png |
| R2 · Conta bloqueada | faixa-r2-conta-bloqueada.png |
| R3 · Rotativo | faixa-r3-cartao.png |
| R4 · Superendividamento | faixa-r4-superendividamento.png |
| R5 · RMC | faixa-r5-rmc.png |

---

## 3. Calendário com vídeo (encaixa no plano dos carrosséis)

| Semana | Seg | Qua | Sex |
|---|---|---|---|
| 1 | Carrossel 02 | Reel animado 02 | **Gravado R2** (bloqueio) |
| 2 | Carrossel 01 | Reel animado 01 | **Gravado R1** (Pix) |
| 3 | Carrossel 04 | Reel animado 04 | **Gravado R4** (superendividamento) |
| 4 | Carrossel 03 + 05 | Reel animado 03 | Reel animado 05 |

Impulsione o vídeo (animado ou gravado) que tiver a **maior retenção média** depois de 72 h. A regra de corte por custo está no README (seção 3).

---

## 4. Editar e gerar de novo

```bash
node video/render-video.mjs              # tudo (cerca de 3 min)
node video/render-video.mjs reel-02      # só um Reel
node video/render-video.mjs --stills     # só os quadros de revisão (segundos)
```

- Textos e tempo de cada cena: `video/reels.mjs`. Tipos de cena: `hook`, `point`, `number` (com contagem), `list`, `split`, `cta`.
- Marca, cores e OAB vêm de `config.json` e `../marca/`. O padrão vermelho e branco é aplicado automaticamente.
- O script avisa se algum texto não couber.
