/** Match-center display and scorekeeper form fragments. The caller owns polling and saves. */
import {clockTime, escapeHtml as esc, fixtureTime, rounds, statusBadge, teamMark} from './ui.js';

/** Render one side of the match scoreboard, including undetermined finalists. */
function scoreSide(team, placeholder, score, scheduled) {
  return `<div class="score-side">${teamMark(team)}<strong>${esc(team || placeholder)}</strong>
    <b>${scheduled ? '–' : esc(score ?? 0)}</b></div>`;
}

/** Create the public scoreboard and newest-first event feed. */
export function matchDetail(game) {
  const scheduled = game.status === 'scheduled';
  const events = game.events || [];
  const history = events.length ? `<ol class="timeline">${events.map(event =>
    `<li><time>${esc(clockTime(event.at))}</time><span>${esc(event.message)}</span></li>`).join('')}</ol>`
    : '<p class="empty">The scorekeeper has not posted an update yet.</p>';
  return `<div class="match-detail-head">${statusBadge(game.status)}<span>${esc(fixtureTime(game.scheduledAt))}</span></div>
    <div class="scoreboard">${scoreSide(game.home, 'Winner of SF 1', game.homeScore, scheduled)}
      <span class="versus">vs</span>${scoreSide(game.away, 'Winner of SF 2', game.awayScore, scheduled)}</div>
    ${game.winner ? `<p class="winner-line">${esc(game.winner)} ${game.id === 'final' ? 'wins the championship.' : 'advances to the final.'}</p>` : ''}
    <h3>Match updates</h3>${history}
    <p class="fine muted">Scores entered by the tournament scorekeeper.</p>`;
}

/** Populate an authorized editor with a snapshot whose version stays fixed while editing. */
export function keeperEditor(games, selectedId, locked) {
  const game = games.find(item => item.id === selectedId) || games[0];
  const canEdit = Boolean(game.home && game.away && game.status !== 'final');
  const choices = games.map(item => `<option value="${esc(item.id)}" ${item.id === game.id ? 'selected' : ''}>${esc(rounds[item.id])} · ${esc(item.home || 'TBD')} vs ${esc(item.away || 'TBD')}</option>`).join('');
  const editing = `<form id="score-form" data-game="${esc(game.id)}" data-version="${esc(game.version)}">
      <div class="score-inputs"><label>${esc(game.home)}<input name="homeScore" type="number" min="0" max="99" step="1" value="${esc(game.homeScore ?? 0)}" required></label>
      <label>${esc(game.away)}<input name="awayScore" type="number" min="0" max="99" step="1" value="${esc(game.awayScore ?? 0)}" required></label></div>
      <label>Match status<select name="status"><option value="live">Live</option><option value="final">Final</option></select></label>
      <label id="shootout-label" hidden>Shootout winner<select name="winner"><option value="">Select the advancing team</option>
        <option>${esc(game.home)}</option><option>${esc(game.away)}</option></select></label>
      <label>Update note <span class="optional">Optional</span><input name="message" maxlength="200" placeholder="e.g. 62′ goal from a corner"></label>
      <p class="fine muted">Starting play locks all entries. A final score closes this match.</p>
      <p class="form-message" id="score-message" role="status"></p>
      <button type="submit" class="button gold">Publish update <span aria-hidden="true">↗</span></button>
    </form>`;
  const reason = game.status === 'final' ? 'This match is final and its score is closed.' : 'Both semifinal winners must be known before the final can begin.';
  return `<label>Match<select id="keeper-game">${choices}</select></label>
    ${canEdit ? editing : `<p class="notice">${reason}</p>`}
    <section class="lock-controls"><div><h3>Bracket entries</h3><p class="fine muted">${locked ? 'Entries are locked across all pools.' : 'Close predictions across every pool before kickoff.'}</p></div>
      ${locked ? '' : '<button type="button" class="button outline" data-action="confirm-lock">Lock entries</button>'}</section>`;
}

/** Show the winner selector only for a final tied after normal play. */
export function updateShootout() {
  const form = document.getElementById('score-form');
  if (!form) return;
  const fields = form.elements;
  const isTie = fields.status.value === 'final' && fields.homeScore.value === fields.awayScore.value;
  document.getElementById('shootout-label').hidden = !isTie;
  fields.winner.required = isTie;
  if (!isTie) fields.winner.value = '';
}
