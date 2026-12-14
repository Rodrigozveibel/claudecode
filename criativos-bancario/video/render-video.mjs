// Gera os Reels animados, as capas e o kit para vídeos gravados.
//   node video/render-video.mjs            -> tudo
//   node video/render-video.mjs reel-02    -> só os Reels cujo slug contém "reel-02"
//   node video/render-video.mjs --stills   -> só quadros de revisão (sem MP4)
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { reels, faixas } from './reels.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const cfg = JSON.parse(readFileSync(path.join(root, 'config.json'), 'utf8'));
const c = cfg.cores;
const OUT = path.join(root, 'out', 'video');
const FPS = 30;
const W = 1080, H = 1920;
const args = process.argv.slice(2);
const STILLS = args.includes('--stills');
const filter = args.find((a) => !a.startsWith('--'));

const logo = (k) => 'file://' + path.resolve(root, cfg.logos[k]);
const font = (pkg, file) => 'file://' + path.join(root, 'node_modules/@fontsource', pkg, 'files', file);
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const md = (s) => esc(s).replace(/\*(.+?)\*/g, '<em>$1</em>');

const fontFaces = [
  ['Playfair Display', 'playfair-display', [700, 800, 900], ['normal', 'italic']],
  ['Inter', 'inter', [400, 500, 600, 700, 800], ['normal']],
].flatMap(([fam, pkg, ws, st]) => ws.flatMap((w) => st.map((s) =>
  `@font-face{font-family:'${fam}';font-weight:${w};font-style:${s};src:url('${font(pkg, `${pkg}-latin-${w}-${s}.woff2`)}') format('woff2');}`))).join('\n');

const EASE = 'cubic-bezier(.2,.8,.2,1)';
const anim = (name, dur, at, ease = EASE) => `animation:${name} ${dur}s ${ease} ${at.toFixed(3)}s both;`;

