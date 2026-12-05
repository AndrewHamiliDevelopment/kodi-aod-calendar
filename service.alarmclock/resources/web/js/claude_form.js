// The plain fields of the Claude status panel (everything except the token, see claude_token.js): the on/off switch, the bridge
// address and the two time limits, each with its hint and its error line. It draws what it is given and reports edits;
// claude_panel.js owns the draft. createClaudeForm({onEdit}) -> {fields: {enabled, url, poll_seconds, stale_after_seconds}, sync(draft),
// paint(problems), focus(field)}. onEdit(key, value) with key enabled | url | poll | stale.
import { h } from './dom.js';
import { LIMITS, EXAMPLE_ADDRESS } from './claude_model.js';

export function createClaudeForm({ onEdit }) {
  const inputs = {};
  const errors = {};
  const describedBy = (name) => `claude-${name}-hint claude-${name}-error`;
  const hintFor = (name, text) => h('p', { class: 'hint', id: `claude-${name}-hint` }, text);
  const errorFor = (name) => {
    errors[name] = h('p', { class: 'field-error', id: `claude-${name}-error`, hidden: true });
    return errors[name];
  };
  const labelled = (name, label, control, hint) => h('div', { class: 'field' }, h('label', { for: `claude-${name}` }, label), control, hintFor(name, hint), errorFor(name));

  inputs.enabled = h('input', { type: 'checkbox', role: 'switch', id: 'claude-enabled', 'aria-describedby': describedBy('enabled'), onChange: (event) => onEdit('enabled', event.target.checked) });
  inputs.url = h('input', {
    type: 'text', id: 'claude-url', value: '', inputmode: 'url', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', maxlength: LIMITS.urlMax + 50,
    'aria-describedby': describedBy('url'), onInput: (event) => onEdit('url', event.target.value),
  });
  const numberInput = (name, key, limit) => h('input', {
    type: 'number', id: `claude-${name}`, value: '', min: limit.min, max: limit.max, step: 1, inputmode: 'numeric',
    'aria-describedby': describedBy(name), onInput: (event) => onEdit(key, event.target.value),
  });
  inputs.poll_seconds = numberInput('poll_seconds', 'poll', LIMITS.poll);
  inputs.stale_after_seconds = numberInput('stale_after_seconds', 'stale', LIMITS.stale);

  const fields = {
    enabled: h('div', { class: 'field field-check' },
      h('label', { class: 'check', for: 'claude-enabled' }, inputs.enabled, h('span', {}, 'Show the Claude status on the clock')),
      hintFor('enabled', 'Turn it off before you remove the address or the token of a bridge that is on.'), errorFor('enabled')),
    url: labelled('url', 'Bridge address', inputs.url,
      `Like ${EXAMPLE_ADDRESS}: the address and the port of the bridge, nothing after them. If you change the address you must enter the token again.`),
    poll_seconds: labelled('poll_seconds', 'Ask the bridge every (seconds)', inputs.poll_seconds,
      `${LIMITS.poll.min} to ${LIMITS.poll.max}. The bridge is asked this often while the clock is shown on the TV.`),
    stale_after_seconds: labelled('stale_after_seconds', 'Show "offline" after (seconds)', inputs.stale_after_seconds,
      `${LIMITS.stale.min} to ${LIMITS.stale.max}, and at least twice the interval above. After this long without a good answer the TV stops showing the old counts.`),
  };

  return {
    fields,
    /** Puts the draft's values into the inputs (after a load, a Save or Discard; not while typing). */
    sync(draft) {
      inputs.enabled.checked = Boolean(draft.enabled);
      inputs.url.value = draft.url;
      inputs.poll_seconds.value = draft.poll;
      inputs.stale_after_seconds.value = draft.stale;
    },
    /** problems: {field: text}; a field without one shows nothing. */
    paint(problems) {
      for (const name of Object.keys(inputs)) {
        const text = problems[name] || '';
        errors[name].textContent = text;
        errors[name].hidden = !text;
        inputs[name].setAttribute('aria-invalid', text ? 'true' : 'false');
      }
    },
    focus(field) {
      if (inputs[field]) inputs[field].focus();
    },
  };
}
