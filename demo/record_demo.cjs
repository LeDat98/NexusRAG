// Records the full NexusRAG demo (README video) as CDP screencast frames, 1920x1080 output.
// It sends real questions, so it needs a working model key on the API.
// Session: demo/.demo/session.json written by setup_demo.py ({token, workspace_id}).
// App URL: DEMO_APP (default http://localhost:5174, the Vite dev server). Output folder: first argument.
//   node demo/record_demo.cjs demo/out/demo [all|chat]
// then: python demo/assemble.py demo/out/demo showcase/nexusrag_demo.mp4
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const session = JSON.parse(fs.readFileSync(path.join(__dirname, '.demo', 'session.json'), 'utf8'));
const tok = session.token, WS = session.workspace_id;
const OUT = process.argv[2] || path.join(__dirname, 'out', 'demo');
const ONLY = process.argv[3] || 'all'; // "chat" stops after the first answer (dry run)
const W = 1536, H = 864, DSF = 1.25, APP = process.env.DEMO_APP || 'http://localhost:5174';
const CHAT_Q = 'What disrupted shipments in Q3 2024 and what did it cost? Chart quarterly revenue and mark the disruption.';
const SKILL_ASK = 'the decision on a second lidar supplier';
const RESEARCH_Q = "Executive brief on Helios Robotics' 2024 performance: revenue bridge 2023→2024 by region, product-line growth, quarterly revenue trend and gross-margin change by region from the sales data, plus the main strategic risks from the annual report.";
fs.rmSync(OUT, { recursive: true, force: true }); fs.mkdirSync(OUT + '/f', { recursive: true });
const frames = [], marks = [];
const now = () => Date.now() / 1000;
const mark = (speed, label) => { marks.push({ t: now(), speed, label }); console.log(new Date().toISOString().slice(11, 19), `[${label}] x${speed}`); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: DSF });
  await ctx.addInitScript(([t]) => {
    localStorage.setItem('nexusrag_ui', 'v2'); localStorage.setItem('theme', 'light');
    localStorage.setItem('nexusrag_v2_mode', 'Thorough');
    localStorage.setItem('nexusrag_session', JSON.stringify({ token: t, expiresAt: Date.now() + 6 * 3600e3 }));
    const install = () => {
      if (document.getElementById('__cur')) return;
      const c = document.createElement('div'); c.id = '__cur';
      c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M4 2l15 9.5-6.6 1.4 3.9 7.3-2.6 1.4-3.9-7.3L4 19z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
      Object.assign(c.style, { position: 'fixed', left: '0', top: '0', zIndex: 2147483647, pointerEvents: 'none', transform: 'translate(-3px,-2px)', filter: 'drop-shadow(0 2px 3px rgba(0,0,0,.25))' });
      document.documentElement.appendChild(c);
      addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
      addEventListener('mousedown', e => {
        const r = document.createElement('div');
        Object.assign(r.style, { position: 'fixed', left: e.clientX - 16 + 'px', top: e.clientY - 16 + 'px', width: '32px', height: '32px', borderRadius: '50%', background: 'rgba(0,138,103,.28)', zIndex: 2147483646, pointerEvents: 'none', transition: 'transform .45s ease-out, opacity .45s ease-out' });
        document.documentElement.appendChild(r); requestAnimationFrame(() => { r.style.transform = 'scale(1.8)'; r.style.opacity = '0'; }); setTimeout(() => r.remove(), 600);
      }, true);
    };
    document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', install) : install();
  }, [tok]);
  const p = await ctx.newPage();
  p.on('pageerror', e => console.log('PAGEERR', e.message));
  p.on('console', m => { if (m.type() === 'error') console.log('CONSOLE', m.text().slice(0, 200)); });
  const cdp = await ctx.newCDPSession(p);
  let n = 0;
  cdp.on('Page.screencastFrame', async ({ data, metadata, sessionId }) => {
    const f = `${OUT}/f/${String(n++).padStart(6, '0')}.jpg`;
    fs.writeFileSync(f, Buffer.from(data, 'base64')); frames.push({ t: metadata.timestamp, f });
    try { await cdp.send('Page.screencastFrameAck', { sessionId }); } catch {}
  });
  const move = async (x, y, steps = 24) => { await p.mouse.move(x, y, { steps }); };
  const clickAt = async (x, y) => { await move(x, y); await sleep(160); await p.mouse.down(); await sleep(60); await p.mouse.up(); };
  const center = async loc => { await loc.scrollIntoViewIfNeeded(); const r = await loc.boundingBox(); return [r.x + r.width / 2, r.y + r.height / 2]; };
  const clickLoc = async loc => { const [x, y] = await center(loc); await clickAt(x, y); };
  const hover = async loc => { const [x, y] = await center(loc); await move(x, y); };
  const typeSlow = async (text, delay = 26) => p.keyboard.type(text, { delay });
  const navItem = name => p.locator('a:visible, button:visible').filter({ hasText: new RegExp('^\\s*' + name) }).first();
  const composer = () => p.getByRole('textbox', { name: 'Message' });
  const answers = () => p.locator('article[aria-label="Answer"]');
  const waitAnswer = async (count, maxS) => {
    await p.waitForFunction(c => { const a = document.querySelectorAll('article[aria-label="Answer"]'); return a.length >= c && a[c - 1].getAttribute('aria-busy') === 'false'; }, count, { timeout: maxS * 1000, polling: 500 });
  };
  const smoothScroll = async (dy, ms) => { const steps = Math.max(1, Math.round(ms / 40)); for (let i = 0; i < steps; i++) { await p.mouse.wheel(0, dy / steps); await sleep(40); } };
  const shot = async name => p.screenshot({ path: `${OUT}/${name}.png` });

  // ---- 1. Home: starters and Tab completion
  await p.goto(APP + '/w/' + WS);
  await p.getByRole('group', { name: 'Suggested questions' }).waitFor({ timeout: 60000 });
  await sleep(1500);
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 90, maxWidth: W * DSF, maxHeight: H * DSF, everyNthFrame: 1 });
  mark(1, 'home');
  await move(760, 420, 10); await sleep(900);
  for (const y of [0, 1, 2]) { const it = p.getByRole('group', { name: 'Suggested questions' }).locator('button').nth(y); if (await it.count()) { await hover(it); await sleep(500); } }
  await clickLoc(composer()); await sleep(300);
  // Tab completes only a prefix of a suggested question, and those are written fresh for each workspace:
  // type the first words of one shown on screen (one about Asia if there is one).
  const starters = await p.getByRole('group', { name: 'Suggested questions' }).locator('button').allInnerTexts();
  const pick = (starters.find(s => /asia/i.test(s)) || starters[0] || '').split('\n')[0].trim();
  const prefix = pick.split(/\s+/).slice(0, 3).join(' ');
  if (prefix) { await typeSlow(prefix, 70); await sleep(1600); await p.keyboard.press('Tab'); await sleep(1700); }
  else console.log('NO STARTERS');
  await p.keyboard.press('Control+A'); await p.keyboard.press('Backspace'); await sleep(400);

  // ---- 2. Agentic chat: chart, sources, usage line, context meter
  mark(1, 'chat-type');
  await typeSlow(CHAT_Q, 22); await sleep(500);
  await p.keyboard.press('Enter');
  mark(1, 'chat-stream');
  await sleep(7000);
  mark(8, 'chat-wait');
  await waitAnswer(1, 600);
  mark(1, 'chat-done');
  await sleep(800);
  await p.evaluate(() => document.querySelector('article[aria-label="Answer"]')?.scrollIntoView({ block: 'start' })); await sleep(300);
  await p.evaluate(() => document.querySelector('.scroll')?.scrollBy({ top: -120 })); await sleep(1800); await shot('a_chat');
  await move(900, 500, 12); await smoothScroll(420, 1600); await sleep(1400);
  const chart = answers().first().locator('svg[data-nx-chart], figure svg').first();
  if (await chart.count()) {
    await chart.scrollIntoViewIfNeeded(); await sleep(800);
    const r = await chart.boundingBox();
    for (const fx of [0.2, 0.45, 0.7, 0.9]) { await move(r.x + r.width * fx, r.y + r.height * 0.55, 16); await sleep(900); }
    await shot('b_chart');
  } else console.log('NO CHART');
  const chip = answers().first().locator('button.chip').first();
  if (await chip.count()) { await clickLoc(chip); await sleep(2600); await shot('c_source'); await p.keyboard.press('Escape'); await sleep(700); }
  else console.log('NO CHIP');
  const usage = answers().first().locator('.usage');
  if (await usage.count()) { await hover(usage); await sleep(1400); }
  const meter = p.locator('button[title="Context window"], [aria-label="Context window"]').first();
  if (await meter.count()) { await clickLoc(meter); await sleep(2600); await shot('d_context'); await p.keyboard.press('Escape'); await sleep(600); }
  else console.log('NO METER');
  if (ONLY === 'chat') { mark(1, 'end'); await sleep(800); await cdp.send('Page.stopScreencast'); save(); await b.close(); return; }

  // ---- 3. Grounded follow-up
  mark(1, 'followups');
  const fu = p.getByRole('group', { name: 'Suggested follow-up questions' });
  await fu.waitFor({ timeout: 90000 }); await sleep(600);
  const fuItem = fu.locator('button').first();
  await fu.scrollIntoViewIfNeeded(); await hover(fuItem); await sleep(1300); await shot('e_followups');
  await clickLoc(fuItem);
  await sleep(4000);
  mark(8, 'fu-wait');
  await waitAnswer(2, 600);
  mark(1, 'fu-done');
  await sleep(1500);

  // ---- 4. Save the question as a prompt, find it with Ctrl+K
  mark(1, 'save-prompt');
  const firstQ = p.locator('.mu').first();
  await firstQ.scrollIntoViewIfNeeded(); await hover(firstQ.locator('.bubble')); await sleep(700);
  await clickLoc(firstQ.getByRole('button', { name: 'Save as a prompt' })); await sleep(1500);
  await p.keyboard.press('Control+K'); await sleep(900);
  await typeSlow('shipments', 80); await sleep(2200); await shot('f_palette');
  await p.keyboard.press('Escape'); await sleep(600);

  // ---- 5. Documents: add a file (its "ready" notification comes later)
  mark(1, 'docs');
  await clickLoc(navItem('Documents')); await sleep(1600);
  await p.locator('input[type=file]').first().setInputFiles(path.join(__dirname, 'docs', 'helios_q1_2025_ops_memo.md'));
  await sleep(2600); await shot('g_docs');

  // ---- 6. A skill from the slash menu
  mark(1, 'skill');
  await clickLoc(navItem('New chat')); await sleep(1500);
  await clickLoc(composer()); await typeSlow('/', 120); await sleep(1300); await shot('h_slash');
  await clickLoc(p.getByRole('option').filter({ hasText: 'board-brief' }).first()); await sleep(500);
  await typeSlow(SKILL_ASK, 28); await sleep(400); await p.keyboard.press('Enter');
  await sleep(5000);
  mark(8, 'skill-wait');
  await waitAnswer(1, 600);
  mark(1, 'skill-done');
  await answers().first().scrollIntoViewIfNeeded(); await sleep(400);
  await p.evaluate(() => document.querySelector('.scroll')?.scrollTo({ top: 0 })); await sleep(1600); await shot('i_skill');
  await move(760, 500, 10); await smoothScroll(500, 1400); await sleep(900);

  // ---- 7. Deep Research
  mark(1, 'research');
  await clickLoc(navItem('New chat')); await sleep(1400);
  await clickLoc(p.locator('button:visible').filter({ hasText: /^\s*Thorough/ }).last()); await sleep(900);
  await clickLoc(p.getByRole('menuitem').filter({ hasText: 'Research' }).first()); await sleep(700);
  await clickLoc(composer()); await typeSlow(RESEARCH_Q, 12); await sleep(500); await p.keyboard.press('Enter');
  await sleep(9000);
  mark(4, 'research-plan');
  await sleep(16000);
  mark(14, 'research-wait');
  await waitAnswer(1, 900);
  mark(1, 'research-done');
  await sleep(1500); await shot('j_research');
  await p.evaluate(() => document.querySelector('.scroll')?.scrollTo({ top: 0 })); await sleep(1200);
  await move(760, 520, 10);
  mark(1.4, 'read');
  for (let i = 0; i < 14; i++) {
    await smoothScroll(300, 900); await sleep(1100);
    const vis = await p.evaluate(() => [...document.querySelectorAll('article[aria-label="Answer"] svg[data-nx-chart]')].map((c, i) => { const r = c.getBoundingClientRect(); return [i, r.top, r.height]; }).filter(([, t, h]) => t > 80 && t + h < innerHeight - 120));
    if (vis.length) {
      const r = await p.locator('article[aria-label="Answer"] svg[data-nx-chart]').nth(vis[0][0]).boundingBox();
      await move(r.x + r.width * 0.4, r.y + r.height * 0.5, 14); await sleep(800);
      await move(r.x + r.width * 0.75, r.y + r.height * 0.45, 14); await sleep(800);
    }
    const atEnd = await p.evaluate(() => { const s = document.querySelector('.scroll'); return !s || s.scrollTop + s.clientHeight >= s.scrollHeight - 4; });
    if (atEnd) break;
  }
  await shot('k_report_end');

  // ---- 8. Notification bell
  mark(1, 'bell');
  await clickLoc(p.locator('button[aria-label^="Notifications"]:visible').first()); await sleep(3200); await shot('l_bell');
  await p.keyboard.press('Escape'); await sleep(600);

  // ---- 9. Settings: usage and limits, notifications
  mark(1, 'settings');
  await clickLoc(navItem('Settings')); await sleep(1300);
  await clickLoc(p.locator('main').getByText('Usage and limits').first()); await sleep(3200); await shot('m_usage');
  await move(1000, 520, 12); await smoothScroll(400, 1200); await sleep(1500); await smoothScroll(-400, 600);
  await clickLoc(p.locator('main').getByText('Notifications', { exact: true }).first()); await sleep(2600); await shot('n_notif');

  // ---- 10. Connected tools and the marketplace
  mark(1, 'tools');
  await clickLoc(navItem('Connected tools')); await sleep(2800); await shot('o_tools');
  await clickLoc(navItem('Marketplace')); await sleep(3200); await shot('p_market');
  await move(900, 500, 14); await sleep(800);
  await clickLoc(navItem('New chat')); await sleep(2000);
  mark(1, 'end');
  await sleep(1200);
  await cdp.send('Page.stopScreencast');
  save(); console.log('frames', frames.length);
  await b.close();
})().catch(async e => { console.error('FAIL', e.message); save(); process.exit(1); });
function save() { fs.writeFileSync(`${OUT}/frames.json`, JSON.stringify({ frames, marks })); }
