import assert from 'node:assert/strict';
import { mkdirSync, symlinkSync, unlinkSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { once } from 'node:events';
import test from 'node:test';
import pi from '../pi/index.ts';
import opencode from '../opencode/index.ts';
import { fixture } from './peer.mjs';
import { status } from '../client/status.ts';

async function local(t, published = false) {
  const peer = await fixture(t);
  process.env.HOME = peer.home;
  for (const key of ['VOXD_HOST', 'VOXD_PORT', 'VOXD_TOKEN']) delete process.env[key];
  if (!published) {
    process.env.VOXD_PORT = String(peer.port);
    process.env.VOXD_TOKEN = 'fixture-only';
  }
  return peer;
}

test('fresh scoped settings and independent activation; no overrides on the wire', async t => {
  const { repo, requests } = await local(t);
  const get = () => status('pi', 'one', repo);
  const result = await get();
  assert.equal(result.enabled, true);
  assert.equal(result.configured, false);
  assert.equal(result.notify, 'c');
  assert.equal(result.provider, 'studio');
  assert.equal(result.model, 'alto');
  assert.equal(result.voice, 'Fern');
  assert.deepEqual(result.provider_status, { name: 'studio', ready: true, reason: 'ok', detail: '' });
  assert.deepEqual(requests, [{ url: '/ws?token=fixture-only', type: 'session_view',
    id: requests[0].id, session: 'pi:one', repo },
  { url: '/ws?token=fixture-only', type: 'select_voice', id: requests[1].id, repo },
  { url: '/ws?token=fixture-only', type: 'provider_status', id: requests[2].id, provider: 'studio' }]);
  const personal = `${repo}/.punt-labs/local/vox`;
  mkdirSync(personal, { recursive: true });
  writeFileSync(`${personal}/disabled`, '');
  process.env.VOXD_TOKEN = 'rotated';
  assert.equal((await get()).enabled, false);
  assert.equal(requests[3].url, '/ws?token=rotated');
  assert.equal(requests.length, 4);
  unlinkSync(`${personal}/disabled`);
  symlinkSync(`${repo}/.punt-labs/vox/enabled`, `${personal}/disabled`);
  assert.equal((await get()).enabled, true);
  writeFileSync(`${repo}/.punt-labs/vox/opt-out`, '');
  assert.equal((await get()).enablement_status, 'opted_out');
  delete process.env.VOXD_PORT;
  const down = await get();
  assert.equal(down.enabled, false);
  assert.equal(down.speak, 'unknown');
  assert.ok(down.error);
});

test('unreadable settings warn without naming files; reflected tokens are never returned', async t => {
  const peer = await local(t);
  const reply = { type: 'session_view', configured: true, notify: 'n', speak: 'y',
    vibe: { mode: 'off' }, unreadable: '/private/path' };
  peer.reply = (socket, id) => socket.send(JSON.stringify({ ...reply, id }));
  const get = () => status('pi', 'one', peer.repo);
  const warning = await get();
  assert.ok(warning.warning);
  assert.equal(warning.settings_unreadable, true);
  assert.doesNotMatch(JSON.stringify(warning), /private/);
  reply.vibe.mood = 'fixture-only';
  const reflected = await get();
  assert.ok(reflected.error);
  assert.doesNotMatch(JSON.stringify(reflected), /fixture-only/);
});

test('non-local host blocks an otherwise valid explicit endpoint before connection', async t => {
  const { repo, server } = await local(t);
  let connections = 0;
  server.on('connection', () => connections++);
  process.env.VOXD_HOST = 'untrusted.invalid';
  const result = await status('opencode', 'two', repo);
  assert.equal(connections, 0);
  assert.equal(result.error, 'voxd_unavailable');
  delete process.env.VOXD_HOST;
  assert.equal((await status('opencode', 'two', repo)).notify, 'c');
  assert.equal(connections, 1);
});

test('missing context, partial endpoint and cancellation fail closed', async t => {
  const { repo, requests, port } = await local(t, true);
  for (const id of ['', undefined, '  ', 'x'.repeat(254)]) {
    assert.equal((await status('pi', id, repo)).error, 'session_unidentified');
  }
  assert.ok((await status('pi', 'ok', '.')).error);
  const get = signal => status('opencode', 'two', repo, signal);
  assert.ok((await get(AbortSignal.abort())).error);
  process.env.VOXD_PORT = String(port);
  assert.ok((await get()).error); // never mix an override with a published token
  assert.deepEqual(requests, []);
});

test('binary, oversized, rejected, corrupt, closed and silent peers never report success', async t => {
  const peer = await local(t);
  for (const reply of [s => s.send(Buffer.from('{}')), s => s.send('x'.repeat(65537)),
    (s, id) => s.send(JSON.stringify({ id, type: 'error', message: 'fixture-only' })),
    s => s.send('{'), s => s.close(), () => {}]) {
    peer.reply = reply;
    const result = await status('opencode', 'two', peer.repo);
    assert.ok(result.error);
    assert.equal(result.notify, 'unknown');
    assert.equal(result.enabled, true);
    assert.doesNotMatch(JSON.stringify(result), /fixture-only|ws:\/\//);
  }
  assert.equal(peer.requests.length, 6);
});

test('a moved session keeps its qualified ID at the Unicode limit and uses the new directory', async t => {
  const peer = await local(t);
  const nested = `${peer.repo}/nested`;
  mkdirSync(nested);
  symlinkSync(nested, `${peer.home}/alias`);
  const id = '🎙'.repeat(247);
  await status('opencode', id, peer.repo);
  await status('opencode', id, `${peer.home}/alias`);
  assert.deepEqual(peer.requests.map(req => [req.type, req.repo, req.session]),
    [peer.repo, nested].flatMap(cwd => [['session_view', cwd, `opencode:${id}`],
      ['select_voice', peer.repo, undefined], ['provider_status', undefined, undefined]]));
  assert.equal((await status('opencode', `${id}x`, nested)).error, 'session_unidentified');
  assert.equal(peer.requests.length, 6);
});

test('a live non-voxd listener matching the published PID, UID and port gets no connection', async t => {
  const peer = await local(t, true);
  let connections = 0;
  peer.server.on('connection', () => connections++);
  const result = await status('pi', 'one', peer.repo);
  assert.equal(connections, 0);
  assert.equal(result.error, 'voxd_unavailable');
});

test('directory timeout precedes daemon access', async t => {
  const peer = await local(t);
  const result = await status('opencode', 'one', () => new Promise(() => {}));
  assert.equal(result.error, 'directory_timeout');
  assert.equal(peer.requests.length, 0);
});

test('Pi warns on activation lookup failure even with valid settings', async t => {
  const peer = await local(t);
  symlinkSync('local', `${peer.repo}/.punt-labs/local`);
  let command;
  pi({ registerTool() {}, registerCommand(_, definition) { command = definition; } });
  const notices = [];
  await command.handler('', { cwd: peer.repo, sessionManager: { getSessionId: () => 'one' },
    ui: { notify: (text, level) => notices.push([JSON.parse(text), level]) } });
  const [[reading, level]] = notices;
  assert.equal(reading.notify, 'c');
  assert.equal(reading.enabled, 'unknown');
  assert.match(reading.warning, /activation/i);
  assert.equal(level, 'warning');
});

test('a stale publication never hands its token to a replacement listener', async t => {
  const peer = await local(t, true);
  let connections = 0;
  peer.server.on('connection', () => connections++);
  writeFileSync(`${peer.run}/serve.pid`, '2147483647');
  assert.ok((await status('pi', 'one', peer.repo)).error);
  assert.equal(connections, 0);
});

test('explicit loopback pairing cannot redirect or leak its token', async t => {
  const peer = await local(t);
  const redirect = createServer();
  redirect.on('upgrade', (_req, socket) => socket.end(
    `HTTP/1.1 302 Found\r\nLocation: ws://127.0.0.1:${peer.port}/ws\r\n\r\n`));
  redirect.listen(0, '127.0.0.1');
  await once(redirect, 'listening');
  t.after(() => redirect.close());
  process.env.VOXD_PORT = String(redirect.address().port);
  process.env.VOXD_TOKEN = 'fixture-only';
  const result = await status('pi', 'one', peer.repo);
  assert.ok(result.error);
  assert.doesNotMatch(JSON.stringify(result), /fixture-only/);
  assert.equal(peer.requests.length, 0);
  process.env.VOXD_PORT = String(peer.port);
  assert.equal((await status('pi', 'one', peer.repo)).notify, 'c');
});

test('in-flight cancellation closes the socket without a retry', async t => {
  const peer = await local(t);
  const controller = new AbortController();
  const closed = Promise.withResolvers();
  peer.reply = socket => {
    socket.once('close', closed.resolve);
    controller.abort();
  };
  const result = await status('pi', 'one', peer.repo, controller.signal);
  assert.equal(result.error, 'cancelled');
  await closed.promise;
  assert.equal(peer.requests.length, 1);
});

test('both bindings ignore forged caller, endpoint, directory and session input', async t => {
  const peer = await local(t);
  const input = { _caller: 'forged', directory: '/', sessionID: 'forged', host: 'invalid', port: 1, token: 'bad' };
  let tool;
  pi({ registerTool(definition) { tool = definition; }, registerCommand() {} });
  await tool.execute('reuse', input, undefined, undefined,
    { sessionManager: { getSessionId: () => 'actual' }, cwd: peer.repo });
  const lookups = [];
  await opencode.setup({ tool: { transform: edit => edit({ add(definition) { tool = definition; } }) },
    session: { async get({ sessionID }) {
      lookups.push(sessionID);
      return { id: sessionID, location: { directory: peer.repo } };
    } } });
  await tool.execute(input, { sessionID: 'actual' });
  const cancelled = await tool.execute(input, { sessionID: 'actual', signal: AbortSignal.abort() });
  assert.equal(JSON.parse(cancelled.content[0].text).error, 'cancelled');
  await tool.execute(input, { sessionID: '' });
  assert.deepEqual(lookups, ['actual']);
  assert.deepEqual(peer.requests.map(req => req.session), ['pi:actual', undefined, undefined, 'opencode:actual', undefined, undefined]);
  for (const request of peer.requests) {
    if (request.type === 'provider_status') assert.equal(request.provider, 'studio');
    else assert.equal(request.repo, peer.repo);
    assert.equal(request.url, '/ws?token=fixture-only');
  }
});