const css = `
${fontFaces}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:${W}px;height:${H}px;overflow:hidden;background:${c.vermelho}}
.stage{position:relative;width:${W}px;height:${H}px;overflow:hidden;font-family:'Inter',sans-serif;-webkit-font-smoothing:antialiased}
.scene{position:absolute;inset:0;padding:230px 130px 420px 96px;display:flex;flex-direction:column;overflow:hidden}
.red{background:${c.vermelho};color:#fff}
.white{background:#fff;color:${c.texto}}
em{font-style:italic}
.red em{color:${c.rosaClaro}}
.white em{color:${c.vermelho}}
.white h2 em{color:${c.texto}}
.head{display:flex;align-items:center;justify-content:space-between;height:64px;position:relative;z-index:2}
.slogo{height:60px;display:block}
.tag{display:flex;align-items:center;gap:14px;font-weight:700;font-size:26px;letter-spacing:.16em;text-transform:uppercase}
.tag i{width:14px;height:14px;display:block}
.red .tag i{background:#fff} .white .tag i{background:${c.vermelho}}
.content{flex:1;display:flex;flex-direction:column;justify-content:center;min-height:0;overflow:hidden;position:relative;z-index:2}
.wm{position:absolute;right:-180px;bottom:260px;width:900px;opacity:.09;z-index:1}
.bar{position:absolute;left:0;top:0;bottom:0;width:18px;background:${c.vermelho};transform-origin:top;z-index:1}
h1{font-family:'Playfair Display',serif;font-weight:800;font-size:128px;line-height:1.04;letter-spacing:-.01em}
h1 .w{display:inline-block}
h2{font-family:'Playfair Display',serif;font-weight:800;font-size:104px;line-height:1.08;letter-spacing:-.01em}
.white h2{color:${c.vermelho}}
.kicker{font-weight:700;font-size:30px;letter-spacing:.16em;text-transform:uppercase;margin-bottom:30px}
.white .kicker{color:${c.textoSuave}} .red .kicker{color:${c.rosaClaro}}
.body{font-size:58px;line-height:1.36;margin-top:44px}
.source{margin-top:44px;font-size:28px;font-weight:500;display:flex;align-items:center;gap:14px}
.source::before{content:'';width:30px;height:2px;background:currentColor;opacity:.7}
.white .source{color:${c.textoSuave}} .red .source{color:rgba(255,255,255,.78)}
.num{font-family:'Playfair Display',serif;font-weight:900;line-height:.95;letter-spacing:-.02em;color:#fff;white-space:nowrap;align-self:flex-start;max-width:100%}
.unit{font-family:'Playfair Display',serif;font-weight:700;font-style:italic;font-size:80px;color:${c.rosaClaro};margin-top:6px}
.label{font-size:58px;line-height:1.3;font-weight:600;margin-top:40px}
.rows{display:flex;flex-direction:column;gap:34px;margin-top:56px}
.row{display:flex;align-items:center;gap:32px;font-size:54px;font-weight:600;line-height:1.2}
.box{flex:none;width:64px;height:64px;border-radius:12px;background:${c.vermelho};display:flex;align-items:center;justify-content:center}
.box::after{content:'';width:17px;height:32px;border:solid #fff;border-width:0 7px 7px 0;transform:rotate(45deg) translate(-2px,-4px)}
.card{border-radius:22px;padding:38px 42px;background:${c.fundoSuave};border-left:14px solid;margin-top:40px}
.card.yes{border-color:${c.vermelho}} .card.no{border-color:${c.texto}}
.card h3{font-size:38px;font-weight:800;letter-spacing:.02em;margin-bottom:18px;display:flex;align-items:center;gap:16px}
.card.yes h3{color:${c.vermelho}} .card.no h3{color:${c.texto}}
.card h3 span{width:50px;height:50px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;color:#fff;font-size:28px}
.card.yes h3 span{background:${c.vermelho}} .card.no h3 span{background:${c.texto}}
.card p{font-size:48px;line-height:1.3;margin-top:12px;padding-left:34px;position:relative}
.card p::before{content:'';position:absolute;left:0;top:26px;width:12px;height:12px;border-radius:50%;background:currentColor;opacity:.45}
.say{font-size:42px;font-weight:600;color:rgba(255,255,255,.88)}
.bubble{align-self:flex-start;position:relative;background:#fff;color:${c.vermelho};border-radius:40px;padding:34px 64px 46px;margin-top:30px;
  font-family:'Playfair Display',serif;font-weight:900;line-height:1;transform-origin:20% 100%}
.bubble::after{content:'';position:absolute;left:80px;bottom:-38px;border:20px solid transparent;border-top:22px solid #fff;border-left:24px solid #fff}
.promise{font-size:56px;line-height:1.3;margin-top:84px}
.disc{font-size:30px;line-height:1.4;color:rgba(255,255,255,.8);margin-top:56px}
.sign{display:flex;align-items:flex-end;justify-content:space-between;margin-top:70px}
.sign img{height:74px}
.sign div{font-size:28px;text-align:right;line-height:1.4;color:rgba(255,255,255,.9)}

@keyframes wipe{from{clip-path:inset(100% 0 0 0)}to{clip-path:inset(0 0 0 0)}}
@keyframes rise{from{opacity:0;transform:translateY(60px)}to{opacity:1;transform:none}}
@keyframes word{from{opacity:0;transform:translateY(40px) scale(.96)}to{opacity:1;transform:none}}
@keyframes fade{from{opacity:0}to{opacity:1}}
@keyframes pop{0%{opacity:0;transform:scale(.4)}65%{opacity:1;transform:scale(1.07)}100%{opacity:1;transform:scale(1)}}
@keyframes grow{from{transform:scaleY(0)}to{transform:scaleY(1)}}
@keyframes drift{from{transform:scale(1) translate(0,0)}to{transform:scale(1.1) translate(-30px,-40px)}}
@keyframes reveal{from{clip-path:inset(0 100% 0 0);transform:scale(.94)}to{clip-path:inset(0 0 0 0);transform:scale(1)}}
`;

