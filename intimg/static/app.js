/* IIC1 integer image comparison window — vanilla JS, no external dependencies.
 * All compression / reconstruction / difference arithmetic happens in the
 * Python backend; this file only loads input, calls the API and renders the
 * returned real samples.
 */
'use strict';

const $ = (id) => document.getElementById(id);

const state = {
  source: null,          // { spec: {width,height,channels,bits,layout}, samples: number[] }
  lastEncode: null,      // /api/encode response
  lastIic: null,         // Uint8Array
  inspect: null,        // /api/decode response
  inspectIic: null,     // Uint8Array
  regressionCaseId: null, // catalog regression case currently loaded (if any)
  accVerify: null,       // last /api/acceptance-verify response
  statusTimer: null,
  statusStartedAt: 0,
};

const SEG_COLORS = {
  magic: '#64748b',
  hdr: '#8b5cf6',
  blk_meta: '#f59e0b',
  seed: '#ec4899',
  entropy: '#22d3ee',
  blk_framing: '#94a3b8',
  trl: '#34d399',
};

/* ------------------------------------------------------------------ utils */

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function fmtInt(n) {
  return Number(n).toLocaleString('en-US');
}

function bytesFromB64(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function apiJSON(url, obj) {
  const resp = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(obj),
  });
  let data = null;
  try { data = await resp.json(); } catch (_) { /* non-JSON error */ }
  if (!resp.ok || !data || data.ok === false) {
    const msg = (data && data.error && data.error.message) || `HTTP ${resp.status}`;
    const err = new Error(msg);
    err.status = resp.status;
    return Promise.reject(err);
  }
  return data;
}

async function apiGetJSON(url) {
  const resp = await fetch(url, { method: 'GET' });
  let data = null;
  try { data = await resp.json(); } catch (_) { /* non-JSON */ }
  if (!resp.ok || !data || data.ok === false) {
    const msg = (data && data.error && data.error.message) || `HTTP ${resp.status}`;
    const err = new Error(msg);
    err.status = resp.status;
    return Promise.reject(err);
  }
  return data;
}

