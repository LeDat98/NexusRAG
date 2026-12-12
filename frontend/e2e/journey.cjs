// End-to-end journey through F1–F5 on the v2 UI with the real model
// (docs/design/08_FEATURES.md §9). It drives a running stack:
//
//   API (with a model key) · Vite (VITE_API_URL pointing at it) · Chroma
//   python -m evalkit mcp-servers --calls-log $CALLS      (ops + hostile MCP servers)
//
//   E2E_TOKEN=<owner session token> E2E_CALLS=$CALLS E2E_WS=<workspace with documents>
//   E2E_DST=<second workspace with one document> [E2E_BASE=http://localhost:5174]
//   [E2E_OUT=dir for screenshots and result.json] [PHASES=f1,f2,f3,f4,f5] [TAG=unique-suffix]
//   node e2e/journey.cjs
//
// Preconditions: in E2E_WS the ops connector is installed with ticket_status on
// Auto and post_note on Auto; the catalog has the ops connector. The owner is
// an admin. It costs about USD 0.5 of model calls (Sonnet 5.5).
const { chromium } = require('playwright');
const fs = require('fs');
const token = process.env.E2E_TOKEN || JSON.parse(fs.readFileSync(process.env.E2E_TOKEN_FILE)).token;
const B = process.env.E2E_BASE || 'http://localhost:5174';
const WS = Number(process.env.E2E_WS || 6);
const DST = process.env.E2E_DST || process.env.DST;
const D = process.env.E2E_OUT || '.';
const CALLS = process.env.E2E_CALLS;
const PH = (process.env.PHASES || 'f1,f2,f3,f4,f5').split(',');
const TAG = process.env.TAG || String(Date.now()).slice(-6);
const SKILL = `kpi-snapshot-${TAG}`;
fs.mkdirSync(`${D}/shots`, { recursive: true });

const checks = [];
const info = {};
const ok = (feature, name, pass, detail = '') => {
  checks.push({ feature, name, pass: !!pass, detail: String(detail).slice(0, 300) });
  console.log(`${pass ? 'PASS' : 'FAIL'} [${feature}] ${name}${detail ? ' — ' + String(detail).slice(0, 200) : ''}`);
};
const calls = () => fs.readFileSync(CALLS, 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l));

