// Render the step-5 hi-fi prototype to PNG and run the 03 §8 checks that can be measured.
// Usage: node docs/design/tools/render_hifi.cjs   (from the repo root)
// Output: docs/design/hifi/*.jpg and docs/design/hifi/checks.json
const { chromium } = require('playwright');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '..');
const URL = 'file://' + path.join(ROOT, 'prototype', 'index.html');
const OUT = path.join(ROOT, 'hifi');
fs.mkdirSync(OUT, { recursive: true });

// [file, hash, width, extra action]
const SHOTS = [
  ['01_home', '#/', 1440],
  ['02_new_chat', '#/w/helios', 1440],
  ['03_chat', '#/w/helios/c/apac', 1440],
  ['04_chat_hover', '#/w/helios/c/apac', 1440, 'hover:apac-growth'],
  ['05_source_calc', '#/w/helios/c/apac?src=apac-growth', 1440],
  ['06_source_doc', '#/w/helios/c/apac?src=apac-24', 1440],
  ['07_source_email', '#/w/helios/c/apac?src=usd-22', 1440],
  ['08_document_tab', '#/w/helios/c/apac?src=c-ar4&tab=doc', 1440],
  ['09_graph_tab', '#/w/helios/c/apac?src=lidar-70&tab=graph', 1440],
  ['10_mode_menu', '#/w/helios/c/apac', 1440, 'mode'],
  ['11_research_plan', '#/w/helios/c/brief?state=plan', 1440],
  ['12_research_running', '#/w/helios/c/brief?state=running', 1440],
  ['13_research_done', '#/w/helios/c/brief?state=done', 1440],
  ['14_report_pane', '#/w/helios/c/brief?state=done&src=report&tab=report', 1440],
  ['15_export_check', '#/w/helios/c/brief?state=done&src=report&tab=report', 1440, 'export'],
  ['16_documents', '#/w/helios/documents?doc=board', 1440],
  ['17_settings_privacy', '#/w/helios/settings?tab=privacy', 1440, 'dirty'],
  ['18_cmdk', '#/w/helios/c/apac', 1440, 'cmdk'],
  ['19_states', '#/states', 1440],
  ['20_empty_workspace', '#/w/vendor', 1440],
  ['21_w1280_source', '#/w/helios/c/apac?src=apac-growth', 1280],
  ['22_w1920_source', '#/w/helios/c/apac?src=apac-growth', 1920],
  ['23_w1280_report', '#/w/helios/c/brief?state=done&src=report&tab=report', 1280],
  ['24_w1920_chat', '#/w/helios/c/apac', 1920],
  ['25_w1200_overlay', '#/w/helios/c/apac?src=apac-24', 1200],
];
const DARK = ['01_home', '03_chat', '04_chat_hover', '05_source_calc', '06_source_doc', '12_research_running', '14_report_pane', '16_documents', '17_settings_privacy', '18_cmdk', '19_states', '22_w1920_source'];

const TOKENS = {
  light: ['#faf9f6','#f3f3ed','#ffffff','#eeede7','#e1e0d8','#bfbeb5','#828880','#171f1a','#465049','#646f67','#007343','#00663a','#ddf3e6','#fafdfb','#006e3b','#975800','#fdecd1','#be222a','#ffe7e4'],
  dark: ['#111613','#0c110d','#1a201c','#090d0a','#262d28','#3c453f','#6c746d','#e9e8e1','#b6b9af','#8d958c','#3db07c','#64c897','#132c20','#08120c','#5ec386','#ebb25f','#342611','#f47b74','#3a211f'],
};

async function act(page, a) {
  if (!a) return;
  if (a.startsWith('hover:')) {
    const el = page.locator(`#main .tn[data-t="${a.slice(6)}"]`).first();
    await el.hover(); await page.waitForTimeout(600);
  } else if (a === 'mode') { await page.click('[data-menu="mode"]'); }
  else if (a === 'export') { await page.click('#pane [data-menu="export"]'); await page.click('#menu [data-act="export"]'); }
  else if (a === 'cmdk') { await page.keyboard.press('Control+k'); await page.keyboard.type('re'); }
  else if (a === 'toc') { await page.click('[data-act="toc"]'); }
  else if (a === 'dirty') { await page.click('[data-act="sw"][data-k="web"]'); }
  await page.waitForTimeout(250);
}

