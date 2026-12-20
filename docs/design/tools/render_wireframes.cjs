// Renders docs/design/wireframes/wireframes.html (#w1…#w8) to PNG files next to it.
// Usage: node docs/design/tools/render_wireframes.cjs
const { chromium } = require('playwright');
const path = require('path');
const dir = path.join(__dirname, '..', 'wireframes');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  for (let i = 1; i <= 8; i++) {
    await p.goto('file://' + path.join(dir, 'wireframes.html') + '#w' + i);
    await p.waitForTimeout(150);
    await p.locator('section.on').screenshot({ path: path.join(dir, `w${i}.png`) });
  }
  await b.close();
})();
