/** Coordinate page navigation, browser sessions, form writes, and nonoverlapping refreshes. */
import {clockTime, escapeHtml as esc, requestJson, rounds, showMessage} from './ui.js';
import {finalOptions, landingPage, pickForm, pickSummary, poolPage} from './pool.js';
import {keeperEditor, matchDetail, updateShootout} from './game.js';
import {opsPage} from './operations.js';

const main = document.getElementById('content');
const panel = document.getElementById('panel');
const panelBody = document.getElementById('panel-body');
const ops = location.pathname.replace(/\/$/, '') === '/ops';
const code = new URLSearchParams(location.search).get('pool')?.trim().toUpperCase() || '';
let state;
let activeMatch;
let toastTimeout;
let lastMatchCheck;
let refreshing = false;
let pollPass = 0;
const demo = {running: false, progress: '', controller: null};

/** Run five reads per simulated fan against the same local game. Browser navigation cancels the run. */
async function simulateFans() {
  if (!ops || demo.running) return;
  const controller = new AbortController();
  Object.assign(demo, {running: true, controller, progress: 'Starting 100 game reads…'});
  const started = performance.now();
  let successes = 0;
  let failures = 0;
  const pending = [];
  const action = document.querySelector('[data-action="simulate"]');
  if (action) action.disabled = true;
  for (let index = 0; index < 100 && !controller.signal.aborted; index++) {
    const due = started + index * 100;
    await new Promise(resolve => setTimeout(resolve, Math.max(0, due - performance.now())));
    if (controller.signal.aborted) break;
    const options = {
      cache: 'no-store',
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3000)])
    };
    const read = fetch('/api/games/sf1', options)
      .then(response => {
        if (response.ok) successes++;
        else failures++;
      })
      .catch(() => { failures++; });
    pending.push(read);
    demo.progress = `${successes + failures} of 100 completed`;
  }
  await Promise.allSettled(pending);
  demo.running = false;
  demo.progress = `${successes} successful · ${failures} failed`;
  if (!controller.signal.aborted) void refresh();
}

/** Build the pool's canonical share URL on this origin. */
function poolUrl(poolCode) {
  const url = new URL('/', location.origin);
  if (poolCode) url.searchParams.set('pool', poolCode);
  return url;
}

/** Fill one reusable modal and preserve keyboard focus when navigating within it. */
function openPanel(title, body) {
  activeMatch = undefined;
  document.getElementById('panel-title').textContent = title;
  panelBody.innerHTML = body;
  if (!panel.open) panel.showModal();
  else panel.querySelector('.dialog-head button').focus();
}

/** Announce a short confirmation outside the modal without moving keyboard focus. */
function notify(message) {
  clearTimeout(toastTimeout);
  showMessage('toast', message);
  toastTimeout = setTimeout(() => showMessage('toast', ''), 4000);
}

/** Read a new session snapshot, keeping error pages out of a still-usable editor. */
async function readState() {
  const query = code ? '?code=' + encodeURIComponent(code) : '';
  state = await requestJson('/api/state' + query);
}

/** Render the page and expose a browser title that distinguishes pools from operations. */
function renderTournament() {
  if (ops || !state) return;
  main.innerHTML = state.pool ? poolPage(state) : landingPage(state);
  document.title = (state.pool?.name || 'Final Four bracket pool') + ' | Touchline';
}

