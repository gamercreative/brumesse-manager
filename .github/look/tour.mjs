// Temporary: every page with made-up readings
import {createRequire} from 'node:module'; import {mkdirSync} from 'node:fs'; import {rich} from './rich.mjs';
const kind = createRequire(import.meta.url)('playwright')[process.env.BROWSER || 'chromium'], [,, url, out, w = 1180, h = 792, only = '', schemes = 'dark,light', full = ''] = process.argv; mkdirSync(out, {recursive: true});
const b = await kind.launch();
await Promise.all(schemes.split(',').map(async scheme => {
  const p = await b.newPage({viewport: {width: +w, height: +h}, colorScheme: scheme, deviceScaleFactor: 1, timezoneId: 'UTC'}); p.on('pageerror', e => console.log(scheme, 'error', e.message)); p.on('console', m => m.type() === 'error' && console.log(scheme, m.text().slice(0, 200)));
  await rich(p); await p.goto(url); await p.waitForFunction(() => document.querySelectorAll('#nav [data-page]').length > 5); await p.waitForTimeout(300);
  const ids = only ? only.split(',') : await p.$$eval('#nav [data-page]:not(.hidden)', a => a.map(x => x.dataset.page)); if (scheme === 'dark') console.log(ids.join(' '));
  for (const id of ids) {
    await p.click(`#nav [data-page="${id}"]`); await p.waitForTimeout(700); if (id === 'chat') { await p.click('[data-chat="c1"]'); await p.waitForTimeout(500); } if (id === 'fans') await p.waitForTimeout(9500);
    await p.evaluate(() => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = a.animationName === 'round' ? 700 : 0; } });
    if (full) { const long = await p.evaluate(() => { const v = document.querySelector('#view'); return v.scrollHeight - v.clientHeight; }); if (long > 0) { await p.setViewportSize({width: +w, height: +h + long}); await p.waitForTimeout(200); } }
    await p.screenshot({path: `${out}/${id}-${scheme}.jpg`, type: "jpeg", quality: 82}); await p.setViewportSize({width: +w, height: +h});
  }
}));
for (const c of b.contexts()) for (const p of c.pages()) await p.unrouteAll({behavior: 'ignoreErrors'}); await b.close();
