// Spike: realistic e2e-ish load: 8 concurrent pages, moderate DOM + canvas, viewport screenshots, 3 rounds.
// Usage: node pw_test.js [--no-sandbox]
const { chromium } = require('playwright');
(async () => {
  const args = process.argv.includes('--no-sandbox') ? ['--no-sandbox'] : [];
  const t = Date.now();
  try {
    const b = await chromium.launch({ args });
    let crashes = 0;
    for (let round = 0; round < 3; round++) {
      await Promise.all(Array.from({ length: 8 }, async () => {
        const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
        p.on('crash', () => { crashes++; });
        await p.setContent('<body></body>');
        await p.evaluate(() => {
          for (let i = 0; i < 3; i++) { const c = document.createElement('canvas'); c.width = 1600; c.height = 1200;
            const x = c.getContext('2d'); for (let j = 0; j < 40; j++) { x.fillStyle = `hsl(${j*9},80%,50%)`; x.fillRect(j*10, j*10, 900, 120); } document.body.appendChild(c); }
          for (let i = 0; i < 4000; i++) { const d = document.createElement('div'); d.textContent = 'row ' + i; document.body.appendChild(d); }
        });
        await p.screenshot({ path: '/tmp/s.png' });
        await p.close();
      }));
    }
    await b.close();
    console.log(crashes ? 'CRASHES=' + crashes : 'OK', Date.now() - t, 'ms');
  } catch (e) { console.log('FAIL', String(e.message).split('\n')[0].slice(0, 160)); }
})();
