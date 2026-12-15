// Kiểm thử luồng bất đồng bộ của giao diện bằng DOM/fetch giả, không cần npm install.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor(tag = 'div') {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.value = '';
    this.textContent = '';
    this.disabled = false;
    this.hidden = false;
    this.className = '';
    this.classList = {add() {}, remove() {}, toggle() {}};
  }
  appendChild(child) { child.parent = this; this.children.push(child); return child; }
  append(...children) { children.forEach(child => this.appendChild(child)); }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  querySelector(selector) {
    return this.children.find(child => child.className.split(' ').includes(selector.slice(1)));
  }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(item => item !== this); }
  addEventListener(name, listener) { (this.listeners[name] ||= []).push(listener); }
  fire(name, extra = {}) {
    for (const listener of this.listeners[name] || []) {
      listener({preventDefault() {}, target: this, ...extra});
    }
  }
  focus() {}
}

const userA = {id: '1', name: 'Account A', email: 'a@example.test'};
const userB = {id: '2', name: 'Account B', email: 'b@example.test'};
function conversation(id, title = 'Question ' + id) {
  return {id, title, created_at: '2026-11-23T01:00:00Z', updated_at: '2026-11-23T02:00:00Z'};
}
function turn(question = 'Old question', answer = 'Old answer') {
  return {id: '1', question, answer, source: 'pdf', notice: '', created_at: '2026-11-23T02:00:00Z'};
}
function result(id = '1', answer = 'Saved answer') {
  return {conversation_id: id, conversation: conversation(id),
    question: 'New question', answer, source: 'pdf', notice: ''};
}
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}
async function flush() {
  for (let i = 0; i < 10; i++) await new Promise(resolve => setImmediate(resolve));
}

async function app({initialUser = userA, histories = [], routes = {}, confirmDelete = true} = {}) {
  const elements = new Map();
  const calls = [];
  const confirmations = [];
  const document = {
    getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); },
    createElement(tag) { return new Element(tag); }
  };
  const defaults = {
    '/api/me': () => ({user: initialUser}),
    '/api/chat-config': () => ({questions: []}),
    '/api/conversations': () => ({conversations: histories}),
    '/api/logout': () => ({ok: true})
  };
  const fetch = async (url, options = {}) => {
    calls.push({url, options});
    const handler = routes[url] || defaults[url];
    if (!handler) throw new Error('Unexpected fetch: ' + url);
    const value = await handler(options);
    return {ok: !(value.status >= 400), status: value.status || 200,
      async json() { return value.body || value; }};
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8'),
    {document, fetch, AbortController, console,
      confirm(message) { confirmations.push(message); return confirmDelete; }}, {filename: 'app.js'});
  await flush();
  return {
    get: id => document.getElementById(id), calls, confirmations,
    remove(id) {
      document.getElementById('historyList').children.find(row => row.dataset.conversationId === id)
        .querySelector('.history-delete').fire('click');
    },
    send(message) {
      document.getElementById('messageInput').value = message;
      document.getElementById('chatForm').fire('submit');
    },
    texts() {
      return document.getElementById('chatInner').children.map(row => row.querySelector('.bubble')?.textContent || '');
    }
  };
}

test('presets failing does not prevent independent chat; double send is blocked', async () => {
  const pending = deferred();
  const ui = await app({routes: {
    '/api/chat-config': () => ({status: 503, body: {error: 'Unavailable'}}),
    '/api/chat': () => pending.promise
  }});
  assert.equal(ui.get('messageInput').disabled, false);
  assert.equal(ui.get('sendButton').disabled, false);
  ui.send('A custom question outside presets');
  ui.send('Should not be sent twice');
  assert.equal(ui.calls.filter(call => call.url === '/api/chat').length, 1);
  assert.equal(ui.get('sendButton').disabled, true);
  const payload = JSON.parse(ui.calls.find(call => call.url === '/api/chat').options.body);
  assert.deepEqual(payload, {message: 'A custom question outside presets', conversation_id: null});
  pending.resolve(result());
  await flush();
  assert.ok(ui.texts().includes('Saved answer'));
  assert.equal(ui.get('historyList').children.length, 1);
  assert.equal(ui.get('sendButton').disabled, false);
});

test('page load restores latest history and sends only current question plus ID', async () => {
  const ui = await app({histories: [conversation('7')], routes: {
    '/api/conversations/7': () => ({conversation: conversation('7'), turns: [turn()]}),
    '/api/chat': () => result('7')
  }});
  assert.deepEqual(ui.texts(), ['Old question', 'Old answer']);
  ui.send('New independent question');
  await flush();
  const payload = JSON.parse(ui.calls.find(call => call.url === '/api/chat').options.body);
  assert.deepEqual(payload, {message: 'New independent question', conversation_id: '7'});
  assert.equal(ui.get('historyList').children.length, 1);
});