/** Poll only while visible; an open match gets a consistent latest snapshot on reconnect. */
async function refresh() {
  if (document.hidden || refreshing) return;
  refreshing = true;
  const checkedMatch = activeMatch;
  try {
    if (checkedMatch) {
      const game = await requestJson('/api/games/' + encodeURIComponent(checkedMatch));
      if (activeMatch !== checkedMatch || !panel.open) return;
      const snapshot = document.getElementById('match-snapshot');
      if (snapshot.dataset.version !== String(game.version)) {
        snapshot.innerHTML = matchDetail(game);
        snapshot.dataset.version = String(game.version);
      }
      lastMatchCheck = clockTime(Date.now());
      showMessage('match-refresh', 'Last checked ' + lastMatchCheck + ' · Refreshes every 2 seconds');
    } else if (!panel.open && ops) {
      const focusedTable = document.activeElement?.classList.contains('table-scroll');
      const focusedDemo = document.activeElement?.dataset.action === 'simulate';
      const tableScroll = main.querySelector('.table-scroll')?.scrollLeft || 0;
      main.innerHTML = opsPage(await requestJson('/api/metrics'), demo);
      if (tableScroll || focusedTable) {
        const table = main.querySelector('.table-scroll');
        if (table) table.scrollLeft = tableScroll;
        if (focusedTable) table?.focus({preventScroll: true});
      }
      if (focusedDemo && !demo.running) {
        main.querySelector('[data-action="simulate"]')?.focus({preventScroll: true});
      }
    } else if (!panel.open && ++pollPass % 3 === 0) {
      const previous = JSON.stringify(state);
      await readState();
      if (!panel.open && JSON.stringify(state) !== previous) renderTournament();
    }
  } catch (error) {
    if (checkedMatch && activeMatch === checkedMatch) {
      const lastGood = lastMatchCheck ? ' Last successful check ' + lastMatchCheck + '.' : '';
      showMessage('match-refresh', 'Refresh failed. Retrying.' + lastGood, true);
    } else if (ops) {
      showMessage('ops-refresh', 'Dashboard refresh failed. Retrying.', true);
    }
  } finally {
    refreshing = false;
  }
}

/** Show the public match immediately from state; always refresh it from the game endpoint. */
function showGame(gameId) {
  const game = state.games.find(item => item.id === gameId);
  if (!game) return;
  openPanel(rounds[game.id], `<div id="match-snapshot" data-version="${esc(game.version)}">${matchDetail(game)}</div>
    <p id="match-refresh" class="fine muted">Checking for updates…</p>`);
  lastMatchCheck = null;
  activeMatch = game.id;
  void refresh();
}

/** Show a standalone login or the operator's current game editor. */
function showKeeper(selectedId, confirmation = '') {
  if (!state) return;
  const body = state.isAdmin ? keeperEditor(state.games, selectedId, state.locked) : `
    <form id="login-form"><p class="panel-intro">Sign in to publish match scores and lock entries across all pools.</p>
      <label>Scorekeeper key<input type="password" name="key" autocomplete="current-password" required></label>
      <p class="form-message" id="login-message" role="status"></p><button type="submit" class="button gold">Sign in <span aria-hidden="true">→</span></button></form>`;
  openPanel('Scorekeeper', body);
  if (confirmation) {
    const message = document.createElement('p');
    message.className = 'notice';
    message.setAttribute('role', 'status');
    message.textContent = confirmation;
    panelBody.prepend(message);
  }
  updateShootout();
}

/** Show the share action and the invitation as readable, selectable text. */
function showShare() {
  openPanel('Invite friends', `<p class="panel-intro">Join <b>${esc(state.pool.name)}</b> with this link or six-letter pool code.</p>
    <p class="share-code">${esc(state.pool.code)}</p>
    <label>Invitation link<input id="invite-link" readonly value="${esc(poolUrl(state.pool.code).href)}"></label>
    <p class="form-message" id="share-message" role="status"></p>
    <button type="button" class="button gold" data-action="copy">Copy invitation link <span aria-hidden="true">↗</span></button>
    <p class="fine muted">On localhost, open the link in a private window to play as a friend.</p>`);
}

/** Give the media owners and adapted venue photograph clear attribution. */
function showCredits() {
  openPanel('Sources & credits', `<div class="credits"><h3>2026 tournament</h3><p>Games and kickoff times follow the <a href="https://www.columbussports.org/d3soccer/">Columbus championship host schedule</a>. Match scores are local demo results.</p>
    <h3>Team marks</h3><p>Team marks are displayed in grayscale and belong to their respective institutions. Sources include <a href="https://athletics.amherst.edu/">Amherst Athletics</a>, <a href="https://athletics.stolaf.edu/">St. Olaf Athletics</a>, <a href="https://www.cortlandreddragons.com/">Cortland Athletics</a> and the <a href="https://www.ncaa.com/sites/default/files/images/logos/schools/bgd/carnegie-mellon.svg">Carnegie Mellon mark from NCAA.com</a>.</p>
    <h3>Stadium photograph</h3><p><a href="https://commons.wikimedia.org/wiki/File:Drone_Last_Game_at_Historic_Crew_Stadium_(2021).jpg">Historic Crew Stadium by InvadingInvader</a>. Cropped, resized and converted to grayscale. This image is available under <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a>.</p><h3>Type</h3><p>Barlow Condensed by Jeremy Tribby, distributed under the <a href="/static/fonts/OFL.txt">SIL Open Font License</a>.</p></div>`);
}

