// Playwright round trip: question -> answer -> approval gate -> run succeeded. Env: BASE (server url), OUT (dir).
const { chromium } = require('playwright');
(async () => {
  const base = process.env.BASE, out = process.env.OUT || '/tmp';
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1100, height: 800 } });
  const log = [];
  try {
    // The container reaches the server through the host; the forward into WSL can appear a moment after the port opens.
    for (let attempt = 1; ; attempt++) {
      try { await p.goto(base); break; }
      catch (e) { if (attempt >= 20 || !String(e).includes('ERR_CONNECTION_REFUSED')) throw e; await p.waitForTimeout(500); }
    }
    await p.waitForSelector('[data-testid=inbox-item]', { timeout: 20000 });
    log.push('question card shown: ' + (await p.textContent('[data-testid=inbox-item]')).slice(0, 60));
    // A new card starts folded shut; its header still says how long it waits. Open it before reading or answering it.
    const toggle = p.locator('[data-testid=inbox-toggle]').first();
    if ((await toggle.getAttribute('aria-expanded')) !== 'false') throw new Error('a new card must start folded shut');
    if (!(await p.textContent('[data-testid=inbox-when]')).includes('waiting')) throw new Error('a folded card must say how long it waits');
    await toggle.click();
    await p.waitForSelector('[data-testid=answer-0]', { state: 'visible', timeout: 5000 });
    const term = p.locator('[data-testid=inbox-item] a.term').first();
    if ((await term.getAttribute('data-tip')) !== 'One execution of a flow.') throw new Error('glossary tooltip missing');
    if (!(await p.textContent('.briefing')).includes('cannot start until')) throw new Error('briefing missing');
    await term.hover();
    await p.screenshot({ path: out + '/0-tooltip.png' });
    const [tab] = await Promise.all([p.context().waitForEvent('page'), term.click()]);
    await tab.waitForSelector('[data-testid=glossary-entry].focus', { timeout: 10000 });
    await tab.fill('[data-testid=glossary-filter]', 'pauses');
    if ((await tab.locator('[data-testid=glossary-entry]').count()) !== 1) throw new Error('filter must narrow the list');
    log.push('glossary tab opened on the term, filter works');
    await tab.close();
    // In-progress indicator: show the Run as running (response faked) and look for the spinners.
    await p.route('**/api/runs', async (route) => {
      const res = await route.fetch(); const runs = await res.json();
      runs.forEach((r) => { r.status = 'running'; });
      await route.fulfill({ response: res, json: runs });
    });
    await p.click('[data-testid=tab-board]');
    await p.waitForSelector('[data-testid=board-card] .pill[data-working=true] .spinner', { timeout: 10000 });
    await p.waitForSelector('[data-testid=tab-board] .spinner', { timeout: 8000 }); // the tab polls every 4 s
    await p.screenshot({ path: out + '/0-working.png' });
    await p.unroute('**/api/runs');
    await p.click('[data-testid=tab-inbox]');
    log.push('spinner shown for a working run');
    // Cards fold shut from their header; the choice survives polling and a reload; "Expand all" opens them again, also after a reload.
    await p.waitForSelector('[data-testid=inbox-toggle][aria-expanded=true]', { timeout: 20000 });
    await toggle.click();
    await p.waitForSelector('[data-testid=answer-0]', { state: 'hidden', timeout: 5000 });
    await p.reload();
    await p.waitForSelector('[data-testid=inbox-toggle][aria-expanded=false]', { timeout: 20000 });
    await p.waitForTimeout(2500); // one poll later it is still shut
    if (await p.isVisible('[data-testid=answer-0]')) throw new Error('a folded card must stay folded');
    await p.click('[data-testid=inbox-expand-all]');
    await p.waitForSelector('[data-testid=answer-0]', { state: 'visible', timeout: 5000 });
    await p.reload();
    await p.waitForSelector('[data-testid=answer-0]', { state: 'visible', timeout: 20000 });
    log.push('cards fold and unfold');
    const send = p.locator('[data-testid=send-answers]');
    if (!(await send.isDisabled())) throw new Error('send must be disabled until every question has an answer');
    await p.fill('[data-testid=answer-0]', 'postgres');
    await p.fill('[data-testid=answer-1]', '5432');
    await p.fill('[data-testid=remarks]', 'Keep it simple.');
    await p.screenshot({ path: out + '/1-question.png' });
    await send.click();
    await p.waitForSelector('[data-testid=choice-approve]', { state: 'attached', timeout: 20000 });
    await p.locator('[data-testid=inbox-item]', { has: p.locator('[data-testid=choice-approve]') }).locator('[data-testid=inbox-toggle]').click();
    await p.waitForSelector('[data-testid=choice-approve]', { state: 'visible', timeout: 5000 });
    log.push('gate shown after resume: ' + (await p.textContent('.gate-question')));
    await p.click('summary');
    await p.screenshot({ path: out + '/2-gate.png' });
    await p.click('[data-testid=choice-approve]');
    await p.waitForSelector('[data-testid=inbox-empty]', { timeout: 20000 });
    // The answered question and the approval stay readable under "Handled", folded shut, newest first.
    await p.click('[data-testid=inbox-view-handled]');
    await p.waitForFunction(() => document.querySelectorAll('[data-testid=handled-item]').length === 2, null, { timeout: 10000 });
    await p.locator('[data-testid=handled-item] [data-testid=inbox-toggle]').first().click();
    if (!(await p.textContent('[data-testid=handled-decision]')).includes('Approve the plan')) throw new Error('the handled card must show the decision');
    await p.screenshot({ path: out + '/2b-handled.png' });
    await p.click('[data-testid=inbox-view-open]');
    log.push('handled items listed');
    await p.click('[data-testid=tab-runs]');
    await p.waitForFunction(() => document.querySelector('[data-testid=run-status]')?.textContent === 'succeeded', null, { timeout: 20000 });
    await p.screenshot({ path: out + '/3-runs.png' });
    log.push('run status: ' + (await p.textContent('[data-testid=run-status]')));
    // Clicking a card opens the details pane on the right; its history comes from the Run's details, even when the list of Runs has none.
    await p.route('**/api/runs', async (route) => {
      const res = await route.fetch(); const runs = await res.json();
      runs.forEach((r) => { delete r.history; });
      await route.fulfill({ response: res, json: runs });
    });
    const detail = p.waitForRequest((req) => /\/api\/runs\/gh-12\/r1$/.test(req.url()), { timeout: 10000 });
    await p.click('[data-testid=tab-board]');
    const card = p.locator('[data-testid=board-card]').first();
    await card.click({ position: { x: 8, y: 8 } });
    await detail;
    await p.waitForSelector('[data-testid=run-pane] [data-testid=history] li', { timeout: 10000 });
    await p.unroute('**/api/runs');
    if ((await card.getAttribute('aria-pressed')) !== 'true') throw new Error('the selected card must be highlighted');
    if (!(await p.textContent('[data-testid=pane-status]')).includes('succeeded')) throw new Error('pane must show the status');
    if ((await p.locator('[data-testid=pane-step]').count()) < 1) throw new Error('pane must list the steps');
    await p.waitForSelector('[data-testid=pane-cost]');
    const pane = await p.locator('[data-testid=run-pane]').boundingBox();
    if (pane.width < 380 || pane.x + pane.width < 1000) throw new Error('the pane must be wide and on the right: ' + JSON.stringify(pane));
    if (!(await p.evaluate(() => location.hash)).endsWith('/board/gh-12/r1')) throw new Error('the selection must be in the address');
    log.push('details pane shows the run, its steps and its history');
    await p.waitForTimeout(2500); // the board polls: the selection stays
    const boardBox = await p.locator('[data-testid=board]').boundingBox();
    const paneBox = await p.locator('[data-testid=run-pane]').boundingBox();
    if (boardBox.x + boardBox.width > paneBox.x + 1) throw new Error('the board must make room for the pane, not run under it: '
      + JSON.stringify({ board: boardBox, pane: paneBox }));
    await p.screenshot({ path: out + '/4-pane.png' });
    log.push('the board gives way to the pane');
    await p.reload();
    await p.waitForSelector('[data-testid=run-pane] [data-testid=history] li', { timeout: 20000 });
    log.push('the pane survives polling and a reload');
    await p.keyboard.press('Escape');
    await p.waitForSelector('[data-testid=run-pane]', { state: 'detached', timeout: 5000 });
    await card.click({ position: { x: 8, y: 8 } });
    await p.waitForSelector('[data-testid=run-pane]', { timeout: 5000 });
    await p.click('[data-testid=pane-close]');
    await p.waitForSelector('[data-testid=run-pane]', { state: 'detached', timeout: 5000 });
    await card.click({ position: { x: 8, y: 8 } });
    await card.click({ position: { x: 8, y: 8 } }); // the same card again closes it
    await p.waitForSelector('[data-testid=run-pane]', { state: 'detached', timeout: 5000 });
    log.push('Escape, the close button and the same card close the pane');
    // Maintenance: Ticket status is a sub tab; Clean up lists the done ticket that is still on the board.
    await p.click('[data-testid=tab-maintenance]');
    await p.waitForSelector('[data-testid=ticket-status-empty]', { timeout: 5000 });
    await p.click('[data-testid=maintenance-view-cleanup]');
    await p.waitForSelector('[data-testid=cleanup-row][data-ticket=gh-12]', { timeout: 10000 });
    await p.screenshot({ path: out + '/5-cleanup.png' });
    log.push('Maintenance lists the done ticket under Clean up');
    // The bin on a Done card asks first; after yes the card leaves the board, and Clean up has nothing left.
    await p.click('[data-testid=tab-board]');
    await p.click('[data-testid=board-card] [data-testid=card-bin]');
    if (await p.isVisible('[data-testid=run-pane]')) throw new Error('the bin must not open the pane');
    await p.click('[data-testid=card-bin-no]');
    await p.click('[data-testid=board-card] [data-testid=card-bin]');
    await p.click('[data-testid=card-bin-yes]');
    await p.waitForSelector('[data-testid=board-card]', { state: 'detached', timeout: 10000 });
    await p.click('[data-testid=tab-maintenance]');
    await p.click('[data-testid=maintenance-view-cleanup]');
    await p.waitForSelector('[data-testid=cleanup-empty]', { timeout: 10000 });
    log.push('the bin takes a done card off the board');
    console.log('E2E-OK ' + JSON.stringify(log));
  } catch (e) {
    await p.screenshot({ path: out + '/fail.png' }).catch(() => {});
    console.log('E2E-FAIL ' + e.message + ' ' + JSON.stringify(log));
  }
  await b.close();
})();
