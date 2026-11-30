/** Drive a read-only dashboard from the independent collector's bounded history. */
import {clockTime, closestSample, drawChart, formatNumber} from './chart.js';

const element = id => document.getElementById(id);
const ranges = ['60', '300', '900', 'session'];
const sessionKey = 'touchline-monitor-start';
const rangeKey = 'touchline-monitor-range';
const timingKey = 'touchline-monitor-component';
const probes = {
  readiness: {label:'External readiness', detail:'Collector round trip to /healthz, including the response body. Red crosses mark failed attempts.'},
  readinessApp: {label:'Readiness handler', detail:'Application time reported by the same /healthz request in Server-Timing.'},
  readinessDb: {label:'Readiness database', detail:'SQLite time reported by the same /healthz request in Server-Timing.'},
  scrape: {label:'Telemetry scrape', detail:'Collector round trip to /api/telemetry. Red crosses mark failed scrapes.'}
};
let history;
let component = 'readiness';
let sessionStart = 0;
let inspectedAt = null;
let fetchGeneration = 0;
let outstanding = false;
let lastReadFailed = false;
let revisionOfChoices = '';
let refreshTimer;

/** Keep tab-specific settings optional for users with disabled browser storage. */
function stored(key, newValue) {
  try {
    if (newValue === undefined) return sessionStorage.getItem(key);
    sessionStorage.setItem(key, String(newValue));
  } catch { /* Live readings still work with storage disabled. */ }
  return null;
}

/** Set dynamic text with DOM setters, including potentially untrusted diagnostic strings. */
function setText(id, value) {
  element(id).textContent = value;
}

/** Create one text-only display element. */
function node(tag, content, className = '') {
  const result = document.createElement(tag);
  result.textContent = content;
  if (className) result.className = className;
  return result;
}

/** Read an external probe or a component histogram for the chosen interval. */
function componentPoint(sample, key) {
  switch (key) {
    case 'readiness': return {value:sample.readiness?.ms, failed:!sample.readiness?.ok};
    case 'readinessApp': return {value:sample.readiness?.appMs};
    case 'readinessDb': return {value:sample.readiness?.dbMs};
    case 'scrape': return {value:sample.scrape?.ms, failed:!sample.scrape?.ok};
    default: {
      const timing = sample.timings?.[key];
      return {value:timing?.p95Ms, count:timing?.count, overflow:timing?.overflow};
    }
  }
}

/** Create two groups so the single-read probes are distinct from interval p95 histograms. */
function updateChoices() {
  const signature = JSON.stringify(history.components);
  if (signature === revisionOfChoices) return;
  revisionOfChoices = signature;
  const groups = [['Collector probes', probes], ['Application components · interval p95', history.components]];
  const options = groups.map(([title, fields]) => {
    const group = document.createElement('optgroup');
    group.label = title;
    for (const [key, metadata] of Object.entries(fields)) {
      const option = node('option', metadata.label);
      option.value = key;
      group.append(option);
    }
    return group;
  });
  element('component-choice').replaceChildren(...options);
  if (!Object.hasOwn(probes, component) && !Object.hasOwn(history.components, component)) component = 'readiness';
  element('component-choice').value = component;
}

