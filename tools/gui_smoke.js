/* jsdom GUI smoke for the IIC1 comparison window + independent acceptance card.
 *
 * No real browser is available in this environment (no Playwright/Chromium and
 * no network install). This script drives the real served page under jsdom 24
 * with Node's fetch/atob and a stubbed 2D canvas, and exercises the exact
 * user path required by the task:
 *
 *   page load (auto demo settles)
 *   -> choose 验收回归样例 radio + hand_wrap_restart
 *   -> click “从压缩对照窗口打开该回归样例”
 *   -> click “编码并逐样本对照” (production /api/encode)
 *   -> automatic independent reference verification (/api/acceptance-verify)
 *   -> click “运行验收套件” (/api/acceptance-suite)
 *
 * Run:  node /workspace/tools/gui_smoke.js [baseUrl]
 * jsdom is installed under /tmp/guismoke/node_modules (untrusted download
 * directory); this script itself lives in the repo tools/ directory.
 */

'use strict';

const path = require('path');
const { JSDOM, VirtualConsole } = require('/tmp/guismoke/node_modules/jsdom');

const BASE = process.argv[2] || 'http://127.0.0.1:8765';
const JSDOM_DIR = '/tmp/guismoke/node_modules';

const failures = [];
const consoleLines = [];
function record(level, args) {
  const text = args.map((a) => {
    try { return typeof a === 'string' ? a : JSON.stringify(a); } catch { return String(a); }
  }).join(' ');
  consoleLines.push(`[${level}] ${text}`);
  if (level === 'error' || level === 'jsdomError') failures.push(text);
}

const virtualConsole = new VirtualConsole();
virtualConsole.on('error', (...a) => record('error', a));
virtualConsole.on('warn', (...a) => record('warn', a));
virtualConsole.on('log', (...a) => record('log', a));
virtualConsole.on('jsdomError', (err) => {
  record('jsdomError', [err && err.stack ? err.stack : String(err)]);
});