async function apiBytes(url, bytes, query = '') {
  const resp = await fetch(url + (query ? '?' + query : ''), {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: bytes,
  });
  let data = null;
  try { data = await resp.json(); } catch (_) {}
  if (!resp.ok || !data || data.ok === false) {
    const msg = (data && data.error && data.error.message) || `HTTP ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

function showError(el, msg) {
  el.hidden = false;
  el.textContent = '异常：' + msg;
}
function clearError(el) { el.hidden = true; el.textContent = ''; }

/* ------------------------------------------------------------- coordinate */

function sampleAt(samples, spec, x, y, c) {
  return samples[indexAt(spec, x, y, c)];
}

function indexAt(spec, x, y, c) {
  const W = spec.width, H = spec.height, C = spec.channels;
  if (spec.layout === 1) return c * W * H + y * W + x;
  return (y * W + x) * C + c;
}

/* -------------------------------------------------------------- rendering */

function setupCanvas(canvas, W, H) {
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext('2d');
  const imageData = ctx.createImageData(W, H);
  return { ctx, imageData, px: imageData.data };
}

function paintGray(canvas, samples, spec, channel) {
  const { width: W, height: H, bits: B } = spec;
  const { ctx, imageData, px } = setupCanvas(canvas, W, H);
  const maxV = 2 ** B - 1;
  const gain = 255 / maxV;
  let p = 0;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const v = sampleAt(samples, spec, x, y, channel);
      const g = Math.max(0, Math.min(255, Math.round(v * gain)));
      px[p++] = g; px[p++] = g; px[p++] = g; px[p++] = 255;
    }
  }
  ctx.putImageData(imageData, 0, 0);
}

function paintRGB(canvas, samples, spec) {
  const { width: W, height: H, bits: B, channels: C } = spec;
  const { ctx, imageData, px } = setupCanvas(canvas, W, H);
  const maxV = 2 ** B - 1;
  const gain = 255 / maxV;
  let p = 0;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const r = Math.round(sampleAt(samples, spec, x, y, 0) * gain);
      const g = C > 1 ? Math.round(sampleAt(samples, spec, x, y, 1) * gain) : r;
      const b = C > 2 ? Math.round(sampleAt(samples, spec, x, y, 2) * gain) : g;
      px[p++] = Math.max(0, Math.min(255, r));
      px[p++] = Math.max(0, Math.min(255, g));
      px[p++] = Math.max(0, Math.min(255, b));
      px[p++] = 255;
    }
  }
  ctx.putImageData(imageData, 0, 0);
}

function paintDiff(canvas, diff, spec, channel, scale) {
  const { width: W, height: H } = spec;
  const { ctx, imageData, px } = setupCanvas(canvas, W, H);
  const denom = Math.max(1, scale);
  let p = 0;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const d = sampleAt(diff, spec, x, y, channel);
      const t = Math.max(-1, Math.min(1, d / denom));
      let r, g, b;
      if (t >= 0) {
        // white -> red
        const k = t;
        r = 255; g = Math.round(255 * (1 - k)); b = Math.round(255 * (1 - k));
      } else {
        // white -> blue
        const k = -t;
        r = Math.round(255 * (1 - k)); g = Math.round(255 * (1 - k)); b = 255;
      }
      px[p++] = r; px[p++] = g; px[p++] = b; px[p++] = 255;
    }
  }
  ctx.putImageData(imageData, 0, 0);
}

function fillChannelSelect(select, C) {
  select.innerHTML = '';
  for (let c = 0; c < C; c++) {
    const opt = document.createElement('option');
    opt.value = String(c);
    opt.textContent = `通道 ${c}`;
    select.appendChild(opt);
  }
  select.value = '0';
}

function bindHover(canvas, readoutEl, getInfo) {
  if (canvas._iicHover) canvas.removeEventListener('mousemove', canvas._iicHover);
  if (canvas._iicLeave) canvas.removeEventListener('mouseleave', canvas._iicLeave);
  const handler = (e) => {
    const info = getInfo();
    if (!info) return;
    const rect = canvas.getBoundingClientRect();
    const x = Math.floor((e.clientX - rect.left) / rect.width * info.spec.width);
    const y = Math.floor((e.clientY - rect.top) / rect.height * info.spec.height);
    if (x < 0 || y < 0 || x >= info.spec.width || y >= info.spec.height) return;
    readoutEl.textContent = info.text(x, y);
  };
  const leave = () => {
    readoutEl.textContent = readoutEl.dataset.default || readoutEl.textContent;
  };
  canvas._iicHover = handler;
  canvas._iicLeave = leave;
  canvas.addEventListener('mousemove', handler);
  canvas.addEventListener('mouseleave', leave);
}

/* ------------------------------------------------------------ segment UI */

function renderSegmentBar(barEl, tableBody, segments, total) {
  barEl.innerHTML = '';
  for (const seg of segments) {
    const pct = total ? (seg.bytes / total * 100) : 0;
    const div = document.createElement('div');
    div.style.width = pct + '%';
    div.style.background = SEG_COLORS[seg.key] || '#888';
    div.title = `${seg.name}: ${fmtInt(seg.bytes)} B (${pct.toFixed(2)}%)`;
    barEl.appendChild(div);
  }
  tableBody.innerHTML = segments.map((s) => `
    <tr>
      <td><span style="display:inline-block;width:10px;height:10px;border-radius:2px;
        background:${SEG_COLORS[s.key] || '#888'};margin-right:8px"></span>${escapeHtml(s.name)}</td>
      <td class="num">${fmtInt(s.bytes)}</td>
      <td class="num">${(s.bytes / total * 100).toFixed(2)}%</td>
      <td class="hint">${escapeHtml(s.note || '')}</td>
    </tr>`).join('');
}

function renderChunkTable(el, checks, allOk) {
  const rows = checks.map((c) => c.ok
    ? `<tr><td>分块大小 ${c.chunk_size} B</td><td><span class="ok-pill">一致</span></td>
         <td class="num">${fmtInt(c.sample_count)} 样本</td></tr>`
    : `<tr><td>分块大小 ${c.chunk_size} B</td><td><span class="bad-pill">失败</span></td>
         <td>${escapeHtml(c.error || 'mismatch')}</td></tr>`).join('');
  el.innerHTML = `<table><thead><tr><th>输入分块</th><th>结果</th><th>详情</th></tr></thead>
    <tbody>${rows}</tbody></table>
    <p class="hint" style="margin-top:6px">${allOk
      ? '同一码流在所有分块方式下解码结果与整字节读取逐点一致。'
      : '存在分块读取失败，请查看上表。'}</p>`;
}

/* --------------------------------------------------------------- compare */

function setSource(spec, samples, infoText, regressionCaseId = null) {
  state.source = { spec, samples };
  state.regressionCaseId = regressionCaseId;
  state.accVerify = null;
  const box = $('sourceInfo');
  box.hidden = false;
  box.textContent = infoText;
  $('encodeBtn').disabled = false;
  $('resultPanel').hidden = true;
  $('emptyState').style.display = '';
  $('compareError').hidden = true;
  $('accVerifyBtn').disabled = true;
  resetAcceptanceCard('已载入新图像；点击“编码并逐样本对照”后将自动运行独立验收。');
  setRunStatus('idle', '空闲 · 图像已载入，等待编码');
}

/* ------------------------------------------------------------- run status */

function setRunStatus(kind, text) {
  const pill = $('runStatusPill');
  if (!pill) return;
  pill.className = 'run-pill ' + kind;
  $('runStatusText').textContent = text;
  const elapsed = $('runElapsed');
  if (state.statusTimer) { clearInterval(state.statusTimer); state.statusTimer = null; }
  if (kind === 'running') {
    state.statusStartedAt = performance.now();
    elapsed.textContent = '0.0s';
    state.statusTimer = setInterval(() => {
      elapsed.textContent = ((performance.now() - state.statusStartedAt) / 1000).toFixed(1) + 's';
    }, 100);
  } else if (kind === 'done') {
    elapsed.textContent = ((performance.now() - state.statusStartedAt) / 1000).toFixed(2) + 's';
  } else {
    elapsed.textContent = '';
  }
}

function parseRawInBrowser() {
  const file = $('rawFile').files[0];
  if (!file) { showError($('compareError'), '请先选择原始整数文件'); return; }
  const W = parseInt($('rawW').value, 10);
  const H = parseInt($('rawH').value, 10);
  const C = parseInt($('rawC').value, 10);
  const B = parseInt($('rawB').value, 10);
  if (![W, H, C, B].every(Number.isInteger) || W < 1 || H < 1 || C < 1 || B < 1 || B > 32) {
    showError($('compareError'), '宽/高/通道/位宽参数无效（位宽界面支持 1–32）');
    return;
  }
  const layout = parseInt($('rawLayout').value, 10);
  const packing = $('rawPacking').value;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const bytes = new Uint8Array(reader.result);
      const n = W * H * C;
      let samples;
      if (packing === 'le') {
        const sb = Math.ceil(B / 8);
        const expected = n * sb;
        if (bytes.length !== expected) {
          throw new Error(`文件长度 ${fmtInt(bytes.length)} 字节与声明规格期望 ${fmtInt(expected)} 字节 ` +
            `(W=${W},H=${H},C=${C},B=${B}, ${sb}B/样本) 不一致；错误长度在编码前被发现。`);
        }
        samples = new Array(n);
        for (let i = 0; i < n; i++) {
          let v = 0;
          for (let k = 0; k < sb; k++) v += bytes[i * sb + k] * (256 ** k);
          if (v >= 2 ** B) {
            throw new Error(`样本 #${i} 的值 ${v} 超出 ${B} 位范围 [0, ${2 ** B - 1}]，请检查位宽/打包方式。`);
          }
          samples[i] = v;
        }
      } else {
        const expected = Math.ceil((n * B) / 8);
        if (bytes.length !== expected) {
          throw new Error(`紧凑打包长度 ${fmtInt(bytes.length)} 与期望 ${fmtInt(expected)} 字节不一致。`);
        }
        let bitPos = 0;
        const readBits = (nb) => {
          let v = 0;
          for (let i = 0; i < nb; i++) {
            const byte = bytes[bitPos >> 3];
            v = (v << 1) | ((byte >> (7 - (bitPos & 7))) & 1);
            bitPos++;
          }
          return v;
        };
        samples = new Array(n);
        for (let i = 0; i < n; i++) samples[i] = readBits(B);
      }
      setSource({ width: W, height: H, channels: C, bits: B, layout }, samples,
        `已载入 ${file.name} · ${W}×${H}×${C} · ${B} bit · ` +
        `${layout === 0 ? '像素交错' : '通道平面'} · ${packing === 'le' ? '小端定宽' : 'B 位紧凑'} · ${fmtInt(n)} 样本`);
    } catch (e) {
      showError($('compareError'), e.message);
    }
  };
  reader.onerror = () => showError($('compareError'), `读取文件失败：${reader.error}`);
  reader.readAsArrayBuffer(file);
}

