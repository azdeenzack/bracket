/** Display and refresh the process-local metrics returned by GET /api/metrics. */
import {clockTime, escapeHtml as esc} from './ui.js';

/** Format an observed measurement without treating missing measurements as zero. */
function number(value, precision = 0) {
  return value == null ? '—' : Number(value).toLocaleString('en-US', {maximumFractionDigits: precision});
}

/** Produce a single metric card with its unit and scope. */
function metric(label, value, unit, description) {
  return `<article class="metric"><p class="eyebrow">${label}</p><strong>${esc(value)}<small>${unit}</small></strong><p>${description}</p></article>`;
}

/** Draw a compact, locally generated activity chart using one cell per reported time bucket. */
function activityChart(buckets) {
  const highest = Math.max(1, ...buckets.map(bucket => bucket.requests));
  const width = 600;
  const height = 86;
  const bucketWidth = width / Math.max(1, buckets.length);
  const bars = buckets.map((bucket, index) => {
    const barHeight = height * bucket.requests / highest;
    return `<rect x="${index * bucketWidth}" y="${height - barHeight}" width="${Math.max(1, bucketWidth - 2)}" height="${barHeight}"><title>${esc(clockTime(bucket.timeUtc))} · ${esc(number(bucket.requests))} reads</title></rect>`;
  }).join('');
  return `<svg viewBox="0 0 600 86" preserveAspectRatio="none" role="img" aria-label="Score reads per reported time bucket. Peak ${esc(number(highest === 1 && !buckets.some(b => b.requests) ? 0 : highest))} reads.">${bars}</svg>`;
}

/** Render the per-process dashboard and its explicit rolling time window. */
export function opsPage(metrics, demo) {
  const reads = metrics.scoreReads;
  const age = metrics.scoreAgeSeconds;
  const recent = metrics.recent || [];
  const rows = recent.slice(0, 12).map(request => `
    <tr>
      <td>${esc(clockTime(request.timeUtc))}</td>
      <td><code>${esc(request.method)} ${esc(request.route)}</code></td>
      <td>${esc(request.status)}</td>
      <td>${esc(number(request.durationMs, 2))} ms</td>
      <td><code>${esc(request.requestId)}</code></td>
    </tr>`).join('');
  const requestTable = rows ? `
    <div class="table-scroll" tabindex="0" aria-label="Recent request table">
      <table><thead><tr><th>Time</th><th>Route</th><th>HTTP</th><th>Latency</th><th>Request ID</th></tr></thead>
        <tbody>${rows}</tbody></table>
    </div>` : '<p class="empty">Open a match to generate score reads.</p>';
  return `<div class="wrap ops-page"><div class="section-head"><div><p class="eyebrow"><i class="gold-rule"></i> Operations</p><h1>Service dashboard</h1></div>
      <div class="ops-monitor-link"><a class="button outline" href="http://127.0.0.1:8001/" target="_blank" rel="noopener">Open live monitor ↗</a>
      <p class="process-id">PID ${esc(metrics.processId)} <span>·</span> ${esc(number(metrics.uptimeSeconds))}s uptime</p></div></div>
    <p class="muted">Game reads on this process · Rolling ${esc(metrics.windowSeconds)}-second window</p>
    <div class="metrics-grid">${metric('Throughput', number(reads.requestsPerSecond, 1), '/s', 'Completed game reads per second')}
      ${metric('P95 latency', reads.requests ? number(reads.p95Ms, 2) : '—', 'ms', 'Histogram estimate for completed reads')}
      ${metric('Error rate', reads.requests ? number(reads.errorRatePercent, 2) : '—', '%', `${esc(number(reads.errors))} failed game reads`)}
      ${metric('In flight', number(reads.inFlight), '', `Peak ${esc(number(reads.peakInFlight))} concurrent reads`)}</div>
    <div class="ops-demo">
      <div><b>Demo traffic</b><p>Twenty fans check one match every two seconds for ten seconds.</p></div>
      <div><button type="button" class="button outline" data-action="simulate" ${demo?.running ? 'disabled' : ''}>
        ${demo?.running ? 'Simulating fans…' : 'Simulate 20 fans'}</button>
        <small id="demo-progress" role="status">${esc(demo?.progress || '')}</small></div>
    </div>
    <div class="ops-panels"><section class="surface"><p class="eyebrow">Traffic</p><h2>Game reads</h2><div class="activity-chart">${activityChart(metrics.buckets || [])}</div>
        <div class="chart-caption"><span>${esc(metrics.windowSeconds)}s ago</span><strong>${esc(number(reads.requests))} reads</strong><span>Now</span></div></section>
      <section class="surface freshness"><p class="eyebrow">Score freshness</p><h2>Time since score</h2>
        <strong>${age == null ? '—' : esc(number(age)) + '<small> s</small>'}</strong>
        <p>${age == null ? 'No accepted score update observed by this process yet.' : 'Seconds since an accepted score update was observed by this process.'}</p></section></div>
    <section class="surface"><div class="section-head"><div><p class="eyebrow">Request log</p><h2>Recent requests</h2></div></div>
      ${requestTable}</section>
    <p class="fine muted" id="ops-refresh">Last checked ${esc(clockTime(Date.now()))} · Refreshes every 2 seconds</p></div>`;
}