/** A header makes the collector connection and the application's reachability separate states. */
function drawTarget(latest) {
  const readiness = latest?.state || 'unknown';
  const label = {up:'Target up', down:'Target down', degraded:'Target degraded', unknown:'Awaiting probe'}[readiness];
  const stale = latest && history.now - latest.at > 3 * history.intervalSeconds * 1000;
  element('up-status').className = 'status ' + readiness;
  document.querySelector('.target').className = 'target panel ' + readiness;
  setText('up-status', (stale || lastReadFailed) && latest ? 'Last observed ' + readiness : label);
  setText('latest-scrape', latest ? 'Last probe ' + clockTime(latest.at) : 'Waiting for this time range');
  setText('last-success', clockTime(history.lastSuccess));
  setText('process', latest?.pid == null ? 'Unknown' : 'PID ' + latest.pid);
  setText('interval', history.intervalSeconds + ' seconds');
  const header = element('collector-status');
  const connectionText = lastReadFailed ? 'Collector disconnected' : stale ? 'Scrapes delayed' : 'Collector online';
  header.className = 'collector-status ' + (lastReadFailed || stale ? 'bad' : 'ok');
  header.replaceChildren(document.createElement('i'), document.createTextNode(connectionText));
  const notice = element('monitor-notice');
  notice.hidden = !lastReadFailed && !stale;
  if (!notice.hidden) {
    notice.textContent = lastReadFailed
      ? 'Could not refresh collector history. Showing the last received observations and retrying.'
      : 'The collector responded, but its last probe is overdue. Check the collector process.';
  }
  try {
    const url = new URL(history.target);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return;
    const link = element('target-link');
    link.href = url.href;
    link.textContent = url.host + ' ↗';
    link.setAttribute('aria-label', 'Open bracket app on ' + url.host + ' in a new tab');
    link.hidden = false;
    const appOps = element('app-ops');
    appOps.href = new URL('/ops', url).href;
    appOps.hidden = false;
  } catch { element('target-link').hidden = true; }
}

/** Show instantaneous probe measurements separately from counters differenced between scrapes. */
function renderMetrics(latest) {
  const timing = latest?.timings?.http_request;
  const rates = latest?.rates;
  const readiness = latest?.readiness;
  const cards = [
    ['Readiness probe', formatNumber(readiness?.ms), 'ms', readiness ? (readiness.ok ? 'Successful external request' : readiness.detail) : 'Waiting for first probe'],
    ['Application p95', (timing?.overflow ? '>' : '') + formatNumber(timing?.p95Ms), 'ms', timing ? formatNumber(timing.count) + ' requests in this interval' : 'Awaiting consecutive exports'],
    ['HTTP traffic', formatNumber(rates?.requestsPerSecond), '/s', 'Application requests per second'],
    ['HTTP faults', formatNumber(rates?.httpFaults), '', rates ? formatNumber(rates.httpRejected) + ' separate 4xx rejections' : 'Awaiting consecutive exports']
  ];
  const tiles = cards.map(([label, value, unit, description]) => {
    const card = node('article', '', 'metric');
    const reading = node('strong', value, 'metric-value');
    if (unit) reading.append(node('small', unit));
    card.append(node('p', label, 'kicker'), reading, node('p', description, 'metric-note'));
    return card;
  });
  element('readouts').replaceChildren(...tiles);
}

/** Return common chart bounds in real collector time for every panel. */
function timeBounds() {
  const range = element('window-choice').value;
  const seconds = range === 'session' ? history.retentionSeconds : Number(range);
  const earliest = history.now - seconds * 1000;
  const start = range === 'session' ? Math.max(earliest, sessionStart) : earliest;
  return {start, end:Math.max(start + 1000, history.now)};
}

/** Render a numeric timing or a measured lower bound for histogram overflow. */
function duration(value, overflow = false) {
  if (!Number.isFinite(value)) return '—';
  return (overflow ? '>' : '') + formatNumber(value) + ' ms';
}

/** Show all exported component values at the chosen instant without fabricating missing calls. */
function renderTimingTable(sample) {
  const rows = Object.entries(history.components).map(([key, info]) => {
    const timing = sample?.timings?.[key];
    const row = document.createElement('tr');
    const values = [
      info.label, formatNumber(timing?.count), duration(timing?.meanMs),
      duration(timing?.p95Ms, timing?.overflow), formatNumber(timing?.errors), formatNumber(timing?.rejected)
    ];
    for (const value of values) row.append(node('td', value));
    return row;
  });
  element('timing-rows').replaceChildren(...rows);
}