async function generatePattern() {
  clearError($('compareError'));
  const payload = {
    name: $('patName').value,
    width: parseInt($('patW').value, 10),
    height: parseInt($('patH').value, 10),
    channels: parseInt($('patC').value, 10),
    bits: parseInt($('patB').value, 10),
    seed: parseInt($('patSeed').value, 10) || 0,
  };
  try {
    const pat = await apiJSON('/api/pattern', payload);
    setSource(pat.spec, pat.samples,
      `已生成图案 ${payload.name}（种子 ${payload.seed}）· ${pat.spec.width}×${pat.spec.height}×` +
      `${pat.spec.channels} · ${pat.spec.bits} bit · 后端确定性生成`);
    return true;
  } catch (e) { showError($('compareError'), e.message); return false; }
}

async function runEncode() {
  if (!state.source) return;
  clearError($('compareError'));
  const btn = $('encodeBtn');
  btn.disabled = true;
  btn.textContent = '编码 / 解码核对中…';
  setRunStatus('running', '整数压缩运行中：编码 → 主解码器复核…');
  const t0 = performance.now();
  try {
    const { spec, samples } = state.source;
    const enc = await apiJSON('/api/encode', {
      width: spec.width, height: spec.height, channels: spec.channels,
      bits: spec.bits, layout: spec.layout, samples,
      predictor: parseInt($('optPredictor').value, 10),
      entropy: $('optEntropy').value,
      block_rows: parseInt($('optBlockRows').value, 10),
    });
    state.lastEncode = enc;
    state.lastIic = bytesFromB64(enc.iic_b64);
    renderCompare(enc);
    renderDiffAnomalies(enc, spec);
    $('downloadIicBtn').disabled = false;
    $('exportDiffBtn').disabled = false;
    $('chunkCheckBtn').disabled = false;
    $('accVerifyBtn').disabled = false;
    const ms = Math.round(performance.now() - t0);
    setRunStatus('done', `编码完成 · ${fmtInt(enc.stats.sample_count)} 样本 · ` +
      `主对照不一致 ${enc.stats.mismatches} · ${ms} ms`);
    runCompareChunkCheck();
    runAcceptanceVerify();
  } catch (e) {
    setRunStatus('error', '编码失败：' + e.message);
    showError($('compareError'), e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '编码并逐样本对照';
  }
}

async function loadDemo() {
  const patternRadio = document.querySelector('input[name="sourceMode"][value="pattern"]');
  if (patternRadio) {
    patternRadio.checked = true;
    $('source-file-box').hidden = true;
    $('source-pattern-box').hidden = false;
    const regBox = $('source-regression-box');
    if (regBox) regBox.hidden = true;
  }
  $('patName').value = 'interleaved';
  $('patW').value = '64';
  $('patH').value = '48';
  $('patC').value = '3';
  $('patB').value = '16';
  $('patSeed').value = '20261202';
  const ok = await generatePattern();
  if (ok) await runEncode();
}

function renderCompare(enc) {
  const rep = enc.report;
  const spec = {
    width: rep.width, height: rep.height, channels: rep.channels,
    bits: rep.bits, layout: rep.layout,
  };
  const orig = state.source.samples;
  const recon = enc.reconstructed;
  const diff = enc.diff;
  const stats = enc.stats;

  $('emptyState').style.display = 'none';
  $('resultPanel').hidden = false;

  const cards = [
    ['样本总数', fmtInt(rep.sample_count), `${rep.width}×${rep.height}×${rep.channels}`],
    ['样本位宽', rep.bits + ' bit', rep.layout_name],
    ['原始规范大小', fmtInt(rep.raw_reference_bytes) + ' B', `⌈B/8⌉ 字节/样本`],
    ['IIC1 码流大小', fmtInt(rep.total_bytes) + ' B', `压缩比 ${rep.compression_ratio.toFixed(3)}×`],
    ['熵编码密度', rep.entropy_bits_per_sample.toFixed(2) + ' bit/样本', rep.entropy_name],
    ['编码耗时', (rep.encode_seconds * 1000).toFixed(0) + ' ms', '预测+映射+熵编码+CRC'],
    ['解码耗时', (enc.decoded_report.decode_seconds * 1000).toFixed(0) + ' ms', '结构校验后重建'],
    ['逐点不一致', String(stats.mismatches), stats.mismatches === 0 ? '全部一致' : '存在差异',
      stats.mismatches === 0 ? 'good' : 'bad'],
    ['最大绝对差', fmtInt(stats.max_abs_diff), `平均绝对差 ${stats.mean_abs_diff}`],
    ['内容 CRC', stats.crc_verified ? '校验通过' : '失败', 'TRL CRC32 比对',
      stats.crc_verified ? 'good' : 'bad'],
  ];
  $('statGrid').innerHTML = cards.map(([k, v, sub, cls]) => `
    <div class="stat"><div class="k">${k}</div>
      <div class="v ${cls || ''}">${escapeHtml(v)}</div>
      <div class="sub">${escapeHtml(sub || '')}</div></div>`).join('');

  renderSegmentBar($('segmentBar'), $('segmentTable').querySelector('tbody'),
    rep.segments, rep.total_bytes);

  $('blockCountLabel').textContent = rep.block_count;
  const blockRows = rep.blocks.slice(0, 60).map((b) => `
    <tr><td>${b.index}</td><td class="num">${b.y0}</td><td class="num">${b.rows}</td>
      <td class="num">${b.k}</td><td class="num">${fmtInt(b.seed_bytes)}</td>
      <td class="num">${fmtInt(b.entropy_bytes)}</td><td class="num">${fmtInt(b.symbols)}</td></tr>`).join('');
  $('blockTable').querySelector('tbody').innerHTML = blockRows +
    (rep.blocks.length > 60 ? `<tr><td colspan="7" class="hint">仅显示前 60 个块，共 ${rep.blocks.length} 个。</td></tr>` : '');

  fillChannelSelect($('viewChannel'), spec.channels);
  const channelSel = $('viewChannel');
  const rgbChk = $('viewRgb');
  const rgbWrap = $('rgbToggleWrap');
  rgbWrap.style.display = spec.channels >= 3 ? '' : 'none';
  rgbChk.checked = spec.channels >= 3;

  const drawAll = () => {
    const c = parseInt(channelSel.value, 10);
    const useRgb = rgbChk.checked && spec.channels >= 3;
    if (useRgb) {
      paintRGB($('canvasOrig'), orig, spec);
      paintRGB($('canvasRecon'), recon, spec);
    } else {
      paintGray($('canvasOrig'), orig, spec, c);
      paintGray($('canvasRecon'), recon, spec, c);
    }
    paintDiff($('canvasDiff'), diff, spec, c, stats.max_abs_diff);
    $('diffMaxNeg').textContent = '-' + fmtInt(stats.max_abs_diff);
    $('diffMaxPos').textContent = '+' + fmtInt(stats.max_abs_diff);
  };
  channelSel.onchange = drawAll;
  rgbChk.onchange = drawAll;
  drawAll();

  const readoutDefault = '将鼠标移到任意图上查看逐样本数值（坐标 / 通道 / 原图 / 重建 / 差）。';
  $('hoverReadout').dataset.default = readoutDefault;
  $('hoverReadout').textContent = readoutDefault;
  const infoFor = () => ({
    spec,
    text: (x, y) => {
      const c = parseInt(channelSel.value, 10);
      const o = sampleAt(orig, spec, x, y, c);
      const r = sampleAt(recon, spec, x, y, c);
      const d = sampleAt(diff, spec, x, y, c);
      const base = `(${x}, ${y}) 通道 ${c}：原图=${fmtInt(o)}  重建=${fmtInt(r)}  差=${fmtInt(d)}`;
      if (rgbChk.checked && spec.channels >= 3) {
        const extra = [0, 1, 2].map((cc) =>
          `c${cc}:${sampleAt(orig, spec, x, y, cc)}/${sampleAt(recon, spec, x, y, cc)}/${sampleAt(diff, spec, x, y, cc)}`).join(' ');
        return base + `   [RGB 三通道 原/建/差: ${extra}]`;
      }
      return base;
    },
  });
  ['canvasOrig', 'canvasRecon', 'canvasDiff'].forEach((id) =>
    bindHover($(id), $('hoverReadout'), infoFor));

  const verdict = $('verdict');
  if (stats.mismatches === 0 && stats.crc_verified) {
    verdict.className = 'verdict ok';
    verdict.textContent = `✓ 检查通过：${fmtInt(stats.sample_count)} 个样本逐点完全一致，` +
      `最大绝对差为 0，码流内容 CRC 校验通过；压缩器没有使用任何原始像素作为输出。`;
  } else {
    verdict.className = 'verdict bad';
    verdict.textContent = `✗ 发现 ${stats.mismatches} 个不一致样本，最大绝对差 ${stats.max_abs_diff}，请检查码流与参数。`;
  }
}

async function runCompareChunkCheck() {
  if (!state.lastIic) return;
  const el = $('chunkResult');
  el.innerHTML = '<p class="hint">正在用 1/2/3/7/16/64/256/4096 字节分块读取同一码流…</p>';
  try {
    const res = await apiBytes('/api/chunkcheck', state.lastIic,
      'sizes=1,2,3,7,16,64,256,4096');
    renderChunkTable(el, res.checks, res.all_ok);
  } catch (e) {
    el.innerHTML = `<div class="error-box">${escapeHtml(e.message)}</div>`;
  }
}

/* ------------------------------------------------------- diff anomaly scan */

function coordFromFlatIndex(i, spec) {
  const W = spec.width, H = spec.height, C = spec.channels;
  if (spec.layout === 1) {
    const ch = Math.floor(i / (W * H));
    const rem = i % (W * H);
    return [rem % W, Math.floor(rem / W), ch];
  }
  const y = Math.floor(i / (W * C));
  const rem = i % (W * C);
  return [rem % W, y, rem % C];
}

function renderDiffAnomalies(enc, spec) {
  const box = $('diffAnomalyBox');
  const list = $('diffAnomalyList');
  const diff = enc.diff || [];
  const bad = [];
  for (let i = 0; i < diff.length; i++) {
    if (diff[i] !== 0) {
      const [x, y, c] = coordFromFlatIndex(i, spec);
      bad.push({ i, x, y, c, d: diff[i], orig: state.source.samples[i],
                 recon: enc.reconstructed[i] });
      if (bad.length >= 50) break;
    }
  }
  box.hidden = false;
  if (bad.length === 0) {
    list.innerHTML = '<div class="anomaly-empty">✓ 扫描全部 ' + fmtInt(diff.length) +
      ' 个样本：原图 − 重建差均为 0，未发现重建/差值异常。</div>';
  } else {
    list.innerHTML = bad.map((a) => `<div class="anomaly-item">
      <span class="coord">(${a.x}, ${a.y}, c=${a.c})</span> 扁平#${a.i} ·
      原图=<span class="vals">${fmtInt(a.orig)}</span> · 重建=<span class="vals">${fmtInt(a.recon)}</span> ·
      差=<span class="vals">${fmtInt(a.d)}</span></div>`).join('') +
      (enc.stats.mismatches > 50 ? `<div class="hint">仅显示前 50 条，共 ${enc.stats.mismatches} 个不一致。</div>` : '');
  }
}

/* ------------------------------------------------------- independent acc */

function resetAcceptanceCard(statusText) {
  $('accStatus').textContent = statusText;
  $('accVerdict').hidden = true;
  $('accSummary').hidden = true;
  $('accAnomalyBox').hidden = true;
  $('accStageDetails').hidden = true;
  $('accSuiteDetails').hidden = true;
  state.accVerify = null;
}

function accStatCard(label, value, cls = '', sub = '') {
  return `<div class="stat"><div class="k">${escapeHtml(label)}</div>
    <div class="v ${cls}">${escapeHtml(String(value))}</div>
    <div class="sub">${escapeHtml(sub)}</div></div>`;
}

async function runAcceptanceVerify() {
  if (!state.lastEncode || !state.lastEncode.iic_b64) return;
  const status = $('accStatus');
  status.textContent = '独立参照解码器运行中（自有 CRC/位游标/预测实现，逐阶段核对）…';
  try {
    const res = await apiJSON('/api/acceptance-verify', {
      case_id: state.regressionCaseId,
      iic_b64: state.lastEncode.iic_b64,
    });
    state.accVerify = res;
    renderAcceptanceVerify(res);
  } catch (e) {
    status.textContent = '独立验收调用失败：' + e.message;
    const v = $('accVerdict');
    v.hidden = false;
    v.className = 'verdict bad';
    v.textContent = '✗ 独立验收端点错误：' + e.message;
  }
}

function renderAcceptanceVerify(res) {
  const status = $('accStatus');
  const verdict = $('accVerdict');
  const summary = $('accSummary');
  const anomalyBox = $('accAnomalyBox');
  const anomalyList = $('accAnomalyList');
  const stageDetails = $('accStageDetails');

  if (res.outcome === 'rejected') {
    status.textContent = '独立参照解码器拒绝了该码流。';
    verdict.hidden = false;
    verdict.className = 'verdict bad';
    const loc = res.location || {};
    verdict.textContent = `✗ 独立参照拒绝：${res.error_type || 'RefError'} @ stage=${loc.stage || '?'} ` +
      `byte=${loc.byte_offset ?? '?'} bit=${loc.bit_offset ?? '?'} — ${loc.message || ''}`;
    summary.hidden = true;
    anomalyBox.hidden = true;
    stageDetails.hidden = true;
    return;
  }

  const hasCase = !!res.case_id;
  const passed = hasCase ? !!res.ok : true;
  status.textContent = `独立参照解码完成：${fmtInt(res.stage_count || 0)} 个符号阶段；` +
    `chunk/容器 CRC 由独立实现校验，内容 CRC=${res.content_crc_ok ? '一致' : '不一致'}。`;
  verdict.hidden = false;
  verdict.className = 'verdict ' + (passed ? 'ok' : 'bad');
  if (passed) {
    verdict.textContent = hasCase
      ? `✓ 独立验收通过：参照解码器逐阶段还原 ${fmtInt(res.stage_count)} 个样本，与回归样例原图逐点一致，内容 CRC 一致；` +
        `主对照路径与独立路径未共享预测/映射代码。`
      : `✓ 独立参照解码成功（当前流未关联回归样例，仅做结构/阶段核对）：${fmtInt(res.stage_count)} 个阶段。`;
  } else {
    verdict.textContent = `✗ 独立验收发现不一致：重建匹配=${res.samples_match}，异常 ${res.anomaly_total} 条，内容 CRC=${res.content_crc_ok}`;
  }

  summary.hidden = false;
  summary.innerHTML = [
    accStatCard('独立解码', res.outcome || '-', passed ? 'good' : 'bad'),
    accStatCard('阶段数', fmtInt(res.stage_count || 0), '', '与样本数对照'),
    accStatCard('逐样本一致', hasCase ? (res.samples_match ? '是' : '否') : '未关联样例',
      hasCase && res.samples_match ? 'good' : 'bad'),
    accStatCard('内容 CRC', res.content_crc_ok ? '通过' : '不一致', res.content_crc_ok ? 'good' : 'bad'),
    accStatCard('重建异常', fmtInt(res.anomaly_total || 0),
      (res.anomaly_total || 0) === 0 ? 'good' : 'bad', '独立路径坐标核对'),
    accStatCard('码流字节', fmtInt(res.stream_bytes), '', '独立读取长度'),
  ].join('');

  if (hasCase) {
    anomalyBox.hidden = false;
    if ((res.anomaly_total || 0) === 0) {
      anomalyList.innerHTML = '<div class="anomaly-empty">✓ 独立参照还原的全部样本与回归原图一致，无异常坐标。</div>';
    } else {
      anomalyList.innerHTML = res.anomalies.map((a) => `<div class="anomaly-item">
        <span class="coord">(${a.coord[0]}, ${a.coord[1]}, c=${a.coord[2]})</span> 扁平#${a.flat_index} ·
        期望=<span class="vals">${fmtInt(a.expected)}</span> · 独立还原=<span class="vals">${fmtInt(a.actual)}</span>
      </div>`).join('') + (res.anomaly_total > res.anomalies.length
        ? `<div class="hint">仅显示前 ${res.anomalies.length} 条，共 ${res.anomaly_total} 条。</div>` : '');
    }
  } else {
    anomalyBox.hidden = true;
  }

  const stages = res.stage_preview || [];
  if (stages.length) {
    stageDetails.hidden = false;
    $('accStageTable').querySelector('tbody').innerHTML = stages.map((s) => `<tr>
      <td>${s.x}</td><td>${s.y}</td><td>${s.c}</td>
      <td class="num">${fmtInt(s.pred)}</td>
      <td>${escapeHtml(s.rule)}</td>
      <td class="num">${fmtInt(s.residual_d)}</td>
      <td class="num">${fmtInt(s.mapped_u)}</td>
      <td class="num">${fmtInt(s.value)}</td>
      <td class="num">${s.bit_offset_end}</td></tr>`).join('');
  } else {
    stageDetails.hidden = true;
  }
}

async function loadRegressionCases() {
  const sel = $('regCaseSelect');
  try {
    const data = await apiGetJSON('/api/regression-cases');
    sel.innerHTML = data.cases.map((c) =>
      `<option value="${escapeHtml(c.id)}">${escapeHtml(c.title)}</option>`).join('');
    if (data.cases.length) sel.value = data.cases[0].id;
  } catch (e) {
    sel.innerHTML = `<option value="">回归样例列表加载失败：${escapeHtml(e.message)}</option>`;
  }
}

async function loadSelectedRegressionCase() {
  const caseId = $('regCaseSelect').value;
  if (!caseId) { showError($('compareError'), '请先选择一个验收回归样例'); return; }
  clearError($('compareError'));
  const btn = $('loadRegCaseBtn');
  btn.disabled = true;
  btn.textContent = '正在从后端载入…';
  try {
    const data = await apiJSON('/api/regression-load', { case_id: caseId });
    const src = data.source;
    setSource(
      { width: src.width, height: src.height, channels: src.channels, bits: src.bits, layout: src.layout },
      src.samples,
      `回归样例 ${data.case.title} · ${src.width}×${src.height}×${src.channels} · ${src.bits} bit · ` +
      `${fmtInt(src.samples.length)} 样本 · 指纹 ${data.fingerprint.sha256_canonical_raw.slice(0, 12)}…`,
      caseId,
    );
    $('optPredictor').value = data.options.predictor;
    $('optEntropy').value = data.options.entropy;
    $('optBlockRows').value = data.options.block_rows;
    const meta = $('regCaseMeta');
    meta.hidden = false;
    meta.innerHTML = `<strong>${escapeHtml(data.case.title)}</strong><br>${escapeHtml(data.case.description)}<br>` +
      `<span class="hint">标签：${data.case.tags.map(escapeHtml).join(' / ')}；` +
      `推荐选项已填入，可手动改选预测模式后编码。</span>`;
    document.querySelector('input[name="sourceMode"][value="regression"]').checked = true;
    $('source-file-box').hidden = true;
    $('source-pattern-box').hidden = true;
    $('source-regression-box').hidden = false;
    setRunStatus('idle', `回归样例已打开：${data.case.id}（推荐 P${data.options.predictor}/${data.options.entropy}/br${data.options.block_rows}），等待手动编码`);
  } catch (e) {
    showError($('compareError'), e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '从压缩对照窗口打开该回归样例';
  }
}

async function runAcceptanceSuiteButton() {
  const btn = $('accSuiteBtn');
  const body = $('accSuiteBody');
  const details = $('accSuiteDetails');
  btn.disabled = true;
  details.hidden = false;
  body.innerHTML = '<p class="hint">后端运行验收套件（quick：黄金阶段 + 目录交叉 + 专项 artifact + 切断 + 矩阵 + 变异 + 资源探测）…</p>';
  try {
    const res = await apiJSON('/api/acceptance-suite', { quick: true });
    const checks = (res.checks || []).map((c) =>
      `<div class="suite-check ${c.passed ? 'pass' : 'fail'}"><span>${escapeHtml(c.check_id)}</span>` +
      `<span>${c.passed ? 'PASS' : 'FAIL'}</span></div>`).join('');
    const probes = (res.bounded && res.bounded.probes || []).map((p) =>
      `<div class="acc-probe-row">${escapeHtml(p.name)} → ${escapeHtml(p.outcome)}` +
      (p.stage ? ` @ ${escapeHtml(p.stage)}` : '') + `</div>`).join('');
    const metrics = (res.metrics || []).map((m) =>
      `<div class="acc-probe-row">${escapeHtml(m.case_id)}：RAW ${fmtInt(m.raw_canonical_bytes)}B → ` +
      `IIC ${fmtInt(m.iic_bytes)}B（${m.iic_over_raw_ratio}×，${m.total_bits_per_sample_container_inclusive} bps）</div>`).join('');
    body.innerHTML =
      `<p class="${res.ok ? 'acc-ok-text' : 'acc-bad-text'}"><strong>套件${res.ok ? '全部通过' : '存在失败'}：` +
      `${res.checks_passed}/${res.checks_total} 检查；矩阵 ${res.matrix.passed}/${res.matrix.total}；` +
      `资源上限自检=${res.bounded_passed}；耗时 ${res.elapsed_s}s</strong></p>` +
      `<div style="margin:8px 0">${checks}</div>` +
      `<h3 style="font-size:13px;color:var(--accent-2)">受限探测</h3>${probes}` +
      `<h3 style="font-size:13px;color:var(--accent-2)">开销/压缩率（仅已验证样例）</h3>${metrics}` +
      `<p class="hint">完整报告与失败种子 bundle 由 <code>python3 -m acceptance.run</code> 生成。</p>`;
  } catch (e) {
    body.innerHTML = `<div class="error-box">验收套件运行失败：${escapeHtml(e.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
}

function exportDiffCsv() {
  if (!state.lastEncode || !state.source) return;
  const spec = state.source.spec;
  const orig = state.source.samples;
  const recon = state.lastEncode.reconstructed;
  const diff = state.lastEncode.diff;
  const lines = ['index,x,y,channel,original,reconstructed,difference'];
  const W = spec.width, H = spec.height, C = spec.channels;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      for (let c = 0; c < C; c++) {
        const i = indexAt(spec, x, y, c);
        lines.push(`${i},${x},${y},${c},${orig[i]},${recon[i]},${diff[i]}`);
      }
    }
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' });
  triggerDownload(blob, `iic-difference-${W}x${H}x${C}.csv`);
}

/* ---------------------------------------------------------------- inspect */

async function inspectStream(bytes) {
  clearError($('inspectError'));
  try {
    const dec = await apiBytes('/api/decode', bytes);
    state.inspect = dec;
    state.inspectIic = bytes;
    $('inspectEmpty').hidden = true;
    $('inspectPanel').hidden = false;
    $('inspectChunkBtn').disabled = false;
    renderInspect(dec, bytes.length);
  } catch (e) {
    showError($('inspectError'), e.message);
    $('inspectPanel').hidden = true;
  }
}

function renderInspect(dec, fileSize) {
  const r = dec.report;
  const fields = [
    ['格式魔数 / 版本', 'IIC1 / v' + r.version],
    ['尺寸 W × H', `${r.width} × ${r.height}`],
    ['通道数 C', r.channels],
    ['样本位宽 B', r.bits + ' bit'],
    ['行组织 / 布局', `${r.layout_name} (layout=${r.layout})`],
    ['预测模式', `${r.predictor_name} (mode=${r.predictor})`],
    ['熵编码', `${r.entropy_name} (mode=${r.entropy})`],
    ['块行数 / 块数', `${r.block_rows} / ${r.block_count}`],
    ['文件大小', fmtInt(fileSize) + ' B'],
    ['内容 CRC', r.crc_verified ? '校验通过（TRL CRC32 一致）' : '未通过'],
    ['解码耗时', (r.decode_seconds * 1000).toFixed(0) + ' ms'],
  ];
  $('inspectFields').innerHTML = fields.map(([k, v]) =>
    `<div class="item"><div class="k">${escapeHtml(k)}</div><div class="v">${escapeHtml(String(v))}</div></div>`).join('');
  const verdict = $('inspectVerdict');
  if (r.crc_verified) {
    verdict.className = 'verdict ok';
    verdict.textContent = '✓ 结构长度与全部 chunk CRC 校验通过，内容 CRC 一致，解码器依据码流字段恢复了真实样本。';
  } else {
    verdict.className = 'verdict bad';
    verdict.textContent = '✗ 内容校验未通过。';
  }
  renderSegmentBar($('inspectSegmentBar'), $('inspectSegmentTable').querySelector('tbody'),
    r.segments, fileSize);

  const spec = dec.spec;
  fillChannelSelect($('inspectChannel'), spec.channels);
  const sel = $('inspectChannel');
  const rgbChk = $('inspectRgb');
  $('inspectRgbWrap').style.display = spec.channels >= 3 ? '' : 'none';
  rgbChk.checked = spec.channels >= 3;
  const draw = () => {
    if (rgbChk.checked && spec.channels >= 3) {
      paintRGB($('canvasInspect'), dec.samples, spec);
    } else {
      paintGray($('canvasInspect'), dec.samples, spec, parseInt(sel.value, 10));
    }
  };
  sel.onchange = draw;
  rgbChk.onchange = draw;
  draw();
  const def = '将鼠标移到图上查看逐样本数值。';
  $('inspectHover').dataset.default = def;
  $('inspectHover').textContent = def;
  bindHover($('canvasInspect'), $('inspectHover'), () => ({
    spec,
    text: (x, y) => {
      const c = parseInt(sel.value, 10);
      const v = sampleAt(dec.samples, spec, x, y, c);
      const extra = rgbChk.checked && spec.channels >= 3
        ? '  RGB=' + [0, 1, 2].map((cc) => sampleAt(dec.samples, spec, x, y, cc)).join('/')
        : '';
      return `(${x}, ${y}) 通道 ${c}：重建样本=${fmtInt(v)}${extra}`;
    },
  }));
}

async function runInspectChunkCheck() {
  if (!state.inspectIic) return;
  const el = $('inspectChunkResult');
  el.innerHTML = '<p class="hint">分块读取测试中…</p>';
  try {
    const res = await apiBytes('/api/chunkcheck', state.inspectIic,
      'sizes=1,2,3,7,16,64,256,4096');
    renderChunkTable(el, res.checks, res.all_ok);
  } catch (e) {
    el.innerHTML = `<div class="error-box">${escapeHtml(e.message)}</div>`;
  }
}

/* ------------------------------------------------------------------ wire */

function initTabs() {
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('.tab-panel').forEach((p) => p.classList.remove('active'));
      $('tab-' + btn.dataset.tab).classList.add('active');
      // Canvases were sized while hidden? They are painted after panel visible;
      // a window resize is not needed because backing store is explicit.
      window.dispatchEvent(new Event('resize'));
    });
  });
}

function initSourceMode() {
  document.querySelectorAll('input[name="sourceMode"]').forEach((radio) => {
    radio.addEventListener('change', () => {
      const mode = document.querySelector('input[name="sourceMode"]:checked').value;
      $('source-file-box').hidden = mode !== 'file';
      $('source-pattern-box').hidden = mode !== 'pattern';
      $('source-regression-box').hidden = mode !== 'regression';
    });
  });
}

function init() {
  initTabs();
  initSourceMode();
  $('parseRawBtn').addEventListener('click', parseRawInBrowser);
  $('genPatternBtn').addEventListener('click', generatePattern);
  $('encodeBtn').addEventListener('click', runEncode);
  const demoBtn = $('demoBtn');
  if (demoBtn) demoBtn.addEventListener('click', loadDemo);
  $('downloadIicBtn').addEventListener('click', () => {
    if (state.lastIic) triggerDownload(new Blob([state.lastIic], { type: 'application/octet-stream' }),
      'integer-image.iic');
  });
  $('exportDiffBtn').addEventListener('click', exportDiffCsv);
  $('chunkCheckBtn').addEventListener('click', runCompareChunkCheck);
  $('loadRegCaseBtn').addEventListener('click', loadSelectedRegressionCase);
  $('accVerifyBtn').addEventListener('click', runAcceptanceVerify);
  $('accSuiteBtn').addEventListener('click', runAcceptanceSuiteButton);
  loadRegressionCases().catch(() => {});

  $('inspectBtn').addEventListener('click', async () => {
    const file = $('iicFile').files[0];
    if (!file) { showError($('inspectError'), '请先选择 .iic 码流文件'); return; }
    const buf = await file.arrayBuffer();
    await inspectStream(new Uint8Array(buf));
  });
  $('iicFile').addEventListener('change', async () => {
    const file = $('iicFile').files[0];
    if (!file) return;
    const buf = await file.arrayBuffer();
    await inspectStream(new Uint8Array(buf));
  });
  $('inspectChunkBtn').addEventListener('click', runInspectChunkCheck);

  // Health check so a stale page against a dead server surfaces early.
  fetch('/api/health').catch(() => {});

  // Self-demonstrating first paint: the built-in interleaved pattern goes
  // through the real backend encode/decode path so the comparison and
  // inspection canvases are populated immediately. Failures stay in the
  // error box and the one-click demo button remains available to retry.
  loadDemo().catch((e) => {
    try { showError($('compareError'), (e && e.message) || String(e)); } catch (_) { /* no-op */ }
  });
}

document.addEventListener('DOMContentLoaded', init);
