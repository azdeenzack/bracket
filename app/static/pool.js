/** Render the tournament landing page, pool entries, and three-game bracket editor. */
import {escapeHtml as esc, fixtureTime, rounds, statusBadge, teamMark, teams} from './ui.js';

/** Render a match card with scores supplied solely by the server. */
function matchCard(game) {
  const sides = [
    [game.home, 'Winner of SF 1', game.homeScore],
    [game.away, 'Winner of SF 2', game.awayScore]
  ];
  const rows = sides.map(([name, fallback, score]) => `
    <span class="match-team">
      ${teamMark(name)}<span>${esc(name || fallback)}</span>
      <em>${game.status === 'scheduled' ? '–' : esc(score ?? 0)}</em>
    </span>`).join('');
  return `<button class="match-card" type="button" data-action="match" data-game="${esc(game.id)}" aria-label="Open ${esc(rounds[game.id])}, ${esc(game.home || 'winner of semifinal one')} versus ${esc(game.away || 'winner of semifinal two')}">
    <span class="match-card-top"><span class="eyebrow">${esc(rounds[game.id])}</span>${statusBadge(game.status)}</span>
    ${rows}<span class="match-card-foot"><span>${esc(fixtureTime(game.scheduledAt))}</span><strong aria-hidden="true">↗</strong></span></button>`;
}

/** The match center is accessible with or without a pool invitation. */
function matchCenter(games) {
  return `<section class="matches" id="matches"><div class="section-head"><div><p class="eyebrow"><i class="gold-rule"></i> Tournament schedule</p><h2>Match center</h2></div><span class="subtle-label">All times Eastern</span></div>
    <div class="match-grid">${games.map(matchCard).join('')}</div></section>`;
}

/** The home page introduces the tournament and two available pool actions. */
export function landingPage(state) {
  const savedPools = state.myPools || [];
  const personalLinks = savedPools.map(pool => `
    <li><a href="/?pool=${encodeURIComponent(pool.code)}">
      <strong>${esc(pool.name)}</strong>
      <small>${pool.isOwner ? 'Pool owner' : 'Player'} · ${pool.hasEntry ? 'Bracket saved' : 'No entry yet'}</small>
      <b aria-hidden="true">→</b>
    </a></li>`).join('');
  const recent = personalLinks ? `
    <section class="surface my-pools">
      <p class="eyebrow"><i class="gold-rule"></i> This browser</p>
      <h2>Your pools</h2><ul>${personalLinks}</ul>
    </section>` : '';
  const deadlineMessage = state.locked
    ? 'Follow the matches and check your pool standings.'
    : `Submit your bracket by <b>${esc(fixtureTime(state.deadline))}</b>.`;
  return `<section class="hero"><div class="wrap hero-inner">
      <p class="hero-kicker"><i class="gold-rule"></i> 2026 NCAA · Men's Division III soccer</p>
      <h1>Final Four<span>Bracket Pool</span></h1>
      <p class="hero-intro">Pick the finalists and champion. Follow every match with your friends.</p>
      <div class="hero-actions">${state.locked ? '' : '<button class="button gold" data-action="create">Create a pool <span aria-hidden="true">↗</span></button>'}<button class="button ghost" data-action="join">Join a pool <span aria-hidden="true">→</span></button></div>
      <span class="venue"><span aria-hidden="true" class="pin"></span> Historic Crew Stadium · Columbus, Ohio</span>
    </div></section>
    <div class="deadline-band"><div class="wrap deadline-inner">
      <strong><i class="status-dot"></i>${state.locked ? 'Entries locked' : 'Entries open'}</strong>
      <span>${deadlineMessage}</span>
    </div></div>
    <div class="wrap lower-content">${recent}${matchCenter(state.games)}</div>`;
}

/** One selectable team in the bracket editor. A selected pick has a visible radio and label. */
function pickOption(gameId, team, selection, unavailable) {
  if (!team) return `<div class="pick-option pending">${teamMark(null)}<span>${esc(unavailable)}</span></div>`;
  return `<label class="pick-option"><input type="radio" name="${esc(gameId)}" value="${esc(team)}" ${selection === team ? 'checked' : ''} required>
    ${teamMark(team)}<span>${esc(team)}<small>${esc(teams[team]?.nickname || '')}</small></span><i aria-hidden="true"></i></label>`;
}

/** Rebuild only the championship contenders when a semifinal pick changes. */
export function finalOptions(picks) {
  return pickOption('final', picks.sf1, picks.final, 'Select semifinal 1 winner') +
    pickOption('final', picks.sf2, picks.final, 'Select semifinal 2 winner');
}