function words(text, t0, step = 0.09) {
  // Divide o título em palavras animadas, preservando espaços, pontuação e trechos em destaque.
  let k = 0;
  const animWords = (str) => str.split(/(\s+)/).map((tok) =>
    /^\s*$/.test(tok) ? tok : `<span class="w" style="${anim('word', 0.5, t0 + step * k++)}">${esc(tok)}</span>`).join('');
  return text.split(/(\*[^*]+\*)/).filter(Boolean)
    .map((p) => (p.startsWith('*') ? `<em>${animWords(p.slice(1, -1))}</em>` : animWords(p))).join('');
}

const head = (theme, tag, T) => `<div class="head" style="${anim('fade', 0.4, T + 0.15)}">
  <img class="slogo" src="${logo(theme === 'red' ? 'horizontalBranco' : 'horizontal')}"><div class="tag"><i></i>${esc(tag)}</div></div>`;

function numSize(cena) {
  const txt = (cena.prefix || '') + cena.to.toLocaleString('pt-BR');
  const n = txt.replace(/\s/g, '').length;
  return n <= 2 ? 400 : n <= 3 ? 320 : n <= 5 ? 260 : 210;
}

function sceneHTML(cena, reel, T, z) {
  const theme = { hook: 'red', number: 'red', cta: 'red' }[cena.type] || 'white';
  const d = cena.d;
  let inner = '';
  switch (cena.type) {
    case 'hook':
      inner = `<h1>${words(cena.title, T + (z === 0 ? 0 : 0.25), 0.075)}</h1>`;
      break;
    case 'point':
      inner = `<div class="kicker" style="${anim('rise', 0.5, T + 0.3)}">${esc(cena.kicker)}</div>
        <h2 style="${anim('rise', 0.6, T + 0.45)}">${md(cena.title)}</h2>
        ${cena.body ? `<div class="body" style="${anim('rise', 0.6, T + 0.95)}">${md(cena.body)}</div>` : ''}
        ${cena.source ? `<div class="source" style="${anim('fade', 0.5, T + 1.4)}">${esc(cena.source)}</div>` : ''}`;
      break;
    case 'number': {
      const start = T + 0.45;
      inner = `<div class="kicker" style="${anim('rise', 0.5, T + 0.3)}">${esc(cena.kicker)}</div>
        <div class="num" style="font-size:${numSize(cena)}px;${anim('pop', 0.6, start)}" data-to="${cena.to}" data-start="${start}" data-dur="1.1" data-prefix="${esc(cena.prefix || '')}">${esc((cena.prefix || '') + cena.to.toLocaleString('pt-BR'))}</div>
        <div class="unit" style="${anim('rise', 0.5, T + 0.9)}">${esc(cena.unit)}</div>
        <div class="label" style="${anim('rise', 0.6, T + 1.3)}">${md(cena.label)}</div>
        ${cena.source ? `<div class="source" style="${anim('fade', 0.5, T + 1.8)}">${esc(cena.source)}</div>` : ''}`;
      break;
    }
    case 'list':
      inner = `<h2 style="${anim('rise', 0.6, T + 0.3)}">${md(cena.title)}</h2><div class="rows">${cena.items
        .map((it, k) => `<div class="row" style="${anim('rise', 0.5, T + 0.9 + k * 0.55)}"><div class="box"></div><div>${md(it)}</div></div>`).join('')}</div>`;
      break;
    case 'split':
      inner = `<h2 style="${anim('rise', 0.6, T + 0.3)}">${md(cena.title)}</h2>
        <div class="card yes" style="${anim('rise', 0.6, T + 0.9)}"><h3><span>✓</span>${esc(cena.yesLabel || 'Pode responder')}</h3>${cena.yes.map((x) => `<p>${md(x)}</p>`).join('')}</div>
        <div class="card no" style="${anim('rise', 0.6, T + 2.6)}"><h3><span>✕</span>${esc(cena.noLabel || 'Não responde')}</h3>${cena.no.map((x) => `<p>${md(x)}</p>`).join('')}</div>
        ${cena.source ? `<div class="source" style="${anim('fade', 0.5, T + 3.2)}">${esc(cena.source)}</div>` : ''}`;
      break;
    case 'cta': {
      const kw = cena.keyword;
      const size = kw.length <= 4 ? 210 : kw.length <= 6 ? 170 : 140;
      inner = `<div class="say" style="${anim('rise', 0.5, T + 0.3)}">Comente a palavra</div>
        <div class="bubble" style="font-size:${size}px;${anim('pop', 0.6, T + 0.55)}">${esc(kw)}</div>
        <div class="promise" style="${anim('rise', 0.6, T + 1.15)}">${md(cena.promise)}</div>
        <div class="disc" style="${anim('fade', 0.5, T + 1.7)}">Conteúdo informativo. Cada caso exige análise individual.</div>
        <div class="sign" style="${anim('fade', 0.5, T + 1.9)}"><img src="${logo('horizontalBranco')}"><div>${esc(cfg.area)}<br>${esc(cfg.oab)}</div></div>`;
      break;
    }
  }
  const deco = theme === 'red'
    ? `<img class="wm" src="${logo('monogramaBranco')}" style="${anim('drift', d + 0.6, T, 'linear')}">`
    : `<div class="bar" style="${anim('grow', 0.7, T + 0.2)}"></div>`;
  const enter = z === 0 ? '' : anim('wipe', 0.55, T, 'cubic-bezier(.77,0,.18,1)');
  const headHTML = cena.type === 'cta' ? '' : head(theme, reel.tag, T);
  return `<section class="scene ${theme}" style="z-index:${z};${enter}">${deco}${headHTML}<div class="content">${inner}</div></section>`;
}

