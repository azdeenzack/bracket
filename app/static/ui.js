/** Shared presentation and HTTP helpers. Dynamic content always passes through escapeHtml. */
export const teams = {
  'Amherst': {mark: 'amherst.png', nickname: 'Mammoths'},
  'St. Olaf': {mark: 'st-olaf.png', nickname: 'Oles'},
  'SUNY Cortland': {mark: 'suny-cortland.webp', nickname: 'Red Dragons'},
  'Carnegie Mellon': {mark: 'carnegie-mellon.svg', nickname: 'Tartans'}
};
export const rounds = {sf1: 'Semifinal 1', sf2: 'Semifinal 2', final: 'Championship'};

/** Encode a dynamic value for HTML text or a quoted attribute. */
export function escapeHtml(value) {
  const entities = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
  return String(value ?? '').replace(/[&<>"']/g, char => entities[char]);
}

/** Render a locally hosted team mark beside its separately printed name. */
export function teamMark(name) {
  const team = Object.hasOwn(teams, name) && teams[name];
  if (!team) return '<span class="team-mark tbd" aria-hidden="true">–</span>';
  return `<span class="team-mark"><img src="/static/marks/${team.mark}" alt=""></span>`;
}

/** Format a game date in Eastern time so everyone sees the same kickoff. */
export function fixtureTime(value, includeDay = true) {
  if (!value) return 'Time pending';
  const date = new Date(value);
  const options = {hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York'};
  if (includeDay) Object.assign(options, {weekday: 'short', month: 'short', day: 'numeric'});
  return date.toLocaleString('en-US', options) + ' ET';
}

/** Format the user's local wall clock for a recent event. */
export function clockTime(value) {
  return new Date(value).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

/** Return parsed API data or a readable message, including a distinct network failure. */
export async function requestJson(path, payload, csrfToken) {
  const options = {cache: 'no-store', signal: AbortSignal.timeout(8000)};
  if (payload !== undefined) {
    options.method = 'POST';
    options.headers = {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken};
    options.body = JSON.stringify(payload);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error('Could not reach the local server. Check the connection and try again.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.error || `Request failed (HTTP ${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return result;
}

/** Update a live status safely without injecting user-provided messages into markup. */
export function showMessage(id, message, isError = false) {
  const element = document.getElementById(id);
  if (!element) return;
  element.textContent = message;
  element.classList.toggle('error', isError);
}

/** Use the same visible match status labels on lists, match details, and entry forms. */
export function statusLabel(status) {
  return ({scheduled: 'Upcoming', live: 'Live', final: 'Final'})[status] || 'Upcoming';
}

/** Construct a display-safe compact badge from server status. */
export function statusBadge(status) {
  const style = status === 'live' ? ' live' : '';
  return `<span class="badge${style}"><i></i>${statusLabel(status)}</span>`;
}