/** Show the full pick form, using the latest saved entry as its initial values. */
export function pickForm(state) {
  const entry = state.myEntry;
  const picks = entry?.picks || {};
  const semiCards = state.games.filter(game => game.id !== 'final').map(game => `
    <fieldset class="pick-match"><legend>${esc(rounds[game.id])}</legend>
      ${pickOption(game.id, game.home, picks[game.id])}${pickOption(game.id, game.away, picks[game.id])}</fieldset>`).join('');
  return `<form id="picks-form"><div class="panel-intro"><p>Choose a winner in each semifinal, then pick your champion. Each correct pick earns one point.</p></div>
    <label>Your name<input name="name" autocomplete="nickname" maxlength="48" required value="${esc(entry?.name || '')}" placeholder="Name on the leaderboard"></label>
    <div class="pick-grid">${semiCards}</div><fieldset class="pick-match championship"><legend>Champion</legend><div id="final-options">${finalOptions(picks)}</div></fieldset>
    <p class="form-message" id="picks-message" role="status"></p>
    <button type="submit" class="button gold">Save bracket <span aria-hidden="true">✓</span></button></form>`;
}

/** Print one saved bracket. The caller checks disclosure permissions before calling. */
export function pickSummary(picks, games) {
  const selections = games.map(game => {
    const selected = picks[game.id];
    let outcome = '';
    if (game.status === 'final') {
      const correct = game.winner === selected;
      outcome = `<small class="pick-outcome">${correct ? 'Correct · +1 point' : 'Miss · 0 points'}</small>`;
    }
    return `<div><dt>${esc(rounds[game.id])}</dt>
      <dd>${teamMark(selected)}<span>${esc(selected)}${outcome}</span></dd></div>`;
  }).join('');
  return `<dl class="pick-summary">${selections}</dl>`;
}

/** Render visibility-aware pool standings and controls for examining individual brackets. */
function standings(pool, locked) {
  const members = pool.entries || [];
  const rows = members.map((entry, index) => {
    const action = entry.picks ? `<button class="text-button" data-action="entry" data-index="${index}">View picks</button>` : '<span class="fine muted">Hidden until lock</span>';
    return `<tr>
      <td>${esc(entry.rank ?? '—')}</td>
      <td><b>${esc(entry.name)}</b>${entry.isMine ? ' <span class="you">You</span>' : ''}</td>
      <td>${esc(entry.points ?? 0)}</td><td>${action}</td>
    </tr>`;
  }).join('');
  const memberTable = rows ? `
    <div class="table-scroll" tabindex="0" aria-label="Pool standings">
      <table><thead><tr><th>Rank</th><th>Player</th><th>Pts</th><th>Bracket</th></tr></thead>
        <tbody>${rows}</tbody></table>
    </div>` : '<p class="empty">No brackets submitted yet.</p>';
  return `<section class="surface"><div class="section-head"><div><p class="eyebrow">Pool table</p><h2>Standings</h2></div><span class="subtle-label">${members.length} ${members.length === 1 ? 'entry' : 'entries'}</span></div>
    <p class="fine muted">${locked ? 'One point per correct winner. Ties share a rank.' : 'Other players’ picks appear once entries lock.'}</p>
    ${memberTable}</section>`;
}

/** Render a pool with invitation, entry status, standings, and public match details. */
export function poolPage(state) {
  const pool = state.pool;
  const entry = state.myEntry;
  const entryAction = state.locked ? '' : `<button class="button gold" data-action="picks">${entry ? 'Edit bracket' : 'Make my picks'} <span aria-hidden="true">↗</span></button>`;
  return `<div class="pool-banner"><div class="wrap pool-title"><div><p class="hero-kicker"><i class="gold-rule"></i> Final Four bracket pool</p><h1>${esc(pool.name)}</h1>
    <p>${state.locked ? 'Entries locked · Follow results below' : `Entries close ${esc(fixtureTime(state.deadline))}`}</p></div>
    <div class="invite"><span class="eyebrow">Pool code</span><strong>${esc(pool.code)}</strong><button class="button ghost" data-action="share">Share pool <span aria-hidden="true">↗</span></button></div></div></div>
    <div class="wrap lower-content"><section class="surface entry-panel"><div class="section-head"><div><p class="eyebrow"><i class="gold-rule"></i> My entry</p><h2>${entry ? esc(entry.name) + '’s bracket' : 'Your bracket'}</h2></div>${entryAction}</div>
      ${entry?.picks ? pickSummary(entry.picks, state.games) : `<p class="muted">${state.locked ? 'This browser did not submit an entry before the lock.' : 'Choose two finalists and a champion before entries close.'}</p>`}</section>
    ${standings(pool, state.locked)}${matchCenter(state.games)}</div>`;
}