/** Redraw both charts against the same time axis and retain the user's inspected timestamp. */
function drawTimings() {
  if (!history) return;
  const samples = history.samples;
  const selectedIndex = inspectedAt === null ? samples.length - 1 : closestSample(samples, inspectedAt);
  const sample = samples[selectedIndex];
  const choice = element('sample-choice');
  choice.max = String(Math.max(0, samples.length - 1));
  choice.disabled = samples.length < 2;
  choice.value = String(Math.max(0, selectedIndex));
  const metadata = probes[component] || history.components[component];
  const isProbe = Object.hasOwn(probes, component);
  const source = isProbe ? 'Single request in milliseconds.' : 'Interval p95 histogram bound in milliseconds. Overlapping operations have independent timings.';
  setText('component-description', metadata.detail + ' ' + source);
  const common = {...timeBounds(), samples, seconds:history.intervalSeconds, selectedTime:sample?.at};
  const observations = drawChart(element('latency-chart'), {
    ...common, label:metadata.label, unit:'milliseconds', getValue:row => componentPoint(row, component)
  });
  const series = element('traffic-choice');
  const seriesName = series.options[series.selectedIndex].text;
  const trafficValue = sample?.rates?.[series.value];
  const trafficReading = Number.isFinite(trafficValue)
    ? formatNumber(trafficValue) + ' · ' + seriesName
    : 'No complete interval';
  setText('traffic-value', sample ? clockTime(sample.at) + ' · ' + trafficReading : 'Awaiting a scrape');
  drawChart(element('traffic-chart'), {
    ...common, label:seriesName, unit:seriesName,
    getValue:row => ({value:row.rates?.[series.value]})
  });
  const empty = element('chart-empty');
  empty.hidden = observations > 0;
  if (!empty.hidden) {
    empty.textContent = isProbe
      ? 'No probe measurement for this component in the selected range.'
      : 'No completed calls measured for this component in the selected range.';
  }
  let inspection = 'Awaiting a scrape in this range';
  if (sample) {
    const point = componentPoint(sample, component);
    const timing = duration(point.value, point.overflow);
    const state = point.failed ? ' · failed probe' : '';
    const calls = isProbe || point.count == null ? '' : ' · ' + point.count + ' calls';
    inspection = `${clockTime(sample.at)} · ${timing}${state}${calls}`;
  }
  setText('sample-value', inspection);
  choice.setAttribute('aria-valuetext', inspection);
  if (element('timing-details').open) renderTimingTable(sample);
}

/** Render evenly spaced slots on a real time scale, leaving absent periods visible. */
function renderAvailability() {
  const {start, end} = timeBounds();
  const slots = Math.max(1, Math.min(100, Math.ceil((end - start) / (history.intervalSeconds * 1000))));
  const segments = Array.from({length:slots}, () => ({state:'gap', count:0}));
  const priority = {gap:0, up:1, degraded:2, down:3};
  for (const observation of history.samples) {
    const fraction = (observation.at - start) / (end - start);
    const index = Math.max(0, Math.min(slots - 1, Math.floor(fraction * slots)));
    const segment = segments[index];
    if (priority[observation.state] > priority[segment.state]) segment.state = observation.state;
    segment.count++;
  }
  const classNames = {up:'pass', degraded:'degraded', down:'fail', gap:'gap'};
  const blocks = segments.map((segment, index) => {
    const block = node('i', '', classNames[segment.state]);
    const at = start + index * (end - start) / slots;
    block.title = clockTime(at) + ' · ' + segment.state + ' · ' + segment.count + ' scrapes';
    return block;
  });
  element('availability-chart').replaceChildren(...blocks);
  const samples = history.samples;
  const up = samples.filter(row => row.state === 'up').length;
  const down = samples.filter(row => row.state === 'down').length;
  const degraded = samples.length - up - down;
  setText('sample-count', samples.length + (samples.length === 1 ? ' scrape' : ' scrapes'));
  setText('availability-summary', samples.length ? `${up} up · ${degraded} degraded · ${down} down. Each block shows its worst observed state.` : 'No observations in this time range yet.');
}

