// Playwright round trip: question -> answer -> approval gate -> run succeeded. Env: BASE (server url), OUT (dir).
const { chromium } = require('playwright');
(async () => {
  const base = process.env.BASE, out = process.env.OUT || '/tmp';
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1100, height: 800 } });
  const log = [];
  try {
    await p.goto(base);
    await p.waitForSelector('[data-testid=inbox-item]', { timeout: 20000 });
    log.push('question card shown: ' + (await p.textContent('[data-testid=inbox-item]')).slice(0, 60));
    const send = p.locator('[data-testid=send-answers]');
    if (!(await send.isDisabled())) throw new Error('send must be disabled until every question has an answer');
    await p.fill('[data-testid=answer-0]', 'postgres');
    await p.fill('[data-testid=answer-1]', '5432');
    await p.screenshot({ path: out + '/1-question.png' });
    await send.click();
    await p.waitForSelector('[data-testid=choice-approve]', { timeout: 20000 });
    log.push('gate shown after resume: ' + (await p.textContent('.gate-question')));
    await p.click('summary');
    await p.screenshot({ path: out + '/2-gate.png' });
    await p.click('[data-testid=choice-approve]');
    await p.waitForSelector('[data-testid=inbox-empty]', { timeout: 20000 });
    await p.click('[data-testid=tab-runs]');
    await p.waitForFunction(() => document.querySelector('[data-testid=run-status]')?.textContent === 'succeeded', null, { timeout: 20000 });
    await p.screenshot({ path: out + '/3-runs.png' });
    log.push('run status: ' + (await p.textContent('[data-testid=run-status]')));
    console.log('E2E-OK ' + JSON.stringify(log));
  } catch (e) {
    await p.screenshot({ path: out + '/fail.png' }).catch(() => {});
    console.log('E2E-FAIL ' + e.message + ' ' + JSON.stringify(log));
  }
  await b.close();
})();
