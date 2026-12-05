// The status block of the Claude status panel: what the poller on the TV device says (polling state, last good answer, the
// bridge's own source, the problem and its fixed sentence, the counts). Only the one-sentence headline is a live region, and it
// holds no times, so a refresh that changes nothing announces nothing. Every text is placed with textContent.
// createStatusView({onRetry}) -> {el, set({status, settings, problem, now})}; `problem` is the text of a failed read, or ''.
import { h, clear } from './dom.js';
import { describeStatus } from './claude_status_text.js';

export function createStatusView({ onRetry = () => {} } = {}) {
  const headline = h('p', { class: 'claude-status-headline', role: 'status' });
  const rows = h('dl', { class: 'claude-status-rows' });
  const counts = h('ul', { class: 'claude-counts', 'aria-label': 'Agents by state' });
  const problemEl = h('p', { class: 'notice', hidden: true });
  const retry = h('button', { type: 'button', class: 'btn btn-small', onClick: () => onRetry() }, 'Check the status again');
  const el = h('section', { class: 'claude-status', 'aria-labelledby': 'claude-status-title' },
    h('h3', { id: 'claude-status-title' }, 'Status'), headline, rows, counts, h('div', { class: 'claude-status-problem' }, problemEl, retry));

  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }

  return {
    el,
    set({ status, settings, problem = '', now = new Date() }) {
      const words = describeStatus(status, settings, now);
      setText(headline, words.headline);
      headline.className = `claude-status-headline claude-tone-${words.tone}`;
      clear(rows);
      for (const row of words.rows) rows.append(h('div', { class: 'claude-status-row' }, h('dt', {}, row.label), h('dd', {}, row.value)));
      rows.hidden = words.rows.length === 0;
      clear(counts);
      if (words.counts) for (const item of words.counts) counts.append(h('li', {}, h('span', { class: 'claude-count-label' }, item.label), h('span', { class: 'claude-count-value' }, String(item.value))));
      counts.hidden = !words.counts;
      setText(problemEl, problem ? `Could not read the status. ${problem}` : '');
      problemEl.hidden = !problem;
      retry.hidden = !problem;
    },
  };
}