/** Dispatch application buttons; browser-native controls preserve standard keyboard behavior. */
async function handleAction(event) {
  const button = event.target.closest('[data-action]');
  if (!button) return;
  const action = button.dataset.action;
  if (action === 'close') return panel.close();
  if (action === 'credits') return showCredits();
  if (action === 'retry') return location.reload();
  if (action === 'simulate') return simulateFans();
  if (!state) return;
  if (action === 'match') return showGame(button.dataset.game);
  if (action === 'keeper') {
    try {
      await readState();
    } catch (error) {
      return notify(error.message);
    }
    return showKeeper();
  }
  if (action === 'share') return showShare();
  if (action === 'picks') return openPanel('Your bracket', pickForm(state));
  if (action === 'entry') {
    const entry = state.pool?.entries[Number(button.dataset.index)];
    if (entry?.picks) openPanel(entry.name + '’s bracket', pickSummary(entry.picks, state.games));
    return;
  }
  if (action === 'create') {
    return openPanel('Create a pool', `
      <form id="create-form">
        <p class="panel-intro">Give your friends a place to make their picks.</p>
        <label>Pool name<input name="name" maxlength="48" required placeholder="e.g. Sunday League"></label>
        <p class="form-message" id="create-message" role="status"></p>
        <button class="button gold">Create pool <span aria-hidden="true">↗</span></button>
      </form>`);
  }
  if (action === 'join') {
    return openPanel('Join a pool', `
      <form id="join-form">
        <label>Six-letter pool code
          <input class="code-input" name="code" minlength="6" maxlength="6" pattern="[A-Za-z]{6}"
            autocapitalize="characters" spellcheck="false" required placeholder="ABCDEF">
        </label>
        <p class="form-message" id="join-message" role="status"></p>
        <button class="button gold">Join pool <span aria-hidden="true">→</span></button>
      </form>`);
  }
  if (action === 'copy') {
    const link = document.getElementById('invite-link');
    try {
      await navigator.clipboard.writeText(link.value);
      showMessage('share-message', 'Invitation link copied.');
    } catch {
      link.focus();
      link.select();
      showMessage('share-message', 'Link selected. Copy it using your keyboard or device menu.');
    }
  }
  if (action === 'confirm-lock') {
    openPanel('Lock all entries?', `
      <p class="panel-intro">This closes bracket submissions and edits for every pool in this tournament.
        Players will be able to see each other’s picks.</p>
      <form id="lock-form">
        <p class="form-message" id="lock-message" role="status"></p>
        <div class="button-row">
          <button type="submit" class="button dark">Lock all entries</button>
          <button type="button" class="button outline" data-action="keeper">Keep entries open</button>
        </div>
      </form>`);
  }
}

