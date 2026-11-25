// A minimal DOM for tests of modules that build elements with dom.js `h()`: just enough of document, Node and elements
// (children, style object, attributes, classList, insertBefore, nextSibling, textContent). Not a browser: it only lets
// a module run so that a crash (a shadowed variable, a wrong element) shows up in Node. installFakeDom() returns restore().

class FakeNode {
  constructor() { this.parentNode = null; }
  get nextSibling() {
    if (!this.parentNode) return null;
    const list = this.parentNode.childNodes;
    return list[list.indexOf(this) + 1] || null;
  }
  remove() {
    if (!this.parentNode) return;
    const list = this.parentNode.childNodes;
    list.splice(list.indexOf(this), 1);
    this.parentNode = null;
  }
}

class FakeText extends FakeNode {
  constructor(text) { super(); this.data = String(text); }
  get textContent() { return this.data; }
  set textContent(value) { this.data = String(value); }
}

class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.style = {};
    this.attrs = {};
    this.dataset = {};
    this.className = '';
    this.hidden = false;
    this.clientWidth = 960;
    this.listeners = {};
    const self = this;
    this.classList = {
      contains: (name) => self.className.split(/\s+/).includes(name),
      add: (name) => { if (!self.classList.contains(name)) self.className = `${self.className} ${name}`.trim(); },
      remove: (name) => { self.className = self.className.split(/\s+/).filter((c) => c && c !== name).join(' '); },
      toggle: (name, force) => {
        const on = force === undefined ? !self.classList.contains(name) : Boolean(force);
        if (on) self.classList.add(name); else self.classList.remove(name);
        return on;
      },
    };
  }
  get children() { return this.childNodes.filter((n) => n instanceof FakeElement); }
  get firstChild() { return this.childNodes[0] || null; }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(''); }
  set textContent(value) {
    for (const child of this.childNodes) child.parentNode = null;
    this.childNodes = [];
    if (value !== '') this.append(new FakeText(value));
  }
  append(...nodes) {
    for (const node of nodes) {
      const child = typeof node === 'string' ? new FakeText(node) : node;
      child.remove();
      child.parentNode = this;
      this.childNodes.push(child);
    }
  }
  removeChild(node) {
    node.remove();
    return node;
  }
  insertBefore(node, ref) {
    node.remove();
    node.parentNode = this;
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at < 0) this.childNodes.push(node); else this.childNodes.splice(at, 0, node);
    return node;
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  toggleAttribute(name, force) { if (force) this.attrs[name] = ''; else delete this.attrs[name]; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
  focus() { this.focused = true; }
}

export function installFakeDom() {
  const previous = { document: globalThis.document, Node: globalThis.Node };
  const listeners = {};
  globalThis.Node = FakeNode;
  globalThis.document = {
    hidden: false,
    createElement: (tag) => new FakeElement(tag),
    createElementNS: (ns, tag) => new FakeElement(tag),
    createTextNode: (text) => new FakeText(text),
    addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener: (type, fn) => { listeners[type] = (listeners[type] || []).filter((f) => f !== fn); },
  };
  return function restore() {
    if (previous.document === undefined) delete globalThis.document; else globalThis.document = previous.document;
    if (previous.Node === undefined) delete globalThis.Node; else globalThis.Node = previous.Node;
  };
}

export { FakeElement, FakeText };
