// The shell: login screen, status header, tabs, toasts and the confirm dialog.
import { h, clear } from './dom.js';
import { login, logout, getJson, setUnauthorizedHandler } from './api.js';
import { describeError, describeLoginError, isOffline, isUnauthorized } from './errors.js';
import { signOut } from './signout.js';
import { createStatus } from './status.js';
import { TABS } from './tabs.js';

const $ = (id) => document.getElementById(id);

const app = {
  status: null,
  tab: null,            // {id, module}
  switching: false,
  signedIn: false,
};

// --- toasts and the confirm dialog ---------------------------------------------------------------------------

function toast(text, kind = 'info') {
  const box = $('toasts');
  const item = h('button', { type: 'button', class: `toast toast-${kind}`, title: 'Dismiss' }, String(text));
  const remove = () => item.remove();
  item.addEventListener('click', remove);
  box.append(item);
  while (box.children.length > 4) box.firstChild.remove();
  setTimeout(remove, kind === 'error' ? 9000 : 4000);
}

function confirmDialog({ title = 'Are you sure?', message = '', confirmLabel = 'OK', cancelLabel = 'Cancel' } = {}) {
  const dialog = $('confirm');
  return new Promise((resolve) => {
    $('confirm-title').textContent = title;
    $('confirm-message').textContent = message;
    const yes = $('confirm-yes');
    const no = $('confirm-no');
    yes.textContent = confirmLabel;
    no.textContent = cancelLabel;
    let answer = false;
    const finish = () => {
      yes.removeEventListener('click', onYes);
      no.removeEventListener('click', onNo);
      dialog.removeEventListener('close', finish);
      resolve(answer);
    };
    const onYes = () => { answer = true; dialog.close(); };
    const onNo = () => { answer = false; dialog.close(); };
    yes.addEventListener('click', onYes);
    no.addEventListener('click', onNo);
    dialog.addEventListener('close', finish);
    dialog.showModal();
    no.focus();
  });
}

const ctx = {
  get status() { return app.status; },
  toast,
  confirm: confirmDialog,
};

// --- screens ---------------------------------------------------------------------------------------------------

function showLogin(message = '') {
  app.signedIn = false;
  teardownMain();
  $('main-screen').hidden = true;
  $('login-screen').hidden = false;
  const error = $('login-error');
  error.textContent = message;
  error.hidden = !message;
  $('password').focus();
}

function teardownMain() {
  if (app.tab && app.tab.module && typeof app.tab.module.unmount === 'function') {
    try {
      app.tab.module.unmount();
    } catch (err) {
      // a failing tab must not stop the sign-out
    }
  }
  app.tab = null;
  if (app.status) app.status.destroy();
  app.status = null;
}

function showMain() {
  app.signedIn = true;
  $('login-screen').hidden = true;
  $('main-screen').hidden = false;
  app.status = createStatus($('status'), ctx);
  const signOut = h('button', { type: 'button', class: 'btn btn-quiet', onClick: onSignOut }, 'Sign out');
  $('status').querySelector('.status-row').append(signOut);
  app.status.start();
  buildTabs();
  const wanted = TABS.find((tab) => tab.id === location.hash.slice(1)) || TABS[0];
  selectTab(wanted.id, true);
}

async function onSignOut() {
  const module = app.tab && app.tab.module;
  await signOut({
    flushTab: () => (module && typeof module.flush === 'function' ? module.flush() : undefined),
    logout,
  });
  showLogin();
}

// --- tabs ----------------------------------------------------------------------------------------------------

function buildTabs() {
  const list = $('tabs');
  clear(list);
  TABS.forEach((tab) => {
    list.append(h('button', {
      type: 'button', role: 'tab', class: 'tab', id: `tab-${tab.id}`, 'aria-controls': 'panel', 'aria-selected': 'false', tabindex: '-1',
      onClick: () => selectTab(tab.id),
      onKeydown: (event) => onTabKey(event, tab.id),
    }, tab.label));
  });
}

function onTabKey(event, id) {
  const index = TABS.findIndex((tab) => tab.id === id);
  let next = null;
  if (event.key === 'ArrowRight') next = (index + 1) % TABS.length;
  else if (event.key === 'ArrowLeft') next = (index - 1 + TABS.length) % TABS.length;
  else if (event.key === 'Home') next = 0;
  else if (event.key === 'End') next = TABS.length - 1;
  if (next === null) return;
  event.preventDefault();
  $(`tab-${TABS[next].id}`).focus();
  selectTab(TABS[next].id);
}

function markSelected(id) {
  for (const tab of TABS) {
    const button = $(`tab-${tab.id}`);
    const selected = tab.id === id;
    button.setAttribute('aria-selected', selected ? 'true' : 'false');
    button.tabIndex = selected ? 0 : -1;
  }
  $('panel').setAttribute('aria-labelledby', `tab-${id}`);
}

async function selectTab(id, first = false) {
  const tab = TABS.find((entry) => entry.id === id);
  if (!tab || app.switching || (app.tab && app.tab.id === id)) return;
  app.switching = true;
  try {
    const previous = app.tab && app.tab.module;
    if (previous && typeof previous.canLeave === 'function' && !(await previous.canLeave())) return;
    if (previous && typeof previous.unmount === 'function') previous.unmount();
    app.tab = { id, module: null };
    markSelected(id);
    if (!first) history.replaceState(null, '', `#${id}`);
    const panel = $('panel');
    clear(panel);
    if (!tab.load) {
      panel.append(h('p', { class: 'coming-soon' }, `${tab.label} will be available in an upcoming update.`));
      return;
    }
    panel.append(h('p', { class: 'loading' }, 'Loading...'));
    let module;
    try {
      module = await tab.load();
    } catch (err) {
      clear(panel).append(h('p', { class: 'notice', role: 'alert' }, `Could not load ${tab.label}.`));
      return;
    }
    if (!app.tab || app.tab.id !== id || !app.signedIn) return;
    app.tab.module = module;
    clear(panel);
    await module.mount(panel, ctx);
  } catch (err) {
    if (!isUnauthorized(err)) toast(describeError(err), 'error');
  } finally {
    app.switching = false;
  }
}

// --- start -----------------------------------------------------------------------------------------------------

async function onLoginSubmit(event) {
  event.preventDefault();
  const input = $('password');
  const button = $('login-submit');
  const error = $('login-error');
  error.hidden = true;
  button.disabled = true;
  try {
    await login(input.value);
    input.value = '';
    showMain();
  } catch (err) {
    input.value = '';
    error.textContent = describeLoginError(err);
    error.hidden = false;
    input.focus();
  } finally {
    button.disabled = false;
  }
}

export async function start() {
  setUnauthorizedHandler(() => {
    if (app.signedIn || $('login-screen').hidden) showLogin('Please sign in.');
  });
  $('login-form').addEventListener('submit', onLoginSubmit);
  try {
    await getJson('/api/state');
    showMain();
  } catch (err) {
    if (isUnauthorized(err)) return;                 // the handler has shown the login screen
    showLogin(isOffline(err) ? describeError(err) : '');
  }
}

if (typeof document !== 'undefined' && document.getElementById('login-form')) start();
