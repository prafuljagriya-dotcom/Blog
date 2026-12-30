#!/usr/bin/env node
/* Open a local copy of the audit desk, check that every page draws, and print the best clients and what to check first.
 *
 *   node read_desk.js DESK_DIR [saved-map-ranks.json] [--json]
 *
 * DESK_DIR holds index.html, the scripts and data/. The map ranks are the desk's saved "bl" documents: [{id, data}, ...].
 * It only reads. Exit code 1 means that a page has a problem and must not be published.
 */
const { chromium } = require('playwright'), fs = require('fs'), http = require('http'), path = require('path');
const args = process.argv.slice(2).filter(x => x !== '--json'), json = process.argv.includes('--json'), root = path.resolve(args[0] || '.');
const saved = args[1] ? JSON.parse(fs.readFileSync(args[1], 'utf8')) : [];
const TYPE = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json' };
const server = http.createServer((q, r) => {
  const f = path.join(root, decodeURIComponent(q.url.split('?')[0]).replace(/\/$/, '/index.html'));
  if (!f.startsWith(root)) { r.writeHead(403); return r.end(); }
  fs.readFile(f, (e, b) => { r.writeHead(e ? 404 : 200, { 'content-type': TYPE[path.extname(f)] || 'text/plain' }); r.end(e ? '' : b); });
}).listen(0, '127.0.0.1', async () => {
  const browser = await chromium.launch(), page = await browser.newPage({ viewport: { width: 1280, height: 900 } }), bad = [];
  page.on('console', m => m.type() === 'error' && !/ERR_|fonts\.g/.test(m.text()) && bad.push(m.text())); page.on('pageerror', e => bad.push(e.message));
  // a stand-in for the page's database, so that nothing is written to the real one
  await page.addInitScript(d => {
    const S = { bl: Object.fromEntries(d.map(x => [x.id, x.data || x])) }, L = {}, snap = k => ({ docs: Object.entries(S[k] || {}).map(([id, v]) => ({ id, data: () => v })) });
    window.fakeDb = () => ({
      doc: p => { const [k, id] = p.split('/'), w = async v => { (S[k] ??= {})[id] = { ...(S[k][id] || {}), ...v }; (L[k] || []).forEach(f => f(snap(k))); }; return { get: async () => ({ exists: !!S[k]?.[id], data: () => S[k]?.[id] }), set: w, update: w }; },
      collection: k => ({ onSnapshot: f => { (L[k] ??= []).push(f); setTimeout(() => f(snap(k)), 0); return () => {}; } }),
    });
  }, saved);
  await page.goto(`http://localhost:${server.address().port}/`); await page.waitForTimeout(1500);
  for (const h of await page.evaluate(() => VIEWS.map(v => v[0]))) {
    await page.evaluate(h => { location.hash = h; }, h); await page.waitForTimeout(h === 'check' || h === 'gmb' ? 900 : 300);
    const t = await page.evaluate(() => [!!document.querySelector('#main h1'), /undefined|NaN|\[object/.test(document.querySelector('#main').innerText)]);
    if (!t[0] || t[1]) bad.push(`page "${h}" ${t[0] ? 'shows a broken value' : 'did not draw'}`);
  }
  const out = await page.evaluate(() => {
    const all = topAll(), rank = all.filter(x => x.Overall != null).sort((a, b) => b.Overall - a.Overall), row = x => ({ name: x.c.name, tier: x.tier, overall: x.Overall, brightlocal: x.BrightLocal, google: x['Google profile'], aa: x.AgencyAnalytics, improvement: x.Improvement });
    const todo = IDX.filter(c => boardOf(c)).map(c => ({ c, L: checksOf(c).filter(x => !x.on) })), sum = k => todo.reduce((a, t) => a + t.L.filter(x => x.kind === k).length, 0);
    return { read: NOW.info, groups: all.reduce((a, x) => (a[x.lv] = (a[x.lv] || 0) + 1, a), {}), top: rank.slice(0, 20).map(row), lowest: rank.slice(-10).reverse().map(row), counts: { missing: sum('miss'), check: sum('check'), fix: sum('fix') },
      urgent: todo.flatMap(({ c, L }) => L.filter(x => /critical|high/.test(x.sev)).map(x => ({ client: c.name, tier: c.tier, urgency: x.sev, source: SRC[x.src], problem: x.t, detail: x.d }))).sort((a, b) => (a.urgency === 'critical' ? 0 : 1) - (b.urgency === 'critical' ? 0 : 1)) };
  });
  if (json) console.log(JSON.stringify(out, null, 1));
  else {
    console.log(`Google profiles up to ${out.read.gEnd}, AgencyAnalytics up to ${out.read.aEnd}. Year on year: ${out.read.yoy.g} clients from Google, ${out.read.yoy.a} from AgencyAnalytics.`);
    console.log('Best clients (overall | BrightLocal | Google profile | AgencyAnalytics | improvement)'); out.top.forEach((x, i) => console.log(`${i + 1}. ${x.name} (${x.tier}): ${x.overall} | ${x.brightlocal ?? '-'} | ${x.google ?? '-'} | ${x.aa ?? '-'} | ${x.improvement ?? '-'}`));
    console.log(`Open: ${out.counts.missing} missing, ${out.counts.check} to check, ${out.counts.fix} to fix. Urgent: ${out.urgent.length}.`); out.urgent.slice(0, 40).forEach(x => console.log(`- [${x.urgency}] ${x.client} (${x.tier}): ${x.problem}. ${x.detail}`));
  }
  console.error(bad.length ? 'DO NOT PUBLISH:\n' + [...new Set(bad)].join('\n') : 'All pages draw correctly.');
  await browser.close(); server.close(); process.exitCode = bad.length ? 1 : 0;
});
