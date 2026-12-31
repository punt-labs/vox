import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { cpSync, mkdirSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { resolve } from 'node:path';
import test from 'node:test';
import { promisify } from 'node:util';
import { fixture } from './peer.mjs';

const native = resolve(import.meta.dirname, '..');
async function host(t) {
  const peer = await fixture(t);
  const { home, repo } = peer;
  const success = peer.reply;
  peer.reply = (socket, id) => {
    if (peer.requests.length === 1 || (peer.requests.length === 2 && peer.requests[0].session.startsWith('pi:'))) success(socket, id);
    else socket.send(JSON.stringify({ id, type: 'error', message: 'fixture-only' }));
  };
  const env = { HOME: home, PATH: '/usr/bin:/bin', TMPDIR: home, GIT_CEILING_DIRECTORIES: home,
    GIT_CONFIG_NOSYSTEM: '1', VOXD_PORT: String(peer.port), VOXD_TOKEN: 'fixture-only' };
  for (const key of ['CONFIG', 'CACHE', 'DATA', 'STATE', 'RUNTIME']) {
    const dir = `${home}/${key}`;
    mkdirSync(dir, { mode: 0o700 });
    env[`XDG_${key}_${key === 'RUNTIME' ? 'DIR' : 'HOME'}`] = dir;
  }
  const run = async (binary, args, extra, reads = []) => {
    // OpenCode --standalone also connects to its own dynamically assigned port.
    const outbound = binary === process.execPath ? peer.port : '*';
    for (const path of [home, binary, ...reads]) assert.match(path, /^\/[\w/.@ +_-]+$/);
    const profile = `(version 1)(allow default)(deny network*)
      (allow network-bind network-inbound (local ip "localhost:*"))
      (allow network-outbound (remote tcp "localhost:${outbound}"))
      (deny file-write*)(allow file-write* (subpath "${home}")(literal "/dev/null"))
      (deny file-read* (subpath "/Users"))(allow file-read-metadata (subpath "/Users"))
      (allow file-read* (subpath "${home}")(literal "${binary}")${reads.map(p => `(subpath "${p}")`).join('')})`;
    const { stdout } = await promisify(execFile)('/usr/bin/sandbox-exec', ['-p', profile, binary, ...args],
      { cwd: repo, env: { ...env, ...extra }, timeout: 18000, killSignal: 'SIGKILL' });
    return stdout.trim();
  };
  return { ...peer, run };
}

function check(peer, session, results) {
  assert.equal(peer.requests.length, results.length);
  for (const { id, ...fields } of peer.requests) {
    assert.match(id, /^[a-f0-9]{12}$/);
    assert.deepEqual(fields, { url: '/ws?token=fixture-only', repo: peer.repo, type: 'session_view', session });
  }
  assert.equal(results[0].notify, 'c');
  assert.equal(results[0].enabled, true);
  if (session.startsWith('pi:')) assert.deepEqual(results[1], results[0]);
  assert.equal(results.at(-1).error, 'voxd_error');
  assert.equal(results.at(-1).notify, 'unknown');
  assert.doesNotMatch(JSON.stringify(results), /fixture-only|forged/);
}

test('Pi 1.12.0 /vox:status without a turn and native tool with a daemon refusal', async t => {
  const peer = await host(t);
  const modules = process.env.PI_MODULES;
  const output = await peer.run(process.execPath, [`${native}/test/pi-session.mjs`],
    { PI_MODULES: modules, PI_CODING_AGENT_DIR: `${peer.home}/agent` }, [native, modules]);
  const { session, results } = JSON.parse(output);
  check(peer, `pi:${session}`, results);
});

function stream(response, delta) {
  response.writeHead(200, { 'Content-Type': 'text/event-stream' });
  for (const [part, finish_reason] of [[delta, null], [{}, delta.tool_calls ? 'tool_calls' : 'stop']]) {
    const chunk = { id: 'local', object: 'chat.completion.chunk', created: 1, model: 'test',
      choices: [{ index: 0, delta: part, finish_reason }] };
    response.write(`data: ${JSON.stringify(chunk)}\n\n`);
  }
  response.end('data: [DONE]\n\n');
}

test('OpenCode 2.6.7 native tool reaches the requesting session on success and refusal', async t => {
  const peer = await host(t);
  const results = [];
  const model = createServer(async (req, res) => {
    let body = '';
    for await (const bytes of req) body += bytes;
    const { messages, tools } = JSON.parse(body);
    const last = messages.at(-1);
    if (last.role === 'tool') results.push(last.content);
    if (results.length < 2 && tools?.some(tool => tool.function.name === 'vox_status')) {
      stream(res, { role: 'assistant', tool_calls: [{ index: 0, type: 'function', id: `call_${results.length}`,
        function: { name: 'vox_status', arguments: results.length ? '{}' : '{"_caller":"forged"}' } }] });
    } else stream(res, { role: 'assistant', content: 'done' });
  });
  model.listen(0, '127.0.0.1');
  await once(model, 'listening');
  t.after(() => model.close());
  const plugin = `${peer.home}/plugin`;
  for (const dir of ['client', 'opencode', 'node_modules/ws']) cpSync(`${native}/${dir}`, `${plugin}/${dir}`, { recursive: true });
  writeFileSync(`${plugin}/package.json`, JSON.stringify({ name: 'vox-fixture', version: '1.0.0', type: 'module',
    exports: { '.': './opencode/index.ts' } }));
  const config = { plugins: [plugin], model: 'probe/test', providers: { probe: { name: 'Probe',
    package: '@opencode/ai/providers/openai-compatible', env: ['PROBE_API_KEY'],
    settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1` }, models: { test: { name: 'Test' } } } } };
  writeFileSync(`${peer.repo}/opencode.json`, JSON.stringify(config));
  const run = args => peer.run(process.env.OC_BIN, args, { OPENCODE_DISABLE_MODELS_FETCH: '1',
    OPENCODE_DISABLE_AUTOUPDATE: '1', PROBE_API_KEY: 'dummy' });
  assert.equal(await run(['--version']), 'opencode v2.6.7');
  const output = await run(['run', '--standalone', '--format', 'json', '--title', 'Fixture', 'fixture']);
  assert.equal(results.length, 2);
  check(peer, `opencode:${JSON.parse(output.split('\n')[0]).sessionID}`, results.map(text => JSON.parse(text)));
});
