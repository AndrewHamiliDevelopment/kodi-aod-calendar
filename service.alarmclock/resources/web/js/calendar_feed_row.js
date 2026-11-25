// One calendar row of the Display tab: name, address, colour (with a sample pill), on/off, check interval, status, Refresh
// now and Remove. It only draws what it is given (paint) and reports edits through the handlers; calendar_feeds.js owns the
// draft. Every value goes in with value/textContent, never as HTML. Nothing here logs: addresses are secrets.
import { h, applyStyle } from './dom.js';
import { POLL, NAME_MAX, URL_MAX, normColor, pillTextColor } from './calendar_model.js';

const FIELDS = ['name', 'url', 'color', 'poll_minutes'];

export function createFeedRow(index, { onEdit, onBlur, onRemove, onRefresh }) {
  const id = (part) => `feed-${index}-${part}`;
  const inputs = {};
  const errors = {};

  const errorEl = (field) => {
    errors[field] = h('p', { class: 'field-error', id: id(`${field}-error`), hidden: true });
    return errors[field];
  };
  const describedBy = (field, extra = []) => [id(`${field}-error`), ...extra].join(' ');
  const labelled = (field, text, control, ...rest) => h('div', { class: `field feed-field feed-field-${field}` },
    h('label', { for: id(field) }, text), control, ...rest);

  inputs.name = h('input', { type: 'text', id: id('name'), maxlength: NAME_MAX + 20, autocomplete: 'off', 'aria-describedby': describedBy('name'),
    onInput: (e) => onEdit(index, 'name', e.target.value), onBlur: () => onBlur(index, 'name') });
  inputs.url = h('input', { type: 'text', id: id('url'), inputmode: 'url', maxlength: URL_MAX + 100, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
    'aria-describedby': describedBy('url', [id('url-hint')]), onInput: (e) => onEdit(index, 'url', e.target.value), onBlur: () => onBlur(index, 'url') });
  inputs.color = h('input', { type: 'color', id: id('color'), 'aria-describedby': describedBy('color', [id('color-warn')]),
    onInput: (e) => onEdit(index, 'color', normColor(e.target.value) || '#FFFFFF'), onBlur: () => onBlur(index, 'color') });
  inputs.poll_minutes = h('input', { type: 'number', id: id('poll_minutes'), min: POLL.min, max: POLL.max, step: 1, inputmode: 'numeric',
    'aria-describedby': describedBy('poll_minutes'), onInput: (e) => onEdit(index, 'poll_minutes', e.target.value), onBlur: () => onBlur(index, 'poll_minutes') });
  inputs.enabled = h('input', { type: 'checkbox', role: 'switch', id: id('enabled'), onChange: (e) => onEdit(index, 'enabled', e.target.checked) });

  const title = h('h4', { class: 'feed-title', id: id('title') });
  const pill = h('span', { class: 'feed-pill', 'aria-hidden': 'true' }, 'Sample');
  const readout = h('code', { class: 'color-readout' });
  const colorWarn = h('p', { class: 'field-warn', id: id('color-warn'), hidden: true });
  const rowError = h('p', { class: 'field-error', id: id('row-error'), hidden: true });
  const status = h('p', { class: 'feed-status', id: id('status') });
  const refreshBtn = h('button', { type: 'button', class: 'btn btn-small', 'aria-describedby': id('status'), onClick: () => onRefresh(index) }, 'Refresh now');
  const removeBtn = h('button', { type: 'button', class: 'btn btn-small btn-danger', onClick: () => onRemove(index) }, 'Remove');

  const el = h('li', { class: 'feed-row', role: 'group', 'aria-labelledby': id('title') },
    h('div', { class: 'feed-head' }, title, pill),
    labelled('name', 'Name', inputs.name, errorEl('name')),
    labelled('url', 'Calendar address (iCal link)', inputs.url,
      h('p', { class: 'hint', id: id('url-hint') }, 'A link that ends in .ics, or starts with webcal. Keep it private: it can give access to the calendar.'),
      errorEl('url')),
    h('div', { class: 'feed-grid' },
      labelled('color', 'Colour', h('span', { class: 'color-wrap' }, inputs.color, readout), errorEl('color'), colorWarn),
      labelled('poll_minutes', 'Check every (minutes)', inputs.poll_minutes,
        h('p', { class: 'hint' }, `${POLL.min} to ${POLL.max}.`), errorEl('poll_minutes'))),
    h('div', { class: 'field field-check' },
      h('label', { class: 'check', for: id('enabled') }, inputs.enabled, h('span', {}, 'Show this calendar on the TV'))),
    rowError, status,
    h('div', { class: 'feed-actions' }, refreshBtn, removeBtn));

  const setIfIdle = (input, value) => {
    if (input.value !== value && !(globalThis.document && globalThis.document.activeElement === input)) input.value = value;
  };

  return {
    el,
    focusField(field) {
      const target = inputs[field] || inputs.name;
      target.focus();
    },
    /** data: {number, feed, problems: {field: text}, rowProblem, warning, status: {text, tone}, canRefresh, busy, canRemove, dim}: dim is aod.common.dim_level (the pill text follows the dimmed colour). */
    paint(data) {
      const feed = data.feed;
      const name = typeof feed.name === 'string' ? feed.name.trim() : '';
      title.textContent = name || `New calendar ${data.number}`;
      setIfIdle(inputs.name, typeof feed.name === 'string' ? feed.name : '');
      setIfIdle(inputs.url, typeof feed.url === 'string' ? feed.url : '');
      setIfIdle(inputs.poll_minutes, String(feed.poll_minutes ?? ''));
      const color = normColor(feed.color);
      if (color && inputs.color.value !== color.toLowerCase()) inputs.color.value = color.toLowerCase();
      readout.textContent = color || '';
      applyStyle(pill, { backgroundColor: color || '#777777', color: color ? pillTextColor(color, data.dim) : '#FFFFFF' });
      inputs.enabled.checked = feed.enabled !== false;
      for (const field of FIELDS) {
        const text = data.problems[field] || '';
        errors[field].textContent = text;
        errors[field].hidden = !text;
        inputs[field].setAttribute('aria-invalid', text ? 'true' : 'false');
      }
      colorWarn.textContent = data.warning || '';
      colorWarn.hidden = !data.warning;
      rowError.textContent = data.rowProblem || '';
      rowError.hidden = !data.rowProblem;
      status.textContent = data.status.text;
      status.className = `feed-status feed-status-${data.status.tone}`;
      refreshBtn.disabled = !data.canRefresh || data.busy;
      refreshBtn.textContent = data.busy ? 'Refreshing…' : 'Refresh now';
      const who = name || `new calendar ${data.number}`;     // the visible text stays at the start of the accessible name
      refreshBtn.setAttribute('aria-label', `${refreshBtn.textContent}: ${who}`);
      removeBtn.setAttribute('aria-label', `Remove: ${who}`);
    },
  };
}