const doc = (body) => `<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><style>${css}</style></head><body><div class="stage">${body}</div>
<script>
const ease = (x) => 1 - Math.pow(1 - x, 3);
window.__seek = (t) => {
  for (const a of document.getAnimations()) { a.pause(); a.currentTime = t * 1000; }
  for (const el of document.querySelectorAll('[data-to]')) {
    const p = Math.min(1, Math.max(0, (t - +el.dataset.start) / +el.dataset.dur));
    el.textContent = el.dataset.prefix + Math.round(+el.dataset.to * ease(p)).toLocaleString('pt-BR');
  }
};
window.__fit = () => {
  for (const el of document.querySelectorAll('.num')) {
    let fs = parseFloat(el.style.fontSize);
    while (el.scrollWidth > el.parentElement.clientWidth && fs > 80) { fs *= 0.96; el.style.fontSize = fs + 'px'; }
  }
};
window.__overflow = () => [...document.querySelectorAll('.content')].map((c, i) => c.scrollHeight - c.clientHeight > 1 ? i + 1 : 0).filter(Boolean);
</script></body></html>`;

function reelHTML(reel) {
  let T = 0;
  const scenes = reel.cenas.map((cena, z) => { const h = sceneHTML(cena, reel, T, z); T += cena.d; return h; });
  return { html: doc(scenes.join('\n')), dur: T };
}

const TMP = path.join(root, '.render-video-tmp');
mkdirSync(TMP, { recursive: true });

async function load(page, html, name) {
  const f = path.join(TMP, name + '.html');
  writeFileSync(f, html);
  await page.goto('file://' + f, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => Promise.all([...document.images].map((im) => im.decode().catch(() => {}))));
}