/** Post one browser form and route its validated response back to the correct screen. */
async function handleSubmit(event) {
  event.preventDefault();
  const form = event.target;
  const fields = new FormData(form);
  const submit = form.querySelector('[type=submit],button:not([type])');
  const messageId = form.id.replace('-form', '-message');
  if (!submit || submit.disabled) return;
  submit.disabled = true;
  showMessage(messageId, 'Saving…');
  try {
    if (form.id === 'create-form') {
      const pool = await requestJson('/api/pools', {name: fields.get('name')}, state.csrfToken);
      return location.assign(poolUrl(pool.code));
    }
    if (form.id === 'join-form') {
      const invite = String(fields.get('code')).trim().toUpperCase();
      await requestJson('/api/state?code=' + encodeURIComponent(invite));
      return location.assign(poolUrl(invite));
    }
    if (form.id === 'picks-form') {
      const picks = {
        sf1: fields.get('sf1'),
        sf2: fields.get('sf2'),
        final: fields.get('final')
      };
      if (!picks.sf1 || !picks.sf2 || !picks.final) {
        throw new Error('Choose both semifinal winners and a champion.');
      }
      const entryPath = '/api/pools/' + encodeURIComponent(code) + '/entries';
      const entry = {name: fields.get('name'), picks};
      await requestJson(entryPath, entry, state.csrfToken);
      await readState();
      renderTournament();
      panel.close();
      notify('Bracket saved.');
    } else if (form.id === 'login-form') {
      await requestJson('/api/admin/login', {key: fields.get('key')}, state.csrfToken);
      await readState();
      showKeeper();
    } else if (form.id === 'lock-form') {
      await requestJson('/api/admin/lock', {}, state.csrfToken);
      await readState();
      renderTournament();
      showKeeper(undefined, 'Entries locked across all pools.');
    } else if (form.id === 'score-form') {
      const scoreUpdate = {
        homeScore: Number(fields.get('homeScore')),
        awayScore: Number(fields.get('awayScore')),
        status: fields.get('status'),
        version: Number(form.dataset.version),
        message: fields.get('message')
      };
      const shootoutWinner = fields.get('winner');
      if (shootoutWinner) scoreUpdate.winner = shootoutWinner;
      const gamePath = '/api/admin/games/' + encodeURIComponent(form.dataset.game);
      await requestJson(gamePath, scoreUpdate, state.csrfToken);
      await readState();
      renderTournament();
      showKeeper(form.dataset.game, 'Match update published.');
    }
  } catch (error) {
    if (error.status === 409 && form.id === 'score-form') {
      try {
        await readState();
        showKeeper(form.dataset.game, error.message + ' The latest match state is now shown.');
      } catch {
        showMessage(messageId, error.message, true);
      }
    } else {
      showMessage(messageId, error.message, true);
    }
  } finally {
    submit.disabled = false;
  }
}

/** Keep dependent radio choices, score fields, and game selection in sync. */
function handleChange(event) {
  const input = event.target;
  if (input.id === 'keeper-game') return showKeeper(input.value);
  if (input.closest('#score-form')) return updateShootout();
  if (input.closest('#picks-form') && ['sf1','sf2'].includes(input.name)) {
    const fields = new FormData(input.form);
    const picks = {sf1: fields.get('sf1'), sf2: fields.get('sf2'), final: fields.get('final')};
    document.getElementById('final-options').innerHTML = finalOptions(picks);
  }
}

/** Bootstrap navigation and polling or show a recoverable startup error. */
async function start() {
  document.getElementById(ops ? 'ops-navigation' : 'pool-navigation').setAttribute('aria-current', 'page');
  if (code) {
    document.getElementById('pool-navigation').href = poolUrl(code);
    document.getElementById('ops-navigation').href = '/ops?pool=' + encodeURIComponent(code);
  }
  try {
    await readState();
    if (ops) {
      document.title = 'Operations | Touchline';
      main.innerHTML = opsPage(await requestJson('/api/metrics'), demo);
    } else renderTournament();
    setInterval(refresh, 2000);
  } catch (error) {
    main.innerHTML = `<section class="wrap startup-error"><p class="eyebrow">Tournament access</p><h1>Couldn’t open this page</h1><p>${esc(error.message)}</p><div class="button-row"><button class="button gold" data-action="retry">Try again</button><a class="button outline" href="/">Tournament home</a></div></section>`;
  }
}

document.addEventListener('click', handleAction);
document.addEventListener('submit', handleSubmit);
document.addEventListener('change', handleChange);
document.addEventListener('visibilitychange', refresh);
window.addEventListener('pagehide', () => demo.controller?.abort());
panel.addEventListener('close', () => {
  activeMatch = undefined;
  if (!ops && state) { pollPass = 2; void refresh(); }
});
void start();