// Measured checks (03 §8): text sizes, colours, targets, layout widths.
async function measure(page, theme) {
  return page.evaluate(({ tokens }) => {
    const hex = c => { const m = c.match(/rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?/); if (!m) return null; if (m[4] !== undefined && +m[4] < 1) return 'alpha'; return '#' + [m[1], m[2], m[3]].map(v => (+v).toString(16).padStart(2, '0')).join(''); };
    const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.opacity !== '0' && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; };
    const sizes = {}, colors = new Set(), off = new Set(); let small = 0;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const n = walker.currentNode; if (!n.textContent.trim()) continue;
      const el = n.parentElement; if (!el || !vis(el) || el.closest('svg')) continue;
      const s = getComputedStyle(el); const fs = parseFloat(s.fontSize);
      sizes[fs] = (sizes[fs] || 0) + 1; if (fs < 12) small++;
      const c = hex(s.color); if (c && c !== 'alpha') { colors.add(c); if (!tokens.includes(c)) off.add(c); }
    }
    const targets = [...document.querySelectorAll('button, a, [role=button], input, select, textarea, [tabindex="0"]')].filter(vis).filter(el => !el.closest('.tn') || el.classList.contains('tn'));
    const tiny = targets.filter(el => { if (el.classList.contains('tn')) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el, '::after'); const pad = s.content !== 'none' && s.position === 'absolute' ? 4 : 0; return Math.min(r.width, r.height) + pad < 24; }).map(el => (el.getAttribute('aria-label') || el.textContent.trim()).slice(0, 40));
    const main = document.querySelector('#main'), pane = document.querySelector('#pane'), sb = document.querySelector('.sb');
    return {
      fontSizes: sizes, textUnder12: small,
      textColors: [...colors], offTokenTextColors: [...off],
      targetsUnder24: tiny,
      widths: { sidebar: sb && sb.offsetWidth, main: main && main.offsetWidth, pane: pane ? pane.offsetWidth : 0, paneOverlay: !!(pane && pane.classList.contains('overlay')) },
    };
  }, { tokens: TOKENS[theme] });
}

(async () => {
  const browser = await chromium.launch();
  const report = {};
  const norm = (s, th) => [s[0], s[1], s[2], s[3] || null, th];
  const runs = [...SHOTS.map(s => norm(s, 'light')), ...SHOTS.filter(s => DARK.includes(s[0])).map(s => norm(s, 'dark'))];
  for (const [name, hash, width, extra, theme] of runs) {
    const ctx = await browser.newContext({ viewport: { width, height: 900 }, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const sep = hash.includes('?') ? '&' : '?';
    await page.goto(URL + hash + sep + 'theme=' + theme);
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(400);
    await act(page, extra);
    const file = `${name}_${theme}.jpg`;
    await page.screenshot({ path: path.join(OUT, file), type: 'jpeg', quality: 88 });
    report[file] = { ...(await measure(page, theme)), errors };
    await ctx.close();
    process.stdout.write('.');
  }
  await browser.close();
  fs.writeFileSync(path.join(OUT, 'checks.json'), JSON.stringify(report, null, 1));
  const all = Object.entries(report);
  console.log(`\n${all.length} screenshots`);
  console.log('JS errors:', all.filter(([, r]) => r.errors.length).map(([f, r]) => f + ': ' + r.errors.join('; ')));
  console.log('text < 12px:', all.reduce((a, [, r]) => a + r.textUnder12, 0));
  console.log('font sizes used:', [...new Set(all.flatMap(([, r]) => Object.keys(r.fontSizes)))].sort((a, b) => a - b).join(', '));
  console.log('off-token text colours:', [...new Set(all.flatMap(([f, r]) => r.offTokenTextColors.map(c => c + ' (' + f + ')')))]);
  console.log('targets < 24px:', [...new Set(all.flatMap(([, r]) => r.targetsUnder24))]);
  console.log('widths:', all.filter(([f]) => /source|report|w1|overlay|documents/.test(f)).map(([f, r]) => `${f} sb=${r.widths.sidebar} main=${r.widths.main} pane=${r.widths.pane}${r.widths.paneOverlay ? ' (overlay)' : ''}`).join('\n  '));
})();
