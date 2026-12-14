// Gera os PNGs dos criativos: node render.mjs
// Edite config.json (marca, OAB, cores) e content.mjs (textos) e rode de novo.
import { createRequire } from 'node:module';
import { readFileSync, writeFileSync, mkdirSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { carrosseis, posts, stories } from './content.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');

const dir = path.dirname(fileURLToPath(import.meta.url));
const cfg = JSON.parse(readFileSync(path.join(dir, 'config.json'), 'utf8'));
const c = cfg.cores;
const OUT = path.join(dir, 'out');
const TMP = path.join(dir, '.render-tmp.html');
const font = (pkg, file) => 'file://' + path.join(dir, 'node_modules/@fontsource', pkg, 'files', file);

const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const md = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\*(.+?)\*/g, '<em>$1</em>');

const logo = (k) => 'file://' + path.resolve(dir, cfg.logos[k]);

const fontFaces = [
  ['Playfair Display', 'playfair-display', [600, 700, 800, 900], ['normal', 'italic']],
  ['Inter', 'inter', [400, 500, 600, 700, 800], ['normal']],
].flatMap(([fam, pkg, ws, styles]) =>
  ws.flatMap((w) => styles.map((st) =>
    `@font-face{font-family:'${fam}';font-weight:${w};font-style:${st};src:url('${font(pkg, `${pkg}-latin-${w}-${st}.woff2`)}') format('woff2');}`))
).join('\n');

