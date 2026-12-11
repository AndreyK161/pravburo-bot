// Run with Playwright installed: node --test admin_bot/frontend/tests/broadcast-quotes.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const { test } = require('node:test');
const { chromium, firefox } = require('playwright');
const browserType = process.env.PLAYWRIGHT_BROWSER === 'firefox' ? firefox : chromium;

test('broadcast quotes: toggle, rich text, multiline paste and Telegram serialization', async () => {
  const root = path.resolve(__dirname, '..');
  const server = http.createServer((req, res) => {
    try {
      const file = path.resolve(root, '.' + req.url);
      if (!file.startsWith(root + path.sep)) throw Error('Invalid path');
      let body = fs.readFileSync(file);
      if (file.endsWith('index.html')) body = Buffer.from(body.toString().replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '') + '<style>.hidden{display:none}#tab-broadcast{display:block}#broadcastText{min-height:120px}</style>');
      res.setHeader('Content-Type', file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
      res.end(body);
    } catch { res.statusCode = 404; res.end(); }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await browserType.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH } : {}) });
    const page = await browser.newPage(); const errors = []; page.on('pageerror', e => errors.push(e.message));
    const origin = `http://127.0.0.1:${server.address().port}`;
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin || url.pathname.startsWith('/api/')) return route.abort();
      return route.continue();
    });
    await page.goto(origin + '/index.html');
    await page.evaluate(async () => { window.broadcastTest = await import('/js/broadcast.js'); });
    const serialize = () => page.evaluate(() => window.broadcastTest.editorToTelegramHtml());
    const quote = page.getByRole('button', { name: '❝ Цитата', exact: true });
    await page.evaluate(() => {
      const editor = document.getElementById('broadcastText');
      editor.innerHTML = '<div>Начало</div><div>А если <b>пособия &amp; выплаты</b> спишут?</div><div>Конец</div>';
      editor.focus(); const range = document.createRange(); range.selectNodeContents(editor.children[1]);
      getSelection().removeAllRanges(); getSelection().addRange(range);
    });
    await quote.click();
    const result = await serialize();
    assert.match(result, /Начало\n+<blockquote>А если <b>пособия &amp; выплаты<\/b> спишут\?<\/blockquote>\n+Конец/);
    assert.equal(await page.locator('#broadcastText blockquote').count(), 1);
    assert.equal(await quote.getAttribute('aria-pressed'), 'true');
    await quote.click(); assert.doesNotMatch(await serialize(), /blockquote/);
    assert.match(await serialize(), /<b>пособия &amp; выплаты<\/b>/);
    await page.evaluate(() => {
      const editor = document.getElementById('broadcastText'); editor.innerHTML = '<div>Один</div><div><i>Два</i></div><div>Три</div>';
      editor.focus(); const range = document.createRange(); range.setStartBefore(editor.children[0]); range.setEndAfter(editor.children[1]);
      getSelection().removeAllRanges(); getSelection().addRange(range);
    });
    await quote.click(); const multiple = await serialize();
    assert.match(multiple, /<blockquote>/); assert.match(multiple, /Один/); assert.match(multiple, /<i>Два<\/i>/); assert.match(multiple, /Три/);
    assert.doesNotMatch(multiple, /<blockquote>[^]*<blockquote>[^]*<\/blockquote>[^]*<\/blockquote>/);
    await page.evaluate(() => {
      const editor = document.getElementById('broadcastText'); editor.innerHTML = '';
      // Firefox enables editing commands only during a real user gesture.
      editor.addEventListener('click', () => {
        const range = document.createRange(); range.selectNodeContents(editor); getSelection().removeAllRanges(); getSelection().addRange(range);
        const data = new DataTransfer(); data.setData('text/html', '<p>До</p><blockquote onclick="alert(1)">Цитата <b>жирная</b><br>продолжение</blockquote><p>После</p>');
        const event = new ClipboardEvent('paste', {bubbles:true, cancelable:true});
        Object.defineProperty(event, 'clipboardData', {value:data});
        editor.dispatchEvent(event);
      }, {once:true});
    });
    await page.locator('#broadcastText').click();
    const pasted = await serialize(); assert.match(pasted, /<blockquote>Цитата <b>жирная<\/b>\nпродолжение<\/blockquote>/);
    assert.match(pasted, /До\n/); assert.match(pasted, /\nПосле/); assert.doesNotMatch(pasted, /onclick/);
    await page.evaluate(() => { document.getElementById('broadcastText').innerHTML = '<blockquote>Первый<blockquote>Второй</blockquote>Третий</blockquote>'; });
    const nested = await serialize(); assert.equal((nested.match(/<blockquote>/g) || []).length, 1); assert.match(nested, /Первый\nВторой\nТретий/);
    assert.deepEqual(errors, []);
  } finally { if (browser) await browser.close(); await new Promise(resolve => server.close(resolve)); }
});
