const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {execFileSync} = require('node:child_process');
const {test} = require('node:test');
const {chromium} = require('playwright');

test('video note controls, validation, test tag, send and schedule payloads', async () => {
  const root = path.resolve(__dirname, '..');
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'broadcast-video-ui-'));
  for (const [name, size] of [['square', '64x64'], ['wide', '128x64']]) {
    execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', `color=c=blue:s=${size}:d=0.5`, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', path.join(temp, `${name}.mp4`)]);
  }
  const server = http.createServer((req, res) => {
    try {
      const file = path.resolve(root, '.' + req.url);
      if (!file.startsWith(root + path.sep)) throw Error('Invalid path');
      let body = fs.readFileSync(file);
      if (file.endsWith('index.html')) body = Buffer.from(body.toString().replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '') + '<style>.hidden{display:none}#tab-broadcast{display:block}</style>');
      res.setHeader('Content-Type', file.endsWith('.js') ? 'application/javascript' : 'text/html; charset=utf-8');
      res.end(body);
    } catch { res.statusCode = 404; res.end(); }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await chromium.launch({headless:true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH} : {})});
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const origin = `http://127.0.0.1:${server.address().port}`;
    await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    await page.goto(origin + '/index.html');
    await page.evaluate(async () => {
      window.sentForms = [];
      window.fetch = async (url, options = {}) => {
        if (options.body instanceof FormData) window.sentForms.push({url, fields:Object.fromEntries([...options.body].map(([k,v]) => [k, v instanceof File ? v.name : v]))});
        const data = url === '/api/tags' ? [{id:7,name:'Разраб'}] : url === '/api/broadcast' ? {broadcast_id:'test',total:1} : url === '/api/broadcast/schedule' ? {id:'scheduled'} : url === '/api/broadcast/scheduled' ? [] : {done:true,sent:1,total:1,blocked:0,failed:0,errors:[]};
        return new Response(JSON.stringify(data), {status:200});
      };
      window.broadcastModule = await import('/js/broadcast.js');
      await window.broadcastModule.loadBroadcastTags();
      document.getElementById('broadcastText').innerHTML = '<b>Сохранённый текст</b>';
    });
    await page.selectOption('#broadcastType', 'video_note');
    assert.equal(await page.locator('#broadcastTextSection').isVisible(), false);
    assert.equal(await page.locator('#broadcastSendVk').isDisabled(), true);
    assert.equal(await page.locator('#broadcastSendVk').getAttribute('data-platform-toggle'), 'false');
    await page.click('#broadcastSendBtn');
    assert.match(await page.locator('#broadcastResult').textContent(), /Загрузите видео/);
    await page.setInputFiles('#broadcastVideo', path.join(temp, 'wide.mp4'));
    await page.waitForFunction(() => document.getElementById('broadcastVideoStatus').textContent.includes('Нужно квадратное'));
    await page.click('#broadcastSendBtn');
    assert.equal(await page.evaluate(() => window.sentForms.length), 0);
    await page.setInputFiles('#broadcastVideo', path.join(temp, 'square.mp4'));
    await page.waitForFunction(() => document.getElementById('broadcastVideoStatus').textContent.includes('64 × 64'));
    assert.equal(await page.locator('#broadcastVideoPreview').evaluate(el => getComputedStyle(el).borderRadius), '50%');
    await page.click('#broadcastTestTagBtn');
    assert.equal(await page.locator('#broadcastTag').inputValue(), '7');
    await page.click('#broadcastSendBtn');
    await page.click('#confirmModalConfirm');
    await page.waitForFunction(() => window.sentForms.length === 1);
    const first = await page.evaluate(() => window.sentForms[0]);
    assert.equal(first.fields.message_type, 'video_note');
    assert.equal(first.fields.video_note, 'square.mp4');
    assert.equal(first.fields.text, '');
    assert.equal(first.fields.send_vk, 'false');
    assert.equal(first.fields.tag_id, '7');
    assert.equal(first.fields.image, undefined);
    await page.waitForFunction(() => document.getElementById('broadcastType').value === 'message');
    await page.selectOption('#broadcastType', 'video_note');
    await page.setInputFiles('#broadcastVideo', path.join(temp, 'square.mp4'));
    await page.waitForFunction(() => document.getElementById('broadcastVideoStatus').textContent.includes('64 × 64'));
    await page.fill('#broadcastScheduleAt', '2099-12-23T12:00');
    await page.locator('#confirmModalOverlay').waitFor({state:'hidden'});
    await page.click('#broadcastScheduleBtn');
    await page.click('#confirmModalConfirm');
    await page.waitForFunction(() => window.sentForms.length === 2);
    const second = await page.evaluate(() => window.sentForms[1]);
    assert.equal(second.url, '/api/broadcast/schedule');
    assert.equal(second.fields.message_type, 'video_note');
    assert.ok(second.fields.scheduled_at);
    await page.waitForFunction(() => document.getElementById('broadcastType').value === 'message');
    await page.selectOption('#broadcastType', 'video_note');
    await page.setInputFiles('#broadcastVideo', path.join(temp, 'wide.mp4'));
    await page.waitForFunction(() => document.getElementById('broadcastVideoStatus').textContent.includes('Нужно квадратное'));
    await page.selectOption('#broadcastType', 'video');
    await page.waitForFunction(() => document.getElementById('broadcastVideoStatus').textContent.includes('128 × 64'));
    assert.equal(await page.locator('#broadcastTextSection').isVisible(), true);
    assert.equal(await page.locator('#broadcastImageSection').isVisible(), false);
    assert.equal(await page.locator('#broadcastVideoPreview').evaluate(el => getComputedStyle(el).borderRadius), '12px');
    await page.evaluate(() => {document.getElementById('broadcastText').innerHTML='<b>Подпись к видео</b>';});
    await page.locator('#confirmModalOverlay').waitFor({state:'hidden'});
    await page.click('#broadcastSendBtn');
    await page.click('#confirmModalConfirm');
    await page.waitForFunction(() => window.sentForms.length === 3);
    const third = await page.evaluate(() => window.sentForms[2]);
    assert.equal(third.fields.message_type, 'video');
    assert.equal(third.fields.video_note, 'wide.mp4');
    assert.equal(third.fields.text, '<b>Подпись к видео</b>');
    assert.equal(third.fields.image, undefined);
    assert.deepEqual(errors, []);
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
    fs.rmSync(temp, {recursive:true,force:true});
  }
});