// Padrão da marca: vermelho e branco predominantes; o azul-petróleo do logotipo só aparece como cor de texto.
const css = `
${fontFaces}
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:#000}
.slide{position:relative;width:1080px;height:1350px;overflow:hidden;display:flex;flex-direction:column;
  padding:78px 92px 60px;font-family:'Inter',sans-serif;-webkit-font-smoothing:antialiased;}
.slide.story{height:1920px;padding:250px 92px 330px}
.red{background:${c.vermelho};color:${c.branco}}
.white{background:${c.branco};color:${c.texto}}
h1 em,h2 em{font-style:italic}
.red em{font-style:italic;color:${c.rosaClaro}}
.white em{color:${c.vermelho}}
.white h2 em{color:${c.texto}}
.white .body em,.white .d em{font-style:normal;font-weight:600}
strong{font-weight:700}
.red strong{color:#fff}

/* topo */
.top{display:flex;align-items:center;justify-content:space-between;height:52px;flex:none;position:relative;z-index:2}
.tag{display:inline-flex;align-items:center;gap:14px;font-weight:700;font-size:24px;letter-spacing:.16em;text-transform:uppercase}
.tag i{width:14px;height:14px;display:block}
.red .tag i{background:#fff} .white .tag i{background:${c.vermelho}}
.dots{display:flex;gap:8px}
.dots b{width:34px;height:6px;border-radius:3px;display:block}
.red .dots b{background:rgba(255,255,255,.28)} .white .dots b{background:rgba(26,62,81,.13)}
.red .dots b.on{background:#fff} .white .dots b.on{background:${c.vermelho}}

/* miolo */
.main{flex:1;display:flex;flex-direction:column;justify-content:center;min-height:0;overflow:hidden;padding:28px 0;position:relative;z-index:2}
.kicker{font-weight:700;font-size:26px;letter-spacing:.16em;text-transform:uppercase;margin-bottom:26px}
.white .kicker{color:${c.textoSuave}} .red .kicker{color:${c.rosaClaro}}
.white h2{color:${c.vermelho}}
h1,h2{font-family:'Playfair Display',serif;font-weight:800;letter-spacing:-.01em}
h1{font-size:104px;line-height:1.04}
h2{font-size:68px;line-height:1.1;margin-bottom:40px}
.sub{font-size:40px;line-height:1.36;margin-top:44px;max-width:880px}
.red .sub{color:rgba(255,255,255,.86)} .white .sub{color:${c.textoSuave}}
.body p{font-size:42px;line-height:1.38;margin-bottom:30px}
.body p:last-child{margin-bottom:0}
.source{margin-top:40px;font-size:25px;font-weight:500;letter-spacing:.01em;display:flex;align-items:center;gap:14px}
.source::before{content:'';width:28px;height:2px;background:currentColor;opacity:.7}
.red .source{color:rgba(255,255,255,.75)} .white .source{color:${c.textoSuave}}

/* lista numerada */
.list{display:flex;flex-direction:column;gap:28px}
.li{display:flex;gap:30px;align-items:flex-start}
.li .n{flex:none;width:66px;height:66px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  font-family:'Playfair Display',serif;font-weight:800;font-size:36px;background:${c.vermelho};color:#fff}
.li .t{font-size:40px;font-weight:700;line-height:1.2;padding-top:8px}
.li .d{font-size:34px;line-height:1.36;margin-top:8px;color:${c.textoSuave}}

/* número grande */
.big{display:flex;align-items:baseline;gap:28px;flex-wrap:wrap;margin:-10px 0 10px}
.big .num{font-family:'Playfair Display',serif;font-weight:900;color:#fff;line-height:.92;letter-spacing:-.02em}
.big .unit{font-family:'Playfair Display',serif;font-weight:700;font-size:64px;font-style:italic;color:${c.rosaClaro}}
.big .unit.block{flex-basis:100%;margin-top:-4px}
.label{font-size:46px;line-height:1.3;font-weight:600;margin-top:22px}
.rule{height:3px;margin:44px 0 36px;width:120px;background:#fff}
.nbody{font-size:36px;line-height:1.42;color:rgba(255,255,255,.86)}

/* comparação */
.cmp{display:flex;flex-direction:column;gap:26px}
.card{border-radius:18px;padding:34px 38px;background:${c.fundoSuave};border-left:12px solid}
.card.yes{border-color:${c.vermelho}} .card.no{border-color:${c.texto}}
.card h3{display:flex;align-items:center;gap:16px;font-size:30px;font-weight:800;letter-spacing:.02em;margin-bottom:18px}
.card.yes h3{color:${c.vermelho}} .card.no h3{color:${c.texto}}
.card h3 span{width:44px;height:44px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;color:#fff;font-size:26px}
.card.yes h3 span{background:${c.vermelho}} .card.no h3 span{background:${c.texto}}
.card ul{list-style:none;display:flex;flex-direction:column;gap:14px}
.card li{font-size:35px;line-height:1.32;padding-left:30px;position:relative}
.card li::before{content:'';position:absolute;left:2px;top:19px;width:10px;height:10px;border-radius:50%;background:currentColor;opacity:.45}

/* checklist */
.chk{display:flex;flex-direction:column}
.chk .row{display:flex;align-items:center;gap:30px;padding:24px 0;border-bottom:2px solid rgba(26,62,81,.12)}
.chk .row:first-child{border-top:2px solid rgba(26,62,81,.12)}
.chk .box{flex:none;width:52px;height:52px;border-radius:10px;background:${c.vermelho};display:flex;align-items:center;justify-content:center}
.chk .box::after{content:'';width:14px;height:26px;border:solid #fff;border-width:0 6px 6px 0;transform:rotate(45deg) translate(-2px,-3px)}
.chk .txt{font-size:39px;font-weight:600;line-height:1.22}

/* CTA */
.cta .say{font-size:34px;font-weight:600;color:rgba(255,255,255,.85);letter-spacing:.02em;margin-bottom:24px}
.bubble{align-self:flex-start;position:relative;background:#fff;color:${c.vermelho};border-radius:36px;padding:30px 56px 40px;
  font-family:'Playfair Display',serif;font-weight:900;line-height:1;letter-spacing:.01em}
.bubble::after{content:'';position:absolute;left:70px;bottom:-34px;border:18px solid transparent;border-top:20px solid #fff;border-left:22px solid #fff}
.cta .promise{font-size:44px;line-height:1.34;margin-top:76px;max-width:880px}
.acts{display:flex;gap:18px;margin-top:56px;flex-wrap:wrap}
.acts span{border:2px solid rgba(255,255,255,.5);border-radius:999px;padding:16px 28px;font-size:29px;font-weight:600}
.disc{margin-top:48px;font-size:25px;line-height:1.4;color:rgba(255,255,255,.78)}

/* marca d'água (monograma) */
.wm{position:absolute;right:-150px;bottom:150px;width:820px;opacity:.09;z-index:1;pointer-events:none}
.white .wm{opacity:.05}

/* capa */
.cover .main{justify-content:flex-end;padding-bottom:40px}
.cover h1{font-size:116px;line-height:1.03}
.swipe{display:flex;align-items:center;gap:16px;font-size:28px;font-weight:600;margin-top:56px}
svg{width:58px;height:24px;flex:none}

/* post único */
.single .main{justify-content:flex-end;padding-bottom:30px}
.single h1{font-size:86px;line-height:1.06}
.single .sub{font-size:38px;margin-top:36px}
.single .ctaline{margin-top:52px;display:inline-flex;align-self:flex-start;align-items:center;gap:16px;background:#fff;color:${c.vermelho};
  font-weight:700;font-size:32px;padding:22px 34px;border-radius:999px}

/* story */
.story h1{font-size:112px}
.story .main{justify-content:flex-start;padding-top:90px}
.pollzone{margin-top:auto;height:420px}
.story .hint{font-size:32px;font-weight:600;color:rgba(255,255,255,.85);display:flex;align-items:center;gap:14px;margin-top:40px}

/* rodapé */
.foot{flex:none;display:flex;align-items:flex-end;justify-content:space-between;height:70px;position:relative;z-index:2}
.foot img{height:64px;display:block}
.foot .meta{font-size:23px;font-weight:500;text-align:right;line-height:1.35}
.red .foot .meta{color:rgba(255,255,255,.85)} .white .foot .meta{color:${c.textoSuave}}
`;

