// The order of the blocks of the Claude status panel and its fixed help texts. panelContent({form, status, sampleSelect}) -> [nodes].
import { h } from './dom.js';

export const INTRO = 'Shows how many Claude agents are working, need you or have failed, as one line at the bottom of the clock. It needs a Claude agent bridge on your network.';

export const HELP = Object.freeze([
  'The address and the token come from the Claude agent bridge. Plain http on your home network is the supported way, and nothing here is exposed to the internet. With https the bridge needs a certificate this device trusts.',
  'The TV shows only counts and short project names (aliases), never the token or the address. Project aliases are set up on the bridge itself, not here.',
  'The bridge only answers requests that name one of its allowed hosts: give the address exactly as the bridge lists it (host and port).',
  'The token is kept on this device and is never shown again. It is sent only to the address saved with it, which is why changing the address asks for it again. Clear token removes it and turns Claude status off.',
]);

export function panelContent({ form, status, sampleSelect }) {
  return [
    h('p', { class: 'hint' }, INTRO),
    form,
    status,
    h('div', { class: 'field' }, h('label', { for: 'claude-sample' }, 'Preview sample'), sampleSelect,
      h('p', { class: 'hint' }, 'Only changes the picture above while Claude status is on. The TV shows the real counts.')),
    h('details', { class: 'expand' }, h('summary', {}, 'How this works'), ...HELP.map((text) => h('p', { class: 'hint' }, text))),
  ];
}
