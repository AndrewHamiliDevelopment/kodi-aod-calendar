// The controls of the Custom panel's parameter form, one builder per describe() type (select, color, number, media).
// buildControl(model, hooks) -> {el, update(model)}: `model` is an entry of custom_model.formModel; update() copies a new
// model into the control without rebuilding it (so keyboard focus stays where it is). All text goes in through h().
import { h } from './dom.js';
import { normalizeHex, percent } from './display_model.js';
import { choiceLabel } from './media_model.js';

const ASCII_HELP = 'Make new art with "Create ASCII art" in the chooser. Only the picture is kept, not the text, so to change art later make a new one.';

function field(id, label, control, hint) {
  return h('div', { class: 'field' }, h('label', { for: id }, label), control, hint || null);
}

function selectControl(model, { id, write }) {
  const select = h('select', { id, onChange: (event) => write(event.target.value) },
    ...model.options.map((option) => h('option', { value: option.value }, option.label)));
  return { el: field(id, model.label, select), update: (m) => { if (select.value !== String(m.value)) select.value = String(m.value); } };
}

function colorControl(model, { id, write }) {
  const readout = h('code', { class: 'color-readout' });
  const input = h('input', { type: 'color', id, onInput: (event) => write(normalizeHex(event.target.value) || '#FFFFFF') });
  return {
    el: field(id, model.label, h('span', { class: 'color-wrap' }, input, readout)),
    update: (m) => {
      const value = normalizeHex(m.value) || '#FFFFFF';
      if (input.value !== value.toLowerCase()) input.value = value.toLowerCase();
      readout.textContent = value;
    },
  };
}

function numberControl(model, { id, write }) {
  const out = h('output', { class: 'range-out', for: id });
  const input = h('input', { type: 'range', id, min: model.min, max: model.max, step: model.step, onInput: (event) => write(Number(event.target.value)) });
  return {
    el: field(id, model.label, h('span', { class: 'range-wrap' }, input, out)),
    update: (m) => {
      const value = Number(m.value);
      if (Number(input.value) !== value) input.value = String(value);
      out.textContent = m.format === 'percent' ? percent(value) : String(value);
    },
  };
}

function mediaControl(model, { id, getMedia, openPicker }) {
  const thumb = h('span', { class: 'media-thumb', 'aria-hidden': 'true' });
  const name = h('span', { class: 'media-name' });
  const button = h('button', { type: 'button', id, class: 'media-choice', 'aria-haspopup': 'dialog', 'aria-describedby': `${id}-hint`, onClick: () => openPicker(button) },
    thumb, name, h('span', { class: 'media-change' }, 'Change'));
  const hint = h('p', { class: 'hint', id: `${id}-hint` });
  let shownId = null;
  return {
    el: field(id, model.label, button, hint),
    update: (m) => {
      const choice = choiceLabel(getMedia(), m.value);
      name.textContent = choice.text;
      button.classList.toggle('is-missing', choice.state === 'missing');
      if (shownId !== choice.id) {
        shownId = choice.id;
        thumb.replaceChildren(choice.state === 'none' ? h('span', { class: 'media-none' }, '-') : h('img', { class: 'picker-thumb', src: `/api/media/${encodeURIComponent(choice.id)}`, alt: '', width: 64, height: 36 }));
      }
      hint.textContent = m.mediaKind === 'ascii' ? ASCII_HELP : 'Pictures are made smaller before they are uploaded, so they load quickly.';
    },
  };
}

const BUILDERS = { select: selectControl, color: colorControl, number: numberControl, media: mediaControl };

/** hooks: {id, write(value), getMedia(), openPicker(openerButton)}. Returns null for a type this page cannot edit. */
export function buildControl(model, hooks) {
  const build = BUILDERS[model.type];
  return build ? build(model, hooks) : null;
}