test('new chat creates nothing until send and keeps existing history', async () => {
  const ui = await app({histories: [conversation('1')], routes: {
    '/api/conversations/1': () => ({conversation: conversation('1'), turns: [turn()]})
  }});
  const requests = ui.calls.length;
  ui.get('newChat').fire('click');
  await flush();
  assert.equal(ui.calls.length, requests);
  assert.equal(ui.get('historyList').children.length, 1);
  assert.equal(ui.texts().some(text => text.includes('Old answer')), false);
});

test('late answer cannot appear in a newly opened blank chat', async () => {
  const pending = deferred();
  const ui = await app({routes: {'/api/chat': () => pending.promise}});
  ui.send('Question in original chat');
  ui.get('newChat').fire('click');
  pending.resolve(result('8', 'Answer belonging to original chat'));
  await flush();
  assert.equal(ui.texts().includes('Answer belonging to original chat'), false);
  assert.equal(ui.get('historyList').children.length, 1);
  assert.equal(ui.get('sendButton').disabled, false);
});

test('late answer cannot appear in a different stored conversation', async () => {
  const pending = deferred();
  const ui = await app({histories: [conversation('1'), conversation('2')], routes: {
    '/api/conversations/1': () => ({conversation: conversation('1'), turns: [turn('Q1', 'A1')]}),
    '/api/conversations/2': () => ({conversation: conversation('2'), turns: [turn('Q2', 'A2')]}),
    '/api/chat': () => pending.promise
  }});
  ui.send('Another question in chat 1');
  ui.get('historyList').children[1].querySelector('.history-item').fire('click');
  await flush();
  pending.resolve(result('1', 'Late answer from chat 1'));
  await flush();
  assert.deepEqual(ui.texts(), ['Q2', 'A2']);
  assert.equal(ui.get('sendButton').disabled, false);
});

test('late detail fetch cannot replace the new chat view', async () => {
  const pending = deferred();
  const ui = await app({histories: [conversation('1')], routes: {
    '/api/conversations/1': () => pending.promise
  }});
  ui.get('newChat').fire('click');
  pending.resolve({conversation: conversation('1'), turns: [turn()]});
  await flush();
  assert.equal(ui.texts().includes('Old answer'), false);
  assert.equal(ui.get('messageInput').disabled, false);
});

test('history fetch failing offers retry without locking chat', async () => {
  let fail = true;
  const ui = await app({routes: {
    '/api/conversations': () => fail ? {status: 503, body: {error: 'History unavailable'}} : {conversations: []}
  }});
  assert.equal(ui.get('retryHistory').hidden, false);
  assert.equal(ui.get('messageInput').disabled, false);
  fail = false;
  ui.get('retryHistory').fire('click');
  await flush();
  assert.equal(ui.get('retryHistory').hidden, true);
  assert.equal(ui.get('historyFeedback').textContent, '');
});

test('logout clears old history and late results cannot leak to next account', async () => {
  const pending = deferred();
  const ui = await app({routes: {
    '/api/chat': () => pending.promise,
    '/api/login': () => ({user: userB})
  }});
  ui.send('Private question from A');
  ui.get('logoutButton').fire('click');
  await flush();
  assert.equal(ui.get('historyList').children.length, 0);
  ui.get('authEmail').value = userB.email;
  ui.get('authPassword').value = 'password123';
  ui.get('authForm').fire('submit');
  await flush();
  pending.resolve(result('1', 'Private answer for A'));
  await flush();
  assert.equal(ui.get('accountName').textContent, userB.name);
  assert.equal(ui.texts().includes('Private answer for A'), false);
  assert.equal(ui.get('historyList').children.length, 0);
});

test('expired login clears history and opens authentication', async () => {
  const ui = await app({routes: {
    '/api/chat': () => ({status: 401, body: {error: 'Login expired'}})
  }});
  ui.send('A question');
  await flush();
  assert.equal(ui.get('authBackdrop').hidden, false);
  assert.equal(ui.get('messageInput').disabled, true);
  assert.equal(ui.get('historyList').children.length, 0);
});

test('canceling delete confirmation sends no DELETE and leaves history untouched', async () => {
  const ui = await app({histories: [conversation('1')], confirmDelete: false, routes: {
    '/api/conversations/1': () => ({conversation: conversation('1'), turns: [turn()]})
  }});
  ui.remove('1');
  await flush();
  assert.equal(ui.confirmations.length, 1);
  assert.ok(ui.confirmations[0].includes('Question 1'));
  assert.equal(ui.calls.filter(call => call.options.method === 'DELETE').length, 0);
  assert.deepEqual(ui.texts(), ['Old question', 'Old answer']);
  assert.equal(ui.get('historyList').children.length, 1);
});