function encoder(file) {
  const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'mjpeg', '-i', '-',
    '-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=44100', '-shortest',
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p', '-profile:v', 'high', '-r', String(FPS),
    '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', file], { stdio: ['pipe', 'inherit', 'inherit'] });
  const done = new Promise((res, rej) => ff.on('close', (code) => (code === 0 ? res() : rej(new Error('ffmpeg ' + code)))));
  return {
    write: (buf) => new Promise((res) => (ff.stdin.write(buf) ? res() : ff.stdin.once('drain', res))),
    end: () => { ff.stdin.end(); return done; },
  };
}

async function record(page, dur, file) {
  const enc = encoder(file);
  const frames = Math.round(dur * FPS);
  for (let i = 0; i < frames; i++) {
    await page.evaluate((t) => window.__seek(t), i / FPS);
    await enc.write(await page.screenshot({ type: 'jpeg', quality: 93 }));
  }
  await enc.end();
}

async function still(page, t, file) {
  await page.evaluate((tt) => window.__seek(tt), t);
  await page.screenshot({ path: file });
}

// ---------- capas e peças estáticas do kit ----------
const staticCSS = `.cover{position:absolute;inset:0;background:${c.vermelho};color:#fff;padding:0 110px;display:flex;flex-direction:column;justify-content:center}
.cover .tag{margin-bottom:46px}.cover h1{font-size:118px}.cover .sign{position:absolute;left:110px;right:110px;bottom:300px;margin:0}
.cover .wm{bottom:200px;opacity:.09}
.lower{position:absolute;left:70px;right:70px;bottom:470px;background:#fff;border-radius:26px;padding:34px 40px 34px 44px;border-left:16px solid ${c.vermelho};
  box-shadow:0 18px 50px rgba(0,0,0,.25);display:flex;align-items:center;gap:34px}
.lower img{height:96px}.lower .l1{font-family:'Playfair Display',serif;font-weight:800;font-size:46px;color:${c.vermelho};line-height:1.1}
.lower .l2{font-size:30px;color:${c.texto};margin-top:8px;font-weight:500}
.band{position:absolute;left:70px;right:70px;top:240px;background:${c.vermelho};border-radius:26px;padding:34px 44px 40px;color:#fff;box-shadow:0 18px 50px rgba(0,0,0,.25)}
.band .tag{margin-bottom:16px;font-size:24px}.band .tag i{background:#fff}
.band h2{color:#fff;font-size:76px}.band h2 em{color:${c.rosaClaro}}`;

const capaHTML = (reel) => doc(`<style>${staticCSS}</style><div class="cover"><img class="wm" src="${logo('monogramaBranco')}">
  <div class="tag" style="position:relative;z-index:2"><i style="background:#fff"></i>${esc(reel.tag)}</div><h1 style="position:relative;z-index:2">${md(reel.capa)}</h1>
  <div class="sign" style="z-index:2"><img src="${logo('horizontalBranco')}"><div>${esc(cfg.area)}<br>${esc(cfg.oab)}</div></div></div>`);

const tarjaHTML = () => doc(`<style>${staticCSS} html,body{background:transparent!important}</style>
  <div class="lower"><img src="${logo('monograma')}"><div><div class="l1">${esc(cfg.marca)}</div><div class="l2">${esc(cfg.area)} · ${esc(cfg.oab)}</div></div></div>`);

const faixaHTML = (f) => doc(`<style>${staticCSS} html,body{background:transparent!important}</style>
  <div class="band"><div class="tag"><i></i>${esc(f.tag)}</div><h2>${md(f.title)}</h2></div>`);

const aberturaHTML = () => doc(`<section class="scene red" style="justify-content:center;align-items:center;padding:0">
  <img class="wm" src="${logo('monogramaBranco')}" style="${anim('drift', 2.2, 0, 'linear')}">
  <img src="${logo('horizontalBranco')}" style="width:820px;position:relative;z-index:2;${anim('reveal', 0.9, 0.1, 'cubic-bezier(.77,0,.18,1)')}">
  <div style="position:relative;z-index:2;margin-top:54px;font-size:34px;font-weight:600;letter-spacing:.2em;text-transform:uppercase;${anim('rise', 0.5, 0.8)}">${esc(cfg.area)}</div></section>`);