/** Present observed state transitions and the collector's explicit interval-reset events. */
function renderEvents() {
  const events = [];
  let previousState;
  const titleByEvent = {
    restarted: 'Application restarted. New process baseline.',
    baseline: 'First telemetry baseline recorded.',
    recovered: 'Telemetry recovered. New interval baseline.',
    gap: 'Telemetry gap. No interval calculated.'
  };
  for (const sample of history.samples) {
    const transition = previousState && sample.state !== previousState;
    if (transition || !previousState) {
      let message = '';
      if (sample.state === 'down') {
        message = 'Target down. ' + (sample.readiness?.detail || '');
      } else if (sample.state === 'degraded') {
        const failed = sample.readiness?.ok ? sample.scrape : sample.readiness;
        message = 'Target degraded. ' + failed.detail;
      } else if (transition) message = 'Target up.';
      if (message) events.push({at:sample.at, message});
    }
    // A new exporter may already be reachable after that cycle's readiness probe failed.
    const boundary = titleByEvent[sample.event];
    if (boundary) events.push({at:sample.at, message:boundary});
    previousState = sample.state;
  }
  const items = events.reverse().slice(0, 5).map(event => {
    const item = document.createElement('li');
    item.append(node('time', clockTime(event.at)), node('span', event.message));
    return item;
  });
  if (!items.length) items.push(node('li', 'No transitions in the selected range.', 'event-empty'));
  element('events').replaceChildren(...items);
}

/** Present the two independent probes and a next check relevant to the current component. */
function renderDiagnosis(latest) {
  const rows = [];
  if (latest) {
    const health = latest.readiness;
    const scrape = latest.scrape;
    rows.push(['Readiness · /healthz', `${health.detail} · ${duration(health.ms)} external · ${duration(health.appMs)} handler · ${duration(health.dbMs)} SQLite`]);
    rows.push(['Telemetry · /api/telemetry', `${scrape.detail} · ${duration(scrape.ms)} external`]);
  }
  let tip = 'Compare a slow game read with cache lock wait, SQLite reads and snapshot construction for the same interval.';
  if (latest?.state === 'down') {
    tip = 'Neither probe returned an HTTP response. Check the process and port, then look for a stalled or overloaded server.';
  } else if (latest?.state === 'degraded') {
    if (latest.readiness?.ok) {
      tip = 'Readiness succeeded and the telemetry scrape failed. Inspect the exporter response and its schema version.';
    } else if (latest.scrape?.ok) {
      tip = 'Telemetry succeeded and readiness failed. Check the readiness HTTP status, database availability and application logs.';
    } else {
      tip = 'At least one probe returned an HTTP response. Inspect each status above and compare the readiness and exporter logs.';
    }
  }
  else if (Number.isFinite(latest?.readiness?.dbMs) && latest.readiness.dbMs >= 100) {
    tip = `The latest readiness probe spent ${duration(latest.readiness.dbMs)} in SQLite. Inspect the database connection and writer wait in the same period.`;
  } else if (Number.isFinite(latest?.readiness?.appMs) && latest.readiness.ms - latest.readiness.appMs >= 100) {
    tip = 'The external readiness time exceeds the reported handler time by at least 100 ms. Check listener queues and local connection latency.';
  } else if (latest?.rates?.httpFaults > 0) {
    tip = 'Application requests returned server faults in the latest interval. Inspect the 5xx series and request log before following an individual component.';
  } else if (component.startsWith('readiness')) tip = 'Compare the external, handler and SQLite durations for the same probe. External time also includes connection and server queueing.';
  else if (['sqlite_writer_wait','sqlite_write_transaction','score_publish','bracket_submit'].includes(component)) tip = 'Compare writer wait with transaction duration. A rising wait can reflect competing SQLite writes.';
  else if (component === 'cache_hit' || component === 'cache_lock_wait') {
    const rates = latest?.rates;
    tip = rates
      ? `This interval had ${rates.cacheHits} cache hits, ${rates.cacheMisses} misses and ${rates.cacheBypasses} bypasses. Compare cache lock wait with game SQL reads.`
      : 'A pair of consecutive telemetry scrapes provides interval cache counts.';
  }
  rows.push(['Next check', tip]);
  element('diagnosis').replaceChildren(...rows.map(([title, body]) => {
    const row = node('div', '', 'diagnostic');
    row.append(node('b', title), node('p', body));
    return row;
  }));
}