test('deleting the open conversation removes only it and opens a blank chat', async () => {
  const ui = await app({histories: [conversation('1'), conversation('2')], routes: {
    '/api/conversations/1': options => options.method === 'DELETE' ? {ok: true} :
      {conversation: conversation('1'), turns: [turn()]}
  }});
  ui.remove('1');
  await flush();
  assert.deepEqual(ui.get('historyList').children.map(row => row.dataset.conversationId), ['2']);
  assert.equal(ui.texts().includes('Old answer'), false);
  assert.equal(ui.get('messageInput').disabled, false);
  assert.equal(ui.get('historyFeedback').textContent, 'Đã xóa cuộc trò chuyện.');
  const deletion = ui.calls.find(call => call.options.method === 'DELETE');
  assert.equal(deletion.options.headers['If-Match'], '"2026-11-23T01:00:00Z"');
});

test('deleting another conversation keeps the current chat visible', async () => {
  const ui = await app({histories: [conversation('1'), conversation('2')], routes: {
    '/api/conversations/1': () => ({conversation: conversation('1'), turns: [turn()]}),
    '/api/conversations/2': () => ({ok: true})
  }});
  ui.remove('2');
  await flush();
  assert.deepEqual(ui.texts(), ['Old question', 'Old answer']);
  assert.deepEqual(ui.get('historyList').children.map(row => row.dataset.conversationId), ['1']);
});

test('delete failure keeps conversation and shows retry; duplicate click is blocked', async () => {
  const pending = deferred();
  const ui = await app({histories: [conversation('1')], routes: {
    '/api/conversations/1': options => options.method === 'DELETE' ? pending.promise :
      {conversation: conversation('1'), turns: [turn()]}
  }});
  ui.remove('1');
  ui.remove('1');
  assert.equal(ui.calls.filter(call => call.options.method === 'DELETE').length, 1);
  assert.equal(ui.get('messageInput').disabled, true);
  pending.resolve({status: 503, body: {error: 'Không xóa được'}});
  await flush();
  assert.deepEqual(ui.texts(), ['Old question', 'Old answer']);
  assert.equal(ui.get('historyList').children.length, 1);
  assert.equal(ui.get('messageInput').disabled, false);
  assert.equal(ui.get('retryHistory').hidden, false);
});

test('late answer cannot recreate deleted conversation in the list or messages', async () => {
  const pending = deferred();
  const ui = await app({histories: [conversation('1')], routes: {
    '/api/conversations/1': options => options.method === 'DELETE' ? {ok: true} :
      {conversation: conversation('1'), turns: [turn()]},
    '/api/chat': () => pending.promise
  }});
  ui.send('Question still running');
  ui.remove('1');
  await flush();
  assert.equal(ui.get('sendButton').disabled, false);
  pending.resolve(result('1', 'Late deleted answer'));
  await flush();
  assert.equal(ui.get('historyList').children.length, 0);
  assert.equal(ui.texts().includes('Late deleted answer'), false);
  assert.equal(ui.get('historyEmpty').hidden, false);
});

test('late GET detail and list cannot restore a deleted conversation', async () => {
  const detail = deferred();
  const list = deferred();
  let listCalls = 0;
  const ui = await app({routes: {
    '/api/conversations': () => ++listCalls === 1 ? {conversations: [conversation('1')]} : list.promise,
    '/api/conversations/1': options => options.method === 'DELETE' ? {ok: true} : detail.promise
  }});
  ui.get('retryHistory').fire('click');
  ui.remove('1');
  await flush();
  list.resolve({conversations: [conversation('1')]});
  detail.resolve({conversation: conversation('1'), turns: [turn()]});
  await flush();
  assert.equal(ui.get('historyList').children.length, 0);
  assert.equal(ui.texts().includes('Old answer'), false);
});

test('a conversation already deleted in another tab is removed from this view', async () => {
  const ui = await app({histories: [conversation('1')], routes: {
    '/api/conversations/1': options => options.method === 'DELETE'
      ? {status: 404, body: {error: 'Không tìm thấy cuộc trò chuyện.'}}
      : {conversation: conversation('1'), turns: [turn()]}
  }});
  ui.remove('1');
  await flush();
  assert.equal(ui.get('historyList').children.length, 0);
  assert.equal(ui.texts().includes('Old answer'), false);
});

test('late delete response cannot remove another account conversation with the same ID', async () => {
  const pending = deferred();
  let account = 'A';
  const ui = await app({routes: {
    '/api/conversations': () => ({conversations: [conversation('1', 'Private ' + account)]}),
    '/api/conversations/1': options => options.method === 'DELETE' ? pending.promise :
      {conversation: conversation('1'), turns: [turn('Question ' + account, 'Answer ' + account)]},
    '/api/login': () => { account = 'B'; return {user: userB}; }
  }});
  ui.remove('1');
  ui.get('logoutButton').fire('click');
  await flush();
  ui.get('authEmail').value = userB.email;
  ui.get('authPassword').value = 'password123';
  ui.get('authForm').fire('submit');
  await flush();
  pending.resolve({ok: true});
  await flush();
  assert.equal(ui.get('historyList').children.length, 1);
  assert.deepEqual(ui.texts(), ['Question B', 'Answer B']);
  assert.equal(ui.get('accountName').textContent, userB.name);
});
