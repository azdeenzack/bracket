/** Render timestamped samples without drawing across a missing observation or process restart. */
const svgNamespace = 'http://www.w3.org/2000/svg';

/** Create one SVG element using DOM setters, including accessible text content. */
function graphic(tag, attributes = {}, content = '') {
  const node = document.createElementNS(svgNamespace, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (content) node.textContent = content;
  return node;
}

/** Format milliseconds or counts using enough precision to distinguish fast cache hits. */
export function formatNumber(value) {
  if (!Number.isFinite(value)) return '—';
  const precision = value > 0 && value < 1 ? 3 : value >= 100 ? 1 : 2;
  return value.toLocaleString('en-US', {maximumFractionDigits: precision});
}

/** Show browser-local time for the collector's epoch timestamp. */
export function clockTime(timestamp) {
  if (!Number.isFinite(timestamp)) return '—';
  return new Date(timestamp).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

/** Find a tidy upper axis limit with two intermediate grid lines. */
function axisMaximum(observed) {
  if (!Number.isFinite(observed) || observed <= 0) return 1;
  const magnitude = Math.pow(10, Math.floor(Math.log10(observed)));
  const step = [1, 2, 5, 10].find(value => value * magnitude >= observed);
  return step * magnitude;
}

/** Select the closest actual sample to a point on a time axis. */
export function closestSample(samples, timestamp) {
  if (!samples.length) return -1;
  let lower = 0;
  let upper = samples.length - 1;
  while (lower < upper) {
    const middle = Math.floor((lower + upper) / 2);
    if (samples[middle].at < timestamp) lower = middle + 1;
    else upper = middle;
  }
  const previous = samples[lower - 1];
  if (previous && timestamp - previous.at <= samples[lower].at - timestamp) return lower - 1;
  return lower;
}

/** Draw a fully bounded series and mark failed probe attempts separately from successful timings. */
export function drawChart(container, options) {
  const {samples, start, end, seconds, selectedTime, getValue, label, unit} = options;
  const width = Math.max(210, Math.round(container.clientWidth));
  const height = container.classList.contains('compact') ? 132 : (width < 600 ? 158 : 186);
  const left = 48;
  const right = 10;
  const top = 12;
  const bottom = 25;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const values = samples.map(getValue);
  const numbers = values.map(point => point.value).filter(Number.isFinite);
  const limit = axisMaximum(Math.max(0, ...numbers));
  const span = Math.max(1, end - start);
  const x = timestamp => left + Math.max(0, Math.min(1, (timestamp - start) / span)) * plotWidth;
  const y = value => top + (1 - value / limit) * plotHeight;
  const svg = graphic('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label});
  const pointCount = numbers.length;
  svg.append(graphic('title', {}, `${label}. ${pointCount} observations in ${unit}.`));
  for (const fraction of [0, 0.5, 1]) {
    const gridY = y(limit * fraction);
    svg.append(graphic('line', {class: fraction ? 'grid' : 'zero', x1:left, x2:width-right, y1:gridY, y2:gridY}));
    svg.append(graphic('text', {x:left-6, y:gridY+3, 'text-anchor':'end'}, formatNumber(limit * fraction)));
  }
  for (const [fraction, anchor] of [[0, 'start'], [0.5, 'middle'], [1, 'end']]) {
    const timestamp = start + span * fraction;
    svg.append(graphic('text', {x:x(timestamp), y:height-4, 'text-anchor':anchor}, clockTime(timestamp)));
  }

  let segment = [];
  const renderSegment = () => {
    if (!segment.length) return;
    const first = segment[0];
    const last = segment[segment.length - 1];
    if (segment.length === 1) {
      svg.append(graphic('circle', {class:'point', cx:first[0], cy:first[1], r:2.25}));
    } else {
      const path = segment.map(([px, py], index) => (index ? 'L' : 'M') + px + ' ' + py).join(' ');
      svg.append(graphic('path', {class:'area', d:`${path} L${last[0]} ${y(0)} L${first[0]} ${y(0)} Z`}));
      svg.append(graphic('path', {class:'series', d:path}));
    }
    segment = [];
  };
  samples.forEach((sample, index) => {
    const point = values[index];
    const previous = samples[index - 1];
    const expired = previous && sample.at - previous.at > seconds * 2500;
    const boundary = ['baseline', 'restarted', 'gap', 'recovered'].includes(sample.event);
    if (expired || boundary || !Number.isFinite(point.value) || point.failed) renderSegment();
    if (!Number.isFinite(point.value)) return;
    const px = x(sample.at);
    const py = y(point.value);
    if (point.failed) {
      svg.append(graphic('path', {class:'failed-point', d:`M${px-3} ${py-3}l6 6m0 -6l-6 6`}));
    } else segment.push([px, py]);
  });
  renderSegment();
  if (Number.isFinite(selectedTime)) {
    const px = x(selectedTime);
    svg.append(graphic('line', {class:'guide', x1:px, x2:px, y1:top, y2:height-bottom}));
    const point = values[samples.findIndex(item => item.at === selectedTime)];
    if (point && Number.isFinite(point.value) && !point.failed) {
      svg.append(graphic('circle', {class:'point', r:3.5, cx:px, cy:y(point.value)}));
    }
  }
  container.replaceChildren(svg);
  container.dataset.left = left;
  container.dataset.plotWidth = plotWidth;
  container.dataset.start = start;
  container.dataset.end = end;
  return pointCount;
}
