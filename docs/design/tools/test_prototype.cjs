// Interaction checks for the step-5 prototype (flows A and B, keyboard, layout).
// Usage: node docs/design/tools/test_prototype.cjs   (prints PASS/FAIL per check)
const { chromium } = require('playwright');
const URL = 'file://' + require('path').resolve(__dirname, '..', 'prototype', 'index.html');
const ok = (c, m) => console.log((c ? 'PASS ' : 'FAIL ') + m);
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.goto(URL + '#/w/helios/c/apac'); await p.waitForTimeout(300);
  // hover delay 250ms
  await p.hover('#main .tn[data-t="apac-growth"]'); await p.waitForTimeout(120);
  ok(!(await p.$eval('#pop', e => e.classList.contains('show'))), 'popover not shown before 250ms');
  await p.waitForTimeout(300);
  ok(await p.$eval('#pop', e => e.classList.contains('show') && e.textContent.includes('+65.0%')), 'popover shows formula after 250ms');
  // move into popover keeps it open
  await p.hover('#pop .pf a'); await p.waitForTimeout(300);
  ok(await p.$eval('#pop', e => e.classList.contains('show')), 'popover stays open while hovered');
  // click number opens pane in 1 click
  await p.mouse.move(5, 5); await p.waitForTimeout(300);
  await p.click('#main .tn[data-t="apac-24"]'); await p.waitForTimeout(200);
  ok(p.url().includes('src=apac-24') && await p.$('#pane') !== null, 'one click opens Source pane');
  ok(await p.$eval('#paneb td.hc', e => e.textContent.trim()) === '72.6', 'pane marks the exact cell 72.6');
  ok(await p.$eval('#main .tn[data-t="apac-24"]', e => e.classList.contains('on')), 'number in answer keeps highlight while pane is open');
  ok(await p.$eval('.sb', e => e.offsetWidth) === 56, 'sidebar auto-collapses at 1440 when pane opens');
  // [ ] navigation
  await p.keyboard.press(']'); await p.waitForTimeout(200);
  ok(p.url().includes('src=apac-23'), '] goes to next source');
  await p.keyboard.press('['); await p.keyboard.press('['); await p.waitForTimeout(200);
  ok(p.url().includes('src=apac-growth'), '[ goes back (to computed number)');
  ok(await p.$eval('#paneb', e => e.textContent.includes('Cross-check')), 'computed source shows cross-check');
  // show all rows
  await p.click('[data-act="showall"]'); await p.waitForTimeout(150);
  ok((await p.$$('#paneb tbody tr')).length === 32, 'Show all rows lists 32 rows');
  // Esc closes pane
  await p.keyboard.press('Escape'); await p.waitForTimeout(200);
  ok(!p.url().includes('src=') && !(await p.$('#pane')), 'Esc closes pane');
  ok(await p.$eval('.sb', e => e.offsetWidth) === 260, 'sidebar comes back after pane closes');
  // keyboard focus shows popover
  await p.focus('#main .tn[data-t="lidar-70"]'); await p.waitForTimeout(250);
  ok(await p.$eval('#pop', e => e.classList.contains('show') && e.textContent.includes('Vexel')), 'focus (Tab) opens popover');
  await p.keyboard.press('Enter'); await p.waitForTimeout(200);
  ok(p.url().includes('src=lidar-70'), 'Enter on focused number opens source');
  await p.keyboard.press('Escape'); await p.keyboard.press('Escape'); await p.waitForTimeout(200);
  // mode menu
  await p.click('[data-menu="mode"]'); await p.click('[data-act="setmode"][data-v="Quick"]'); await p.waitForTimeout(150);
  ok(await p.$eval('[data-menu="mode"]', e => e.textContent.includes('Quick')), 'mode menu switches to Quick');
  // cmdk
  await p.keyboard.press('Control+k'); await p.keyboard.type('sales'); await p.keyboard.press('Enter'); await p.waitForTimeout(200);
  ok(p.url().includes('/documents') && p.url().includes('doc=sales'), '⌘K → "sales" → Enter opens document');
  // figure table toggle
  await p.goto(URL + '#/w/helios/c/apac'); await p.waitForTimeout(200);
  await p.click('[data-act="figview"][data-v="table"]'); await p.waitForTimeout(150);
  ok(await p.$('.fig table') !== null, 'chart has a table view');
  // research flow + toast elsewhere
  await p.goto(URL + '#/w/helios/c/brief?state=plan'); await p.waitForTimeout(200);
  await p.click('[data-act="start-research"]'); await p.waitForTimeout(300);
  ok(await p.$eval('#main', e => e.textContent.includes('Reading 6 of 9')), 'Start research shows running status');
  await p.click('.sb [data-go="/w/helios/documents"]'); await p.waitForTimeout(6500);
  ok(await p.$('.toast') !== null, 'toast appears when report finishes while user is elsewhere');
  await p.click('.toast [data-go]'); await p.waitForTimeout(300);
  ok(p.url().includes('src=report') && await p.$eval('#pane', e => e.offsetWidth) === 720, 'toast Open → report pane at 720px');
  // export check
  await p.click('#pane [data-menu="export"]'); await p.click('#menu [data-act="export"]'); await p.waitForTimeout(150);
  ok(await p.$eval('.dlg', e => e.textContent.includes('2 statements have no source')), 'export shows unsourced check');
  await p.keyboard.press('Escape'); await p.waitForTimeout(100);
  ok(!(await p.$('.dlg')) && await p.$('#pane'), 'Esc closes dialog first, pane stays');
  // settings save bar appears only when changed
  await p.goto(URL + '#/w/helios/settings?tab=general'); await p.waitForTimeout(200);
  ok(!(await p.$('.savebar')), 'no save bar before a change');
  await p.fill('.fld input', 'Helios FY2024'); await p.waitForTimeout(150);
  ok((await p.$$('.savebar')).length === 1 && (await p.$$('button:has-text("Save")')).length === 1, 'exactly one Save button after a change');
  // resize 1200 overlay + scrim click closes
  await p.setViewportSize({ width: 1200, height: 900 });
  await p.goto(URL + '#/w/helios/c/apac?src=apac-24'); await p.waitForTimeout(300);
  ok(await p.$eval('#pane', e => e.classList.contains('overlay')), '<1280 pane overlays');
  await p.mouse.click(300, 450); await p.waitForTimeout(200);
  ok(!p.url().includes('src='), 'click on scrim closes overlay pane');
  ok(errs.length === 0, 'no JS errors ' + errs.join('; '));
  await b.close();
})();