const arrow = `<svg viewBox="0 0 58 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12h52M44 2l10 10-10 10"/></svg>`;

const top = (tag, i, n) => `<div class="top"><div class="tag"><i></i>${esc(tag)}</div>${
  n ? `<div class="dots">${Array.from({ length: n }, (_, k) => `<b class="${k === i ? 'on' : ''}"></b>`).join('')}</div>` : ''}</div>`;

const foot = (theme) => `<div class="foot"><img src="${logo(theme === 'red' ? 'horizontalBranco' : 'horizontal')}" alt="${esc(cfg.marca)}">
  <div class="meta">${esc(cfg.area)}<br>${esc(cfg.oab)}${cfg.perfil ? ` · ${esc(cfg.perfil)}` : ''}</div></div>`;

const wm = (theme) => `<img class="wm" src="${logo(theme === 'red' ? 'monogramaBranco' : 'monograma')}" alt="">`;

const src = (s) => (s ? `<div class="source">${esc(s)}</div>` : '');

function numSize(n) {
  const len = n.replace(/\s/g, '').length;
  return len <= 2 ? 330 : len <= 3 ? 270 : len <= 5 ? 220 : 180;
}

function slideHTML(s, deck, i, n) {
  const theme = { cover: 'red', number: 'red', cta: 'red' }[s.type] || 'white';
  let inner = '';
  switch (s.type) {
    case 'cover':
      inner = `<h1>${md(s.title)}</h1><div class="sub">${md(s.sub)}</div><div class="swipe">Arraste para o lado ${arrow}</div>`;
      break;
    case 'text':
      inner = `<div class="kicker">${esc(s.kicker)}</div><h2>${md(s.title)}</h2><div class="body">${s.body.map((p) => `<p>${md(p)}</p>`).join('')}</div>${src(s.source)}`;
      break;
    case 'list':
      inner = `<div class="kicker">${esc(s.kicker)}</div><h2>${md(s.title)}</h2><div class="list">${s.items
        .map((it, k) => `<div class="li"><div class="n">${k + 1}</div><div><div class="t">${md(it.t)}</div><div class="d">${md(it.d)}</div></div></div>`)
        .join('')}</div>${src(s.source)}`;
      break;
    case 'number':
      inner = `<div class="kicker">${esc(s.kicker)}</div><div class="big"><span class="num" style="font-size:${numSize(s.number)}px">${esc(s.number)}</span><span class="unit${s.unit.length > 8 ? ' block' : ''}">${esc(s.unit)}</span></div>
        <div class="label">${md(s.label)}</div><div class="rule"></div><div class="nbody">${md(s.body)}</div>${src(s.source)}`;
      break;
    case 'compare':
      inner = `<div class="kicker">${esc(s.kicker)}</div><h2>${md(s.title)}</h2><div class="cmp">
        <div class="card yes"><h3><span>✓</span>${esc(s.yes.label)}</h3><ul>${s.yes.items.map((x) => `<li>${md(x)}</li>`).join('')}</ul></div>
        <div class="card no"><h3><span>✕</span>${esc(s.no.label)}</h3><ul>${s.no.items.map((x) => `<li>${md(x)}</li>`).join('')}</ul></div>
        </div>${src(s.source)}`;
      break;
    case 'check':
      inner = `<div class="kicker">${esc(s.kicker)}</div><h2>${md(s.title)}</h2><div class="chk">${s.items
        .map((x) => `<div class="row"><div class="box"></div><div class="txt">${md(x)}</div></div>`).join('')}</div>`;
      break;
    case 'cta': {
      const kw = s.keyword;
      const size = kw.length <= 4 ? 170 : kw.length <= 6 ? 140 : 118;
      inner = `<div class="say">Comente a palavra</div><div class="bubble" style="font-size:${size}px">${esc(kw)}</div>
        <div class="promise">${md(s.promise)}</div>
        <div class="acts"><span>Salve para consultar depois</span><span>Envie para quem precisa</span></div>
        <div class="disc">Conteúdo informativo. Cada caso exige análise individual.</div>`;
      break;
    }
  }
  const extra = ['cover', 'cta'].includes(s.type) ? wm(theme) : '';
  return `<div class="slide ${theme} ${s.type}" data-id="${deck.slug}/${i + 1}">${extra}${top(deck.tag, i, n)}<div class="main">${inner}</div>${foot(theme)}</div>`;
}