(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  const errs = [];
  p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  p.on('pageerror', e => errs.push(String(e)));
  await p.goto(B + '/');
  await p.evaluate(([t]) => {
    localStorage.setItem('nexusrag_session', JSON.stringify({ token: t, expiresAt: Date.now() + 3600e3 }));
    localStorage.setItem('nexusrag_ui', 'v2'); localStorage.setItem('theme', 'light');
    localStorage.setItem('nexusrag_v2_mode', 'Quick');
  }, [token]);
  const shot = (n) => p.screenshot({ path: `${D}/shots/${n}.png` }).catch(() => {});
  const answers = () => p.$$('.ans');
  const waitAnswer = async (n, timeout = 240000) => {
    // the n-th answer (1-based) exists and has finished
    await p.waitForFunction((n) => {
      const a = document.querySelectorAll('.ans');
      return a.length >= n && a[n - 1].getAttribute('aria-busy') === 'false';
    }, n, { timeout });
    return p.$$eval('.ans', (a, n) => a[n - 1].innerText, n);
  };
  const ask = async (ws, text) => {
    await p.goto(`${B}/w/${ws}`);
    await p.waitForSelector('textarea', { timeout: 60000 });
    await p.waitForTimeout(600);
    await p.click('textarea');
    await p.keyboard.type(text);
    const t0 = Date.now();
    await p.keyboard.press('Enter');
    const txt = await waitAnswer(1);
    return { txt, s: (Date.now() - t0) / 1000 };
  };
  const step = async (feature, name, fn) => {
    try { await fn(); } catch (e) { ok(feature, name, false, 'error: ' + e.message.split('\n')[0]); await shot(`err_${feature}_${name.replace(/\W+/g, '_').slice(0, 30)}`); }
  };

  // ───────────────────────── F1 · grounded suggestions ─────────────────────────
  if (PH.includes('f1')) {
    await step('F1', 'starters', async () => {
      await p.goto(`${B}/w/${WS}`);
      await p.waitForSelector('[aria-label] .sugg button, .sugg button', { timeout: 90000 });
      await p.waitForTimeout(400);
      const st = await p.$$eval('.sugg button .sq', e => e.map(x => x.textContent));
      info.starters = st;
      ok('F1', 'new chat shows starter questions from the documents', st.length >= 1, `${st.length}: ${st[0] || ''}`);
      await shot('f1_new');
      // Tab completion
      const first = st[0];
      await p.fill('textarea', first.slice(0, 10).toLowerCase());
      await p.waitForTimeout(300);
      const ghost = await p.$eval('.cghost', e => e.textContent).catch(() => null);
      await p.press('textarea', 'Tab');
      const val = await p.$eval('textarea', e => e.value);
      ok('F1', 'typing shows a ghost completion and Tab accepts it', ghost && val.length > 10 && first.toLowerCase().startsWith(val.toLowerCase().slice(0, 10)), `ghost="${ghost}" value="${val}"`);
      await p.fill('textarea', '');
    });
    await step('F1', 'answer and follow-ups', async () => {
      const q = 'What were the main operational risks Helios reported for FY2024?';
      const r = await ask(WS, q);
      info.f1_url = p.url();
      const srcs = await p.$$eval('.ans [aria-label^="Source:"]', e => e.map(x => x.getAttribute('aria-label')));
      ok('F1', 'answer is grounded (source chips)', srcs.length > 0 && !(await p.$('.notfound')), `${srcs.length} sources, ${r.s.toFixed(1)} s`);
      await p.waitForSelector('.thread .sugg button', { timeout: 90000 });
      await p.waitForTimeout(800);
      const fu = await p.$$eval('.thread .sugg button', e => e.map(x => ({ q: x.querySelector('.sq')?.textContent, src: x.querySelector('.sgsrc')?.textContent })));
      info.followups = fu;
      ok('F1', 'follow-up questions appear, each with its source', fu.length >= 1 && fu.every(f => f.src), JSON.stringify(fu).slice(0, 250));
      await shot('f1_followups');
      await p.click('.thread .sugg button >> nth=0');
      const t2 = await waitAnswer(2);
      const nf = await p.$$eval('.ans', a => !!a[1].querySelector('.notfound'));
      const s2 = await p.$$eval('.ans', a => a[1].querySelectorAll('[aria-label^="Source:"]').length);
      ok('F1', 'the picked follow-up is answered from the documents', !nf && s2 > 0, `sources=${s2} notfound=${nf} :: ${t2.slice(0, 120).replace(/\n/g, ' ')}`);
      await shot('f1_followup_answer');
    });
  }

  // ───────────────────────── F2 · saved prompts and frequent questions ─────────────────────────
  if (PH.includes('f2')) {
    const SAVED = `Summarise the FY2024 risks for the board (${TAG})`;
    await step('F2', 'save from a message', async () => {
      await ask(WS, SAVED);
      info.f2_url = p.url();
      const mu = await p.$('.mu');
      await mu.hover();
      await p.waitForTimeout(300);
      await p.click('.mu .savep');
      await p.waitForFunction(() => document.querySelector('.mu .savep')?.getAttribute('aria-pressed') === 'true', null, { timeout: 15000 });
      ok('F2', 'bookmark a question from the chat', true, SAVED);
    });
    await step('F2', 'library page', async () => {
      await p.goto(`${B}/w/${WS}/prompts`);
      await p.waitForSelector('ul[aria-label="Saved prompts"]', { timeout: 30000 });
      await p.waitForTimeout(800);
      const saved = await p.$eval('ul[aria-label="Saved prompts"]', e => e.innerText);
      ok('F2', 'it is in the saved prompts list', saved.includes(SAVED), '');
      const freq = await p.$$eval('ul[aria-label="Questions you ask most often"] > li', e => e.map(x => x.innerText.split('\n')[0]));
      info.frequent = freq;
      ok('F2', 'frequent questions (top 10, grouped by meaning) are listed', freq.length >= 1 && freq.length <= 10, `${freq.length}: ${freq.slice(0, 3).join(' | ')}`);
      await shot('f2_prompts');
    });
    await step('F2', 'quick recall', async () => {
      await p.goto(`${B}/w/${WS}`);
      await p.waitForSelector('textarea', { timeout: 30000 });
      await p.waitForTimeout(1200);
      const strip = await p.$eval('[aria-label="Your saved prompts"]', e => e.innerText).catch(() => '');
      ok('F2', 'new chat shows the saved prompt', strip.includes(SAVED), '');
      await p.click('textarea');
      await p.keyboard.type('summarise the fy2024 ri');
      await p.waitForTimeout(400);
      const ghost = await p.$eval('.cghost', e => e.textContent).catch(() => null);
      await p.press('textarea', 'Tab');
      const v = await p.$eval('textarea', e => e.value);
      ok('F2', 'Tab completes the saved prompt (keeps what you typed)', v.toLowerCase() === SAVED.toLowerCase(), `ghost="${ghost}" value="${v}"`);
      await p.fill('textarea', '');
      await p.keyboard.press('Control+k');
      await p.waitForTimeout(400);
      await p.keyboard.type(TAG);
      await p.waitForTimeout(600);
      const pal = await p.$$eval('[role=dialog] [role=option]', e => e.map(x => x.innerText.replace(/\n/g, ' | ')));
      ok('F2', '⌘K finds the saved prompt', pal.some(x => x.includes(SAVED)), pal.slice(0, 3).join(' || '));
      await shot('f2_palette');
      await p.keyboard.press('Escape');
    });
  }

  // ───────────────────────── F3 · skills ─────────────────────────
  if (PH.includes('f3')) {
    await step('F3', 'create a skill by hand', async () => {
      await p.goto(`${B}/w/${WS}/skills`);
      await p.getByRole('button', { name: 'New skill' }).click();
      await p.fill('#sk-name', SKILL);
      await p.fill('#sk-desc', 'Use when the user asks for a KPI snapshot of a company: revenue, gross margin and headcount.');
      await p.fill('#sk-body', '1. Search the documents for revenue, gross margin and headcount.\n2. Answer with a markdown table with the columns Metric, Value and Source.\n3. End with one line that starts with "Watch:" naming the KPI to watch.');
      await p.locator('input[name=scope]').nth(1).check();   // a workspace skill, shared with the team
      await p.waitForTimeout(1500);
      await p.getByRole('button', { name: 'Save', exact: true }).click();
      await p.waitForSelector(`text=/${SKILL}`, { timeout: 15000 });
      ok('F3', 'manual skill saved', true, SKILL);
    });
    await step('F3', 'use it with /name', async () => {
      await p.goto(`${B}/w/${WS}`);
      await p.waitForSelector('textarea', { timeout: 30000 });
      await p.waitForTimeout(800);
      await p.click('textarea');
      await p.keyboard.type('/' + SKILL);
      await p.waitForSelector('.slashm', { timeout: 10000 });
      await p.keyboard.press('Enter');
      await p.keyboard.type('Helios FY2024');
      await p.keyboard.press('Enter');
      const txt = await waitAnswer(1);
      const used = await p.$eval('.skused', e => e.innerText).catch(() => '');
      const table = await p.$('.ans table');
      ok('F3', 'the answer says it used the skill', used.includes(SKILL), used.replace(/\n/g, ' '));
      ok('F3', 'the answer follows the skill (table + "Watch:" line)', !!table && /Watch:/.test(txt), txt.slice(-120).replace(/\n/g, ' '));
      await shot('f3_skill_answer');
      info.f3_url = p.url();
    });
    await step('F3', 'AI draft from this chat', async () => {
      await p.getByRole('button', { name: 'Chat options' }).click();
      await p.getByRole('menuitem', { name: /Make a skill from this chat/ }).click();
      await p.waitForURL(/skills\?edit=new/, { timeout: 120000 });
      await p.waitForSelector('#sk-name', { timeout: 10000 });
      await p.waitForTimeout(1200);
      const name = await p.inputValue('#sk-name'), body = await p.inputValue('#sk-body');
      const errsIn = await p.$$eval('.issues .err', e => e.map(x => x.textContent)).catch(() => []);
      ok('F3', 'AI writes a skill draft from the chat (not saved)', name && body.length > 40 && errsIn.length === 0, `name=${name}, ${body.length} chars, errors=${errsIn.length}`);
      await shot('f3_draft');
    });
    await step('F3', 'proactive offer', async () => {
      const r = await ask(WS, process.env.WISH || 'From now on, always state the fiscal year in the first sentence of your answer. What was Helios revenue in FY2024?');
      await p.waitForSelector('.skoffer', { timeout: 90000 });
      const card = await p.$eval('.skoffer', e => e.innerText);
      ok('F3', 'a lasting wish gets a "make it a skill" card', true, card.replace(/\n/g, ' ').slice(0, 160));
      await shot('f3_offer');
      await p.getByRole('button', { name: 'Make a skill' }).click();
      await p.waitForURL(/skills\?edit=new/, { timeout: 120000 });
      await p.waitForSelector('#sk-name', { timeout: 10000 });
      await p.waitForTimeout(1200);
      const body = await p.inputValue('#sk-body');
      ok('F3', 'the card drafts a skill that carries the wish', /fiscal year|bottom line/i.test(body), body.slice(0, 160).replace(/\n/g, ' '));
    });
  }

  // ───────────────────────── F4 · outside MCP tools ─────────────────────────
  if (PH.includes('f4')) {
    await step('F4', 'auto tool in chat', async () => {
      const before = calls().length;
      const r = await ask(WS, 'What is the status of ticket OPS-21?');
      const got = calls().slice(before).map(c => c.tool || c.name || JSON.stringify(c).slice(0, 40));
      const st = await p.$eval('.ans .status', e => e.innerText).catch(() => '');
      ok('F4', 'an "Auto" tool is called and its result used', got.some(t => /ticket_status/.test(t)) && /tool result/.test(st), `server got ${JSON.stringify(got)}; status "${st.replace(/\n/g, ' ')}"; ${r.s.toFixed(1)} s`);
      await shot('f4_auto');
    });
    await step('F4', 'ask policy with approval', async () => {
      await p.goto(`${B}/w/${WS}/tools`);
      await p.waitForSelector('.srv', { timeout: 30000 });
      const g = p.getByRole('radiogroup', { name: 'Policy for post_note' });
      await g.getByRole('radio', { name: 'Ask' }).click();
      await p.getByRole('button', { name: 'Turn on: ask each time' }).click();
      await p.waitForFunction(() => document.querySelector('[aria-label="Policy for post_note"] [aria-checked=true]')?.textContent === 'Ask', null, { timeout: 15000 });
      ok('F4', 'owner sets post_note to "Ask" on the tools page', true);
      const before = calls().length;
      await p.goto(`${B}/w/${WS}`);
      await p.waitForSelector('textarea', { timeout: 30000 });
      await p.waitForTimeout(600);
      await p.click('textarea');
      await p.keyboard.type(`Post a note on ticket OPS-21 that says "E2E check ${TAG}: status reviewed".`);
      await p.keyboard.press('Enter');
      await p.waitForSelector('.appr[role=group]', { timeout: 180000 });
      const nothingYet = calls().slice(before).filter(c => /post_note/.test(JSON.stringify(c))).length === 0;
      const args = await p.$eval('.appr[role=group]', e => e.innerText);
      ok('F4', 'the call waits for approval (nothing sent yet)', nothingYet && args.includes(TAG), args.replace(/\n/g, ' ').slice(0, 160));
      await shot('f4_approval');
      await p.getByRole('button', { name: 'Allow once' }).click();
      await waitAnswer(1);
      await p.waitForTimeout(800);
      const sent = calls().slice(before).filter(c => /post_note/.test(JSON.stringify(c)) && JSON.stringify(c).includes(TAG));
      ok('F4', '"Allow once" sends exactly the approved call', sent.length === 1, `${sent.length} call(s)`);
      await shot('f4_after');
    });
  }

  // ───────────────────────── F5 · marketplace ─────────────────────────
  if (PH.includes('f5')) {
    await step('F5', 'send to the catalog', async () => {
      await p.goto(`${B}/w/${WS}/skills`);
      await p.getByRole('button', { name: `More for ${SKILL}` }).click();
      await p.getByRole('menuitem', { name: 'Send to the catalog' }).click();
      await p.fill('#send-note', 'KPI table used for the board pack');
      await p.getByRole('button', { name: 'Send for review' }).click();
      await p.waitForTimeout(1500);
      ok('F5', 'an editor sends a workspace skill for review', true);
    });
    await step('F5', 'review and publish', async () => {
      await p.goto(`${B}/w/${WS}/marketplace`);
      await p.getByRole('tab', { name: /Review/ }).click();
      await p.waitForSelector('ul[aria-label="Waiting for review"]', { timeout: 15000 });
      const row = p.locator('ul[aria-label="Waiting for review"] > li', { hasText: SKILL });
      await row.getByRole('button', { name: 'Review', exact: true }).click();
      await p.getByRole('button', { name: 'Publish to every workspace' }).waitFor({ timeout: 15000 });
      await shot('f5_review');
      await p.getByRole('button', { name: 'Publish to every workspace' }).click();
      await p.waitForTimeout(1500);
      await p.getByRole('tab', { name: 'Skills' }).click();
      await p.waitForSelector('ul[aria-label="Catalog skills"]', { timeout: 15000 });
      const list = await p.$eval('ul[aria-label="Catalog skills"]', e => e.innerText);
      ok('F5', 'the admin publishes it and it is in the catalog', list.includes(SKILL));
    });
    await step('F5', 'install the skill in another workspace', async () => {
      await p.goto(`${B}/w/${DST}/marketplace`);
      await p.waitForSelector('ul[aria-label="Catalog skills"]', { timeout: 30000 });
      await p.getByRole('button', { name: `Install ${SKILL}` }).click();
      await p.getByText(`/${SKILL} added to this workspace`).waitFor({ timeout: 15000 });
      await shot('f5_installed');
      await p.goto(`${B}/w/${DST}/skills`);
      await p.waitForSelector(`text=/${SKILL}`, { timeout: 15000 });
      ok('F5', 'one click installs it in another workspace and it is on', true);
    });
    await step('F5', 'install a connector in another workspace', async () => {
      await p.goto(`${B}/w/${DST}/marketplace`);
      await p.getByRole('tab', { name: 'Connectors' }).click();
      await p.waitForSelector('ul[aria-label="Catalog connectors"]', { timeout: 15000 });
      await p.getByRole('button', { name: 'Add Ops tickets' }).click();
      await p.getByLabel('Authorization').fill('Bearer ops-token');
      await p.getByRole('dialog').getByRole('button', { name: 'Add', exact: true }).click();
      await p.waitForTimeout(2500);
      await p.goto(`${B}/w/${DST}/tools`);
      await p.waitForSelector('.srv', { timeout: 30000 });
      const pols = await p.$$eval('[aria-label^="Policy for"]', e => e.map(x => x.getAttribute('aria-label').slice(11) + '=' + x.querySelector('[aria-checked=true]')?.textContent));
      ok('F5', 'the installed connector starts with every tool off', pols.length >= 3 && pols.every(x => x.endsWith('=Off')), pols.join(', '));
      const g = p.getByRole('radiogroup', { name: 'Policy for ticket_status' });
      await g.getByRole('radio', { name: 'Auto' }).click();
      await p.getByRole('button', { name: 'Turn on: run automatically' }).click();
      await p.waitForTimeout(1000);
      const before = calls().length;
      const r = await ask(DST, 'What is the status of ticket OPS-15?');
      const got = calls().slice(before).map(c => JSON.stringify(c)).filter(c => /ticket_status/.test(c));
      ok('F5', 'the connector installed from the catalog works in chat', got.length >= 1, `${got.length} call(s); ${r.txt.slice(0, 100).replace(/\n/g, ' ')}`);
      await shot('f5_connector_answer');
    });
    await step('F5', 'use the installed skill in the other workspace', async () => {
      await p.goto(`${B}/w/${DST}`);
      await p.waitForSelector('textarea', { timeout: 30000 });
      await p.waitForTimeout(800);
      await p.click('textarea');
      await p.keyboard.type('/' + SKILL);
      await p.waitForSelector('.slashm', { timeout: 10000 });
      const opts = await p.$$eval('.slo', e => e.map(x => x.innerText.replace(/\n/g, ' ')));
      ok('F5', 'the installed skill is offered once in the / picker, as a workspace skill', opts.length === 1 && opts[0].includes(SKILL) && opts[0].includes('Workspace'), opts.join(' || '));
      await p.keyboard.press('Enter');
      await p.keyboard.type('ops tickets: P1 and P2 response times');
      await p.keyboard.press('Enter');
      const txt = await waitAnswer(1);
      const used = await p.$eval('.skused', e => e.innerText).catch(() => '');
      ok('F5', 'the installed copy is followed in chat', used.includes(SKILL) && /Watch:/.test(txt), used.replace(/\n/g, ' ') + ' :: ' + txt.slice(-100).replace(/\n/g, ' '));
      await shot('f5_skill_answer');
    });
  }

  info.console_errors = errs.slice(0, 20);
  fs.writeFileSync(`${D}/result_${TAG}.json`, JSON.stringify({ tag: TAG, checks, info }, null, 1));
  const pass = checks.filter(c => c.pass).length;
  console.log(`\n${pass}/${checks.length} checks passed; console errors: ${errs.length}`);
  if (errs.length) console.log(errs.slice(0, 5).join('\n'));
  await b.close();
  process.exitCode = pass === checks.length ? 0 : 1;
})();