const encerramentoHTML = () => doc(`<section class="scene red" style="justify-content:center;padding:0 110px">
  <img class="wm" src="${logo('monogramaBranco')}" style="${anim('drift', 4.6, 0, 'linear')}">
  <div style="position:relative;z-index:2">
  <h2 style="color:#fff;font-size:96px;${anim('rise', 0.6, 0.2)}">Siga para entender <em style="color:${c.rosaClaro}">seus direitos</em> bancários.</h2>
  <img src="${logo('horizontalBranco')}" style="width:640px;margin-top:90px;display:block;${anim('reveal', 0.8, 0.8, 'cubic-bezier(.77,0,.18,1)')}">
  <div style="font-size:32px;line-height:1.5;margin-top:40px;color:rgba(255,255,255,.9);${anim('fade', 0.5, 1.4)}">${esc(cfg.area)} · ${esc(cfg.oab)}<br>Conteúdo informativo. Cada caso exige análise individual.</div>
  </div></section>`);

// ---------- execução ----------
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
for (const d of ['reels', 'capas', 'kit', 'revisao']) mkdirSync(path.join(OUT, d), { recursive: true });
const report = [];

const selected = reels.filter((r) => !filter || r.slug.includes(filter));
await Promise.all([0, 1].map(async (lane) => {
  const page = await ctx.newPage();
  for (const reel of selected.filter((_, i) => i % 2 === lane)) {
    const { html, dur } = reelHTML(reel);
    await load(page, html, reel.slug);
    await page.evaluate(() => { window.__seek(999); window.__fit(); });
    const ov = await page.evaluate(() => window.__overflow());
    if (ov.length) report.push(`${reel.slug}: cena(s) ${ov.join(', ')} transbordando`);
    // quadros de revisão: final de cada cena
    let T = 0;
    for (const [k, cena] of reel.cenas.entries()) {
      T += cena.d;
      await still(page, T - 0.05, path.join(OUT, 'revisao', `${reel.slug}-cena${k + 1}.png`));
    }
    if (!STILLS) {
      const t0 = Date.now();
      await record(page, dur, path.join(OUT, 'reels', `${reel.slug}.mp4`));
      console.log(`${reel.slug}.mp4  ${dur.toFixed(1)}s  (${((Date.now() - t0) / 1000).toFixed(0)}s para renderizar)`);
    }
    await load(page, capaHTML(reel), reel.slug + '-capa');
    await page.screenshot({ path: path.join(OUT, 'capas', `${reel.slug}-capa.png`) });
  }
  await page.close();
}));

if (!filter) {
  const page = await ctx.newPage();
  await load(page, tarjaHTML(), 'tarja');
  await page.screenshot({ path: path.join(OUT, 'kit', 'tarja-nome.png'), omitBackground: true });
  for (const f of faixas) {
    await load(page, faixaHTML(f), f.slug);
    await page.screenshot({ path: path.join(OUT, 'kit', `${f.slug}.png`), omitBackground: true });
  }
  await load(page, aberturaHTML(), 'abertura');
  await still(page, 99, path.join(OUT, 'revisao', 'kit-abertura.png'));
  await load(page, encerramentoHTML(), 'encerramento');
  await still(page, 99, path.join(OUT, 'revisao', 'kit-encerramento.png'));
  if (!STILLS) {
    await load(page, aberturaHTML(), 'abertura');
    await record(page, 1.8, path.join(OUT, 'kit', 'vinheta-abertura.mp4'));
    await load(page, encerramentoHTML(), 'encerramento');
    await record(page, 4.5, path.join(OUT, 'kit', 'encerramento.mp4'));
  }
  await page.close();
}

await browser.close();
console.log(report.length ? 'AVISOS:\n' + report.join('\n') : 'OK: nenhum texto transbordando.');