function postHTML(p) {
  return `<div class="slide red single" data-id="${p.slug}">${wm('red')}${top(p.tag)}<div class="main">
    <h1>${md(p.title)}</h1><div class="sub">${md(p.sub)}</div>${src(p.source)}<div class="ctaline">${esc(p.cta)} ${arrow}</div></div>${foot('red')}</div>`;
}

function storyHTML(s) {
  return `<div class="slide red story" data-id="${s.slug}"><img class="wm" style="bottom:420px" src="${logo('monogramaBranco')}" alt="">${top(s.tag)}<div class="main">
    <h1>${md(s.title)}</h1><div class="pollzone"></div><div class="hint">${esc(s.hint)} ${arrow}</div></div>${foot('red')}</div>`;
}

const page = (body) => `<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><style>${css}</style></head><body>${body}</body></html>`;

async function shoot(pg, html, file, w, h) {
  await pg.setViewportSize({ width: w, height: h });
  writeFileSync(TMP, page(html));
  await pg.goto('file://' + TMP, { waitUntil: 'load' });
  await pg.evaluate(() => document.fonts.ready);
  await pg.evaluate(() => Promise.all([...document.images].map((im) => im.decode().catch(() => {}))));
  const issues = await pg.evaluate(() => {
    const out = [];
    const m = document.querySelector('.main');
    if (m.scrollHeight > m.clientHeight + 1) out.push(`transborda ${m.scrollHeight - m.clientHeight}px`);
    return out;
  });
  await pg.screenshot({ path: file, clip: { x: 0, y: 0, width: w, height: h } });
  return issues;
}

rmSync(OUT, { recursive: true, force: true });
const browser = await chromium.launch();
const pg = await browser.newPage({ deviceScaleFactor: 1 });
const report = [];
const sheet = [];

for (const deck of carrosseis) {
  const d = path.join(OUT, 'carrosseis', deck.slug);
  mkdirSync(d, { recursive: true });
  for (const [i, s] of deck.slides.entries()) {
    const f = path.join(d, `${String(i + 1).padStart(2, '0')}.png`);
    const iss = await shoot(pg, slideHTML(s, deck, i, deck.slides.length), f, 1080, 1350);
    if (iss.length) report.push(`${deck.slug}/${i + 1}: ${iss.join(', ')}`);
    sheet.push({ f, label: `${deck.slug} · ${i + 1}`, row: deck.slug });
  }
}
mkdirSync(path.join(OUT, 'posts'), { recursive: true });
for (const p of posts) {
  const f = path.join(OUT, 'posts', `${p.slug}.png`);
  const iss = await shoot(pg, postHTML(p), f, 1080, 1350);
  if (iss.length) report.push(`${p.slug}: ${iss.join(', ')}`);
}
mkdirSync(path.join(OUT, 'stories'), { recursive: true });
for (const s of stories) {
  const f = path.join(OUT, 'stories', `${s.slug}.png`);
  const iss = await shoot(pg, storyHTML(s), f, 1080, 1920);
  if (iss.length) report.push(`${s.slug}: ${iss.join(', ')}`);
}

// Prancha de revisão: todos os slides dos carrosséis em grade
const rows = [...new Set(sheet.map((x) => x.row))];
const sheetHTML = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>${fontFaces}
body{margin:0;background:#F2ECEC;font-family:Inter;color:#1A3E51;padding:40px}
.r{display:flex;gap:14px;margin-bottom:22px;align-items:center}.r h4{width:220px;font-size:20px;margin:0;font-weight:600}
img{width:216px;height:270px;border-radius:6px;display:block}</style></head><body>${rows
  .map((r) => `<div class="r"><h4>${r}</h4>${sheet.filter((x) => x.row === r).map((x) => `<img src="file://${x.f}">`).join('')}</div>`)
  .join('')}</body></html>`;
await pg.setViewportSize({ width: 40 * 2 + 220 + 7 * 230, height: 40 * 2 + rows.length * 292 });
writeFileSync(TMP, sheetHTML);
await pg.goto('file://' + TMP, { waitUntil: 'load' });
await pg.evaluate(() => document.fonts.ready);
await pg.screenshot({ path: path.join(OUT, 'prancha-carrosseis.png'), fullPage: true });

await browser.close();
rmSync(TMP, { force: true });
console.log(report.length ? 'AVISOS:\n' + report.join('\n') : 'OK: nenhum texto transbordando.');