/** Render an immutable fetched history snapshot, preserving native control and detail state. */
function render() {
  updateChoices();
  const latest = history.samples.at(-1);
  drawTarget(latest);
  renderMetrics(latest);
  drawTimings();
  renderAvailability();
  renderEvents();
  renderDiagnosis(latest);
}

/** Read bounded history and discard stale responses when a user changes the time range. */
async function refresh(force = false) {
  if (outstanding && !force) return;
  const generation = ++fetchGeneration;
  outstanding = true;
  const range = element('window-choice').value;
  const seconds = range === 'session' ? 900 : Number(range);
  const query = new URLSearchParams({seconds:String(seconds)});
  if (range === 'session' && sessionStart) query.set('since', String(sessionStart));
  try {
    const response = await fetch('/api/history?' + query, {cache:'no-store', signal:AbortSignal.timeout(4500)});
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const result = await response.json();
    if (generation !== fetchGeneration) return;
    if (!sessionStart || sessionStart > result.now) {
      sessionStart = result.now;
      stored(sessionKey, sessionStart);
      if (range === 'session') return await refresh(true);
    }
    history = result;
    lastReadFailed = false;
    render();
  } catch {
    if (generation !== fetchGeneration) return;
    lastReadFailed = true;
    if (history) drawTarget(history.samples.at(-1));
    else {
      const status = element('collector-status');
      status.className = 'collector-status bad';
      status.replaceChildren(document.createElement('i'), document.createTextNode('Collector disconnected'));
      element('monitor-notice').hidden = false;
      setText('monitor-notice', 'Could not load collector history. Retrying in two seconds.');
    }
  } finally {
    if (generation === fetchGeneration) outstanding = false;
  }
}

/** Start a clean tab-local view using a fresh collector timestamp, leaving retained history intact. */
async function startFresh() {
  element('window-choice').value = 'session';
  stored(rangeKey, 'session');
  sessionStart = 0;
  stored(sessionKey, 0);
  inspectedAt = null;
  if (history) {
    history = {...history, samples:[], lastSuccess:null};
    render();
  }
  await refresh(true);
}

/** Pin a historical scrape, or follow new observations when the user selects the latest. */
function inspect(index) {
  if (!history?.samples.length) return;
  inspectedAt = index >= history.samples.length - 1 ? null : history.samples[index].at;
  drawTimings();
}

/** Translate a click on either time series into the corresponding time and sample. */
function inspectGraph(event) {
  if (!history?.samples.length) return;
  const chart = event.currentTarget;
  const localX = event.clientX - chart.getBoundingClientRect().left - Number(chart.dataset.left);
  const fraction = Math.max(0, Math.min(1, localX / Number(chart.dataset.plotWidth)));
  const start = Number(chart.dataset.start);
  const selectedTime = start + fraction * (Number(chart.dataset.end) - start);
  inspect(closestSample(history.samples, selectedTime));
}

const savedRange = stored(rangeKey);
if (ranges.includes(savedRange)) element('window-choice').value = savedRange;
sessionStart = Number(stored(sessionKey)) || 0;
component = stored(timingKey) || component;
element('window-choice').addEventListener('change', () => {
  inspectedAt = null;
  stored(rangeKey, element('window-choice').value);
  void refresh(true);
});
element('component-choice').addEventListener('change', event => {
  component = event.target.value;
  stored(timingKey, component);
  drawTimings();
  renderDiagnosis(history.samples.at(-1));
});
element('sample-choice').addEventListener('input', event => inspect(Number(event.target.value)));
element('latency-chart').addEventListener('click', inspectGraph);
element('traffic-chart').addEventListener('click', inspectGraph);
element('traffic-choice').addEventListener('change', drawTimings);
element('timing-details').addEventListener('toggle', drawTimings);
element('refresh-now').addEventListener('click', () => void refresh(true));
element('fresh-session').addEventListener('click', startFresh);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
window.addEventListener('resize', () => {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(drawTimings, 80);
});
setInterval(() => { if (!document.hidden) void refresh(); }, 2000);
void refresh();