function make2dContext(window) {
  const noop = () => {};
  const ctx = {
    createImageData: (w, h) => ({
      width: w, height: h, data: new window.Uint8ClampedArray(Math.max(0, w) * Math.max(0, h) * 4),
    }),
    getImageData: (x, y, w, h) => ({ data: new window.Uint8ClampedArray(w * h * 4) }),
    putImageData: noop,
    drawImage: noop,
    measureText: () => ({ width: 10 }),
    setTransform: noop, resetTransform: noop,
    save: noop, restore: noop, scale: noop, translate: noop, rotate: noop,
    fillRect: noop, clearRect: noop, strokeRect: noop,
    beginPath: noop, closePath: noop, moveTo: noop, lineTo: noop, bezierCurveTo: noop,
    arc: noop, rect: noop, fill: noop, stroke: noop,
    fillText: noop, strokeText: noop,
  };
  return new Proxy(ctx, {
    get(target, prop) {
      if (prop in target) return target[prop];
      return noop;
    },
    set() { return true; },
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitUntil(label, fn, { timeout = 90000, interval = 120 } = {}) {
  const t0 = Date.now();
  let lastErr = null;
  while (Date.now() - t0 < timeout) {
    try {
      const value = fn();
      if (value) return value;
    } catch (e) { lastErr = e; }
    await sleep(interval);
  }
  throw new Error(`waitUntil timed out: ${label}${lastErr ? ` — ${lastErr.message}` : ''}`);
}

function assert(cond, msg) {
  if (!cond) { failures.push('ASSERT: ' + msg); console.error('ASSERT FAIL:', msg); }
  else console.log('  ok -', msg);
}

async function main() {
  console.log(`[gui-smoke] fetching index from ${BASE}`);
  const htmlResp = await fetch(BASE + '/', { timeout: 15000 });
  if (!htmlResp.ok) throw new Error(`index fetch failed: HTTP ${htmlResp.status}`);
  const html = await htmlResp.text();

  const dom = new JSDOM(html, {
    url: BASE + '/',
    runScripts: 'dangerously',
    resources: 'usable',
    virtualConsole,
    beforeParse(window) {
      window.fetch = (url, opts) => globalThis.fetch(new URL(String(url), BASE).toString(), opts);
      window.atob = (s) => globalThis.atob(s);
      window.btoa = (s) => globalThis.btoa(s);
      window.__smokeErrors = [];
      window.addEventListener('error', (e) => {
        window.__smokeErrors.push('error: ' + (e.message || e.error));
      });
      window.addEventListener('unhandledrejection', (e) => {
        window.__smokeErrors.push('unhandledrejection: ' + (e.reason && e.stack || e.reason));
      });
      window.HTMLCanvasElement.prototype.getContext = function () {
        return make2dContext(window);
      };
    },
  });

  const doc = dom.window.document;
  const $ = (id) => doc.getElementById(id);

  // 1) Regression case list populated by init's loadRegressionCases().
  await waitUntil('regression case options', () => $('regCaseSelect') && $('regCaseSelect').options.length === 6);
  const caseIds = [...$('regCaseSelect').options].map((o) => o.value);
  assert(caseIds[0] === 'hand_wrap_restart', `regression list loaded (${caseIds.join(',')})`);

  // 2) Let the automatic first-paint demo (pattern -> encode -> chunkcheck ->
  //    acceptance verify without a linked case) fully settle to avoid races.
  await waitUntil('auto demo encode done pill', () => {
    const pill = $('runStatusPill');
    return pill && pill.classList.contains('done') && /编码完成/.test($('runStatusText').textContent);
  }, { timeout: 120000 });
  console.log('  demo pill:', $('runStatusText').textContent);
  await waitUntil('demo acceptance verdict (unlinked)', () => {
    const v = $('accVerdict');
    return v && !v.hidden && v.classList.contains('ok') && /未关联回归样例/.test(v.textContent);
  }, { timeout: 60000 });
  assert($('resultPanel').hidden === false, 'auto demo rendered result panel');
  assert(/9,?216/.test($('verdict').textContent) || /9216/.test($('verdict').textContent),
    'auto demo verdict reports 9216 samples all identical');
  assert($('accStageTable').querySelectorAll('tbody tr').length === 24,
    'demo independent stage preview has 24 rows');

  // 3) Switch source mode to regression and open the hand-wrap golden case.
  const regRadio = doc.querySelector('input[name="sourceMode"][value="regression"]');
  regRadio.checked = true;
  regRadio.dispatchEvent(new dom.window.Event('change', { bubbles: true }));
  assert($('source-regression-box').hidden === false, 'regression source box visible after radio change');

  $('regCaseSelect').value = 'hand_wrap_restart';
  $('loadRegCaseBtn').click();

  await waitUntil('regression case loaded into source pipeline', () => {
    const meta = $('regCaseMeta');
    return meta && !meta.hidden && $('optPredictor').value === '1'
      && $('optEntropy').value === 'gr' && $('optBlockRows').value === '1'
      && $('encodeBtn').disabled === false;
  }, { timeout: 30000 });
  assert($('regCaseSelect').value === 'hand_wrap_restart', 'regression select value is hand_wrap_restart');
  assert(/行尾极值/.test($('regCaseMeta').textContent), 'regression meta shows the case title');
  assert(/回归样例已打开/.test($('runStatusText').textContent), 'status pill shows case opened');

  // 4) Encode via the real GUI button -> production /api/encode.
  $('encodeBtn').click();
  await waitUntil('regression encode done (12 samples)', () => {
    const pill = $('runStatusPill');
    return pill && pill.classList.contains('done')
      && /编码完成 · 12 样本 · 主对照不一致 0/.test($('runStatusText').textContent);
  }, { timeout: 60000 });
  assert($('resultPanel').hidden === false, 'result panel visible after regression encode');
  assert($('verdict').className === 'verdict ok', 'main compare verdict is ok');
  assert(/12 个样本逐点完全一致/.test($('verdict').textContent), 'main verdict text: 12 samples identical');
  assert($('diffAnomalyBox').hidden === false
    && /扫描全部 12 个样本/.test($('diffAnomalyList').textContent)
    && /差均为 0/.test($('diffAnomalyList').textContent),
    'diff anomaly box scans all 12 samples and reports zero differences');

  // 5) Automatic independent acceptance verify for the linked regression case.
  await waitUntil('independent acceptance verdict ok', () => {
    const v = $('accVerdict');
    return v && !v.hidden && v.classList.contains('ok')
      && /与回归样例原图逐点一致/.test(v.textContent);
  }, { timeout: 60000 });
  assert($('accSummary').hidden === false, 'acceptance summary cards visible');
  assert(/逐样本一致/.test($('accSummary').textContent) && />是</.test($('accSummary').innerHTML),
    'acceptance summary shows per-sample match = 是');
  assert($('accAnomalyBox').hidden === false
    && /无异常坐标/.test($('accAnomalyList').textContent), 'acceptance anomaly list empty');
  const stageRows = $('accStageTable').querySelectorAll('tbody tr');
  assert(stageRows.length === 12, `stage table lists all 12 stages (got ${stageRows.length})`);
  const firstRow = stageRows[0].textContent.replace(/\s+/g, ' ').trim();
  console.log('  first stage row:', firstRow);
  assert(/anchor-seed/.test($('accStageTable').querySelector('tbody').textContent),
    'stage table contains anchor-seed rule');
  assert($('accVerifyBtn').disabled === false, 'manual re-verify button enabled after encode');

  // 6) Run the acceptance suite from the GUI button.
  $('accSuiteBtn').click();
  await waitUntil('suite summary rendered', () =>
    /套件全部通过/.test($('accSuiteBody').textContent)
    && /21\/21 检查/.test($('accSuiteBody').textContent), { timeout: 120000 });
  const passChecks = $('accSuiteBody').querySelectorAll('.suite-check.pass').length;
  const failChecks = $('accSuiteBody').querySelectorAll('.suite-check.fail').length;
  assert(passChecks >= 21 && failChecks === 0, `suite list ${passChecks} pass / ${failChecks} fail`);
  assert(/资源上限自检=true/.test($('accSuiteBody').textContent), 'suite body shows resource self-test true');
  assert(/missing-restart\/ref → rejected @ seed/.test($('accSuiteBody').textContent),
    'suite body lists bounded missing-restart probe at seed stage');

  // 7) Drain timers / late promises, then inspect window errors.
  await sleep(800);
  const windowErrors = dom.window.__smokeErrors || [];
  assert(windowErrors.length === 0, `no window error/unhandled rejection (${windowErrors.join(' | ')})`);

  dom.window.close();

  const jsdomErrors = consoleLines.filter((l) => l.startsWith('[jsdomError]') || l.startsWith('[error]'));
  console.log('\n[gui-smoke] console error/jsdomError lines:', jsdomErrors.length);
  jsdomErrors.slice(0, 20).forEach((l) => console.log('  ' + l.slice(0, 500)));

  if (failures.length) {
    console.error(`\n[gui-smoke] FAILED with ${failures.length} issue(s):`);
    failures.forEach((f) => console.error(' - ' + f));
    process.exit(1);
  }
  console.log('\n[gui-smoke] PASS: jsdom exercised regression open -> encode -> independent verify -> suite.');
  process.exit(0);
}

main().catch((e) => {
  console.error('[gui-smoke] FATAL:', e && e.stack ? e.stack : e);
  process.exit(2);
});
