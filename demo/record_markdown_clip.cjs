// Records the short Markdown composer clip (showcase/markdown_composer.mp4). Nothing is sent:
// requests to the chat stream are blocked, so no model key is needed.
// Session: demo/.demo/session.json written by setup_demo.py ({token, workspace_id}).
// App URL: DEMO_APP (default http://localhost:5174, the Vite dev server). Output folder: first argument.
//   node demo/record_markdown_clip.cjs demo/out/md
// then: python demo/assemble.py demo/out/md showcase/markdown_composer.mp4
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const session = JSON.parse(fs.readFileSync(path.join(__dirname, '.demo', 'session.json'), 'utf8'));
const tok = session.token, WS = session.workspace_id;
const OUT = process.argv[2] || path.join(__dirname, 'out', 'md');
const W = 1120, H = 630, DSF = 1.6, APP = process.env.DEMO_APP || 'http://localhost:5174';
fs.rmSync(OUT, { recursive: true, force: true }); fs.mkdirSync(OUT + '/f', { recursive: true });
const frames = [], marks = [];
const now = () => Date.now() / 1000;
const mark = (speed, label) => { marks.push({ t: now(), speed, label }); console.log(`[${label}] x${speed}`); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: DSF });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: APP });
  await ctx.addInitScript(([t]) => {
    localStorage.setItem('nexusrag_ui', 'v2'); localStorage.setItem('theme', 'light');
    localStorage.setItem('nexusrag_session', JSON.stringify({ token: t, expiresAt: Date.now() + 6 * 3600e3 }));
    const install = () => {
      if (document.getElementById('__cur')) return;
      const c = document.createElement('div'); c.id = '__cur';
      c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M4 2l15 9.5-6.6 1.4 3.9 7.3-2.6 1.4-3.9-7.3L4 19z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
      Object.assign(c.style, { position: 'fixed', left: '0', top: '0', zIndex: 2147483647, pointerEvents: 'none', transform: 'translate(-3px,-2px)', filter: 'drop-shadow(0 2px 3px rgba(0,0,0,.25))' });
      document.documentElement.appendChild(c);
      addEventListener('mousemove', (e) => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
      addEventListener('mousedown', (e) => {
        const r = document.createElement('div');
        Object.assign(r.style, { position: 'fixed', left: e.clientX - 16 + 'px', top: e.clientY - 16 + 'px', width: '32px', height: '32px', borderRadius: '50%', background: 'rgba(0,138,103,.28)', zIndex: 2147483646, pointerEvents: 'none', transition: 'transform .45s ease-out, opacity .45s ease-out' });
        document.documentElement.appendChild(r); requestAnimationFrame(() => { r.style.transform = 'scale(1.8)'; r.style.opacity = '0'; }); setTimeout(() => r.remove(), 600);
      }, true);
      const k = document.createElement('div'); k.id = '__key';
      Object.assign(k.style, { position: 'fixed', left: '50%', bottom: '28px', transform: 'translateX(-50%)', zIndex: 2147483647, pointerEvents: 'none', font: '500 17px/1.2 system-ui, sans-serif', color: '#fff', background: 'rgba(17,24,22,.88)', padding: '10px 16px', borderRadius: '10px', opacity: '0', transition: 'opacity .2s', whiteSpace: 'nowrap' });
      document.documentElement.appendChild(k);
      window.__badge = (html) => { k.innerHTML = html || ''; k.style.opacity = html ? '1' : '0'; };
    };
    document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', install) : install();
  }, [tok]);
  const p = await ctx.newPage();
  let sends = 0;
  await p.route('**/rag/chat/*/stream', (r) => { sends++; r.abort(); });
  p.on('pageerror', (e) => console.log('PAGEERR', e.message));
  const cdp = await ctx.newCDPSession(p);
  let n = 0;
  cdp.on('Page.screencastFrame', async ({ data, metadata, sessionId }) => {
    const f = `${OUT}/f/${String(n++).padStart(6, '0')}.jpg`;
    fs.writeFileSync(f, Buffer.from(data, 'base64')); frames.push({ t: metadata.timestamp, f });
    try { await cdp.send('Page.screencastFrameAck', { sessionId }); } catch {}
  });
  const kb = (s) => `<span style="display:inline-block;border:1px solid rgba(255,255,255,.45);border-radius:5px;padding:1px 7px;margin:0 2px;font-family:ui-monospace,monospace;font-size:15px">${s}</span>`;
  const badge = (h) => p.evaluate((h) => window.__badge(h), h);
  const move = (x, y, steps = 22) => p.mouse.move(x, y, { steps });
  const center = async (loc) => { const r = await loc.boundingBox(); return [r.x + r.width / 2, r.y + r.height / 2]; };
  const clickLoc = async (loc) => { const [x, y] = await center(loc); await move(x, y); await sleep(160); await p.mouse.down(); await sleep(60); await p.mouse.up(); };
  const type = (s, d = 45) => p.keyboard.type(s, { delay: d });
  const box = () => p.getByRole('textbox', { name: 'Message' });
  const focusBox = () => p.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Message');
  const selectText = (s) => box().evaluate((el, s) => { const i = el.value.lastIndexOf(s); el.setSelectionRange(i, i + s.length); }, s);

  await p.goto(APP + '/w/' + WS);
  await box().waitFor(); await sleep(1500);
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 90, maxWidth: W * DSF, maxHeight: H * DSF, everyNthFrame: 1 });
  mark(1, 'start');
  await move(640, 240, 10); await sleep(700);
  await clickLoc(box()); await sleep(400);

  // bold
  await type('Q3 2024 shipments'); await sleep(400);
  await badge(`Select, then ${kb('Ctrl')}+${kb('B')} for bold`);
  await p.keyboard.press('Shift+Home'); await sleep(700);
  await p.keyboard.press('Control+B'); await sleep(1400);
  await p.keyboard.press('End'); await badge('');
  await type(': what disrupted them and what did it cost?', 32); await sleep(300);

  // a list that continues itself
  await badge(`${kb('Shift')}+${kb('Enter')} adds a line; lists continue`);
  await p.keyboard.press('Shift+Enter'); await sleep(300);
  await type('- Which region was hit hardest', 38); await sleep(300);
  await p.keyboard.press('Shift+Enter'); await sleep(900);
  await type('Chart quarterly revenue and mark the disruption', 32); await sleep(600);

  // paste a link over words
  await badge(`Paste a URL over selected words: a link`);
  await p.evaluate(() => navigator.clipboard.writeText('https://helios.test/ops/q3-incident'));
  await selectText('the disruption'); await sleep(900);
  await p.keyboard.press('Control+V'); await sleep(1600);
  await p.keyboard.press('Control+Z'); await sleep(500);
  await box().evaluate((el) => el.setSelectionRange(el.value.length, el.value.length));

  // code block: Enter adds a line, the note says how to send
  await badge(`In a code block ${kb('Enter')} adds a line, ${kb('Ctrl')}+${kb('Enter')} sends`);
  await p.keyboard.press('Shift+Enter'); await p.keyboard.press('Shift+Enter'); await sleep(300);
  await type('```sql', 70); await sleep(700);
  await p.keyboard.press('Enter');
  await type('select quarter, sum(revenue) from sales group by 1', 26); await sleep(400);
  await p.keyboard.press('Enter'); await sleep(300);
  await type('```', 90); await sleep(1500);
  await badge('');
  await box().evaluate((el) => el.setSelectionRange(el.value.lastIndexOf('\n```sql'), el.value.length)); await sleep(500);
  await p.keyboard.press('Backspace'); await sleep(600);

  // preview
  await badge('Preview shows it as it will be sent');
  await clickLoc(p.getByRole('button', { name: 'Preview' })); await sleep(3200);
  await clickLoc(p.getByRole('button', { name: 'Preview' })); await focusBox(); await sleep(600);

  // Ctrl+K: search with no selection
  await badge(`${kb('Ctrl')}+${kb('K')} with nothing selected still opens search`);
  await p.keyboard.press('Control+K'); await sleep(600);
  await type('shipments', 80); await sleep(1700);
  await p.keyboard.press('Escape'); await sleep(500);

  // safety: HTML is text
  await badge('HTML and scripts stay text');
  await clickLoc(box()); await focusBox();
  await p.keyboard.press('Control+A'); await p.keyboard.press('Backspace'); await sleep(300);
  await type('Is <img src=x onerror="alert(1)"> safe? [run](javascript:alert(1))', 24); await sleep(400);
  await clickLoc(p.getByRole('button', { name: 'Preview' })); await sleep(2600);
  await clickLoc(p.getByRole('button', { name: 'Preview' })); await focusBox(); await sleep(400);
  await p.keyboard.press('Control+A'); await p.keyboard.press('Backspace');
  await badge(''); await sleep(800);

  mark(1, 'end');
  await sleep(600);
  await cdp.send('Page.stopScreencast');
  fs.writeFileSync(`${OUT}/frames.json`, JSON.stringify({ frames, marks }));
  console.log('frames', frames.length, 'sends', sends);
  await b.close();
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
