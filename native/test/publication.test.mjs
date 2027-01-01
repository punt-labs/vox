import assert from 'node:assert/strict';
import { ChildProcess, spawn } from 'node:child_process';
import { once } from 'node:events';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import fs from 'node:fs/promises';
import http from 'node:http';
import { syncBuiltinESMExports } from 'node:module';
import { createServer, Socket } from 'node:net';
import { resolve } from 'node:path';
import test from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { status } from '../client/status.ts';

const consolePath = resolve(import.meta.dirname, '../../.venv/bin/voxd');
const origins = ['pi', 'opencode'];

function workspace(t) {
  // Never follow TMPDIR into a real workspace: config discovery crosses .git.
  const base = process.platform === 'darwin' ? '/private/tmp' : '/tmp';
  const root = mkdtempSync(`${base}/vox-publication-`);
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const ancestor = `${root}/synthetic`;
  mkdirSync(`${ancestor}/.punt-labs/vox`, { recursive: true });
  writeFileSync(`${ancestor}/.punt-labs/vox/vox.md`, '---\nnotify: c\nspeak: y\n---\n');
  const home = `${root}/home`;
  const repo = `${home}/checkout`;
  const nested = `${ancestor}/nested`;
  for (const dir of [repo, nested]) mkdirSync(`${dir}/.git`, { recursive: true });
  process.env.HOME = home;
  for (const key of ['VOXD_HOST', 'VOXD_PORT', 'VOXD_TOKEN']) delete process.env[key];
  return { home, repo, nested, run: `${home}/.punt-labs/vox/run` };
}

async function start({ home, repo, run }, requestedPort = 0) {
  const reservation = createServer().listen(requestedPort, '127.0.0.1');
  await once(reservation, 'listening');
  const port = reservation.address().port;
  await new Promise(resolve => reservation.close(resolve));
  const profile = `(version 1)(allow default)(deny network*)
    (allow network-bind network-inbound (local ip "localhost:${port}"))`;
  const [program, ...args] = process.platform === 'darwin'
    ? ['/usr/bin/sandbox-exec', '-p', profile, consolePath] : [consolePath];
  const daemon = spawn(program, [...args, '--host', '127.0.0.1', '--port', String(port)], {
    cwd: repo, stdio: 'ignore', env: { HOME: home, TMPDIR: home, PATH: home,
      AWS_EC2_METADATA_DISABLED: 'true',
      VOX_PCM_OUTPUT: 'silent', PUNT_TELEMETRY: 'off', VOX_TELEMETRY: 'off' },
  });
  const closed = once(daemon, 'close');
  async function stop(signal = 'SIGTERM') {
    daemon.kill(signal);
    const force = setTimeout(() => daemon.kill('SIGKILL'), 12000);
    try { await closed; } finally { clearTimeout(force); }
  }
  try {
    for (let i = 0; i < 160 && !existsSync(`${run}/serve.port`); i++) {
      assert.equal(daemon.exitCode, null);
      await delay(100);
    }
    assert.equal(readFileSync(`${run}/serve.pid`, 'utf8').trim(), String(daemon.pid));
    assert.equal(readFileSync(`${run}/serve.port`, 'utf8').trim(), String(port));
    return { pid: daemon.pid, port, stop, signal: name => daemon.kill(name) };
  } catch (error) {
    await stop();
    throw error;
  }
}

test('both origins require a current token and rediscover a restarted private voxd', async t => {
  const space = workspace(t);
  const { repo, nested, run } = space;
  const first = await start(space);
  try {
    const dial = t.mock.method(Socket.prototype, 'connect');
    const inherited = await status('pi', 'control', nested);
    assert.equal(dial.mock.callCount(), 1);
    dial.mock.restore();
    assert.equal(inherited.configured, true);
    assert.equal(inherited.notify, 'c');
    assert.equal(inherited.enabled, false);
    for (const host of origins) {
      const result = await status(host, 'isolated', repo);
      assert.equal(result.error, undefined);
      assert.equal(result.configured, false);
      assert.equal(result.settings_unreadable, undefined);
      assert.equal(result.warning, undefined);
      assert.ok(['n', 'y', 'c'].includes(result.notify));
      assert.ok(['n', 'y'].includes(result.speak));
    }
    if (process.platform === 'darwin') {
      const enabled = `${space.home}/active`;
      mkdirSync(`${enabled}/.git`, { recursive: true });
      mkdirSync(`${enabled}/.punt-labs/vox`, { recursive: true });
      writeFileSync(`${enabled}/.punt-labs/vox/enabled`, '');
      for (const host of origins) {
        const result = await status(host, 'isolated', enabled);
        assert.equal(result.error, undefined);
        assert.equal(result.provider_status.reason, 'unconfigured');
        assert.equal(result.provider, null);
      }
    }
    renameSync(`${run}/serve.token`, `${run}/withheld`);
    for (const host of origins) {
      const result = await status(host, 'isolated', repo);
      assert.equal(result.error, 'voxd_unavailable');
      assert.equal(result.notify, 'unknown');
      assert.equal(result.speak, 'unknown');
    }
    renameSync(`${run}/withheld`, `${run}/serve.token`);
    assert.equal((await status('pi', 'isolated', repo)).error, undefined);
  } finally { await first.stop(); }
  for (const host of origins) {
    const result = await status(host, 'isolated', repo);
    assert.equal(result.error, 'voxd_unavailable');
    assert.equal(result.notify, 'unknown');
  }
  const second = await start(space, first.port);
  try {
    assert.notEqual(second.pid, first.pid);
    for (const host of origins) assert.equal((await status(host, 'isolated', repo)).configured, false);
  } finally { await second.stop(); }
});

for (const outcome of ['resume', 'cancelled', 'voxd_timeout']) {
  test(`accept pending: ${outcome} on one connection`, async t => {
    const space = workspace(t);
    const daemon = await start(space);
    const controller = new AbortController();
    let timer, bytesBeforeResume;
    try {
      assert.equal((await status('pi', 'baseline', space.repo)).configured, false);
      assert.ok(daemon.signal('SIGSTOP'));
      await delay(50);
      const connect = Socket.prototype.connect;
      const dial = t.mock.method(Socket.prototype, 'connect', function (...args) {
        this.once('connect', () => {
          timer = setTimeout(() => {
            bytesBeforeResume = this.bytesWritten;
            if (outcome === 'resume') daemon.signal('SIGCONT');
            if (outcome === 'cancelled') controller.abort();
          }, 550);
        });
        return connect.apply(this, args);
      });
      const result = await status('pi', 'pending', space.repo, controller.signal);
      assert.equal(dial.mock.callCount(), 1);
      const peer = dial.mock.calls[0].this;
      assert.equal(peer.destroyed, true);
      if (outcome === 'resume') {
        assert.equal(result.configured, false);
        assert.equal(result.error, undefined);
        assert.equal(bytesBeforeResume, 0);
      } else {
        assert.equal(peer.bytesWritten, 0);
        assert.equal(result.error, outcome);
        assert.equal(result.notify, 'unknown');
      }
    } finally {
      clearTimeout(timer);
      daemon.signal('SIGCONT');
      await daemon.stop();
    }
  });
}

// Pause at the token read without faking ps, lsof, or the publisher's identity.
function interceptToken(t, run, beforeOpen) {
  const open = fs.open;
  const hook = t.mock.method(fs, 'open', async (path, ...args) => {
    if (path === `${run}/serve.token`) await beforeOpen();
    return open(path, ...args);
  });
  syncBuiltinESMExports();
  t.after(() => { hook.mock.restore(); syncBuiltinESMExports(); });
}

const lsof = process.platform === 'darwin' ? '/usr/sbin/lsof' : '/usr/bin/lsof';
// Exercise execFile's own timer and stream limits, not fabricated errors.
const commands = new Map([
  ['slow', 'setTimeout(() => {}, 5000)'],
  ['oversized stdout', "process.stdout.write('x'.repeat(4097))"],
  ['oversized stderr', "process.stderr.write('x'.repeat(4097))"],
]);
for (const utility of ['/bin/ps', lsof]) {
  for (const failure of ['missing', 'non-executable', 'synchronous EPERM', ...commands.keys()]) {
    test(`${failure} ${utility} retains activation without reading or sending credentials`, async t => {
      const space = workspace(t);
      mkdirSync(`${space.repo}/.punt-labs/vox`, { recursive: true });
      writeFileSync(`${space.repo}/.punt-labs/vox/enabled`, '');
      const substitute = `${space.home}/${failure}`;
      if (failure === 'non-executable') writeFileSync(substitute, '', { mode: 0o600 });
      const daemon = await start(space);
      try {
        let reads = 0;
        interceptToken(t, space.run, () => { reads++; });
        const dial = t.mock.method(Socket.prototype, 'connect');
        const original = ChildProcess.prototype.spawn;
        const attempts = [];
        t.mock.method(ChildProcess.prototype, 'spawn', function (options) {
          if (options.file !== utility) return original.call(this, options);
          attempts.push(options.args);
          if (failure === 'synchronous EPERM') {
            throw Object.assign(Error('spawn EPERM'), { code: 'EPERM', errno: -1, syscall: 'spawn' });
          }
          const script = commands.get(failure);
          if (script) {
            return original.call(this, { ...options, file: process.execPath, args: [process.execPath, '-e', script] });
          }
          return original.call(this, { ...options, file: substitute });
        });
        const result = await status('pi', 'verification', space.repo);
        assert.equal(attempts.length, 1);
        assert.equal(reads, 0);
        assert.equal(dial.mock.callCount(), utility === lsof ? 1 : 0);
        for (const { this: peer } of dial.mock.calls) {
          assert.equal(peer.destroyed, true);
          assert.equal(peer.bytesWritten, 0);
        }
        assert.equal(result.enabled, true);
        assert.equal(result.enablement_status, 'enabled_project');
        assert.equal(result.notify, 'unknown');
        assert.equal(result.error, 'voxd_unverified');
        if (utility === lsof) assert.ok(attempts[0].includes('-w'));
      } finally { await daemon.stop(); }
    });
  }
}

test('replacement at token read receives neither a new connection nor upgrade bytes', async t => {
  const space = workspace(t);
  const daemon = await start(space);
  let accepts = 0, bytes = 0;
  const replacement = createServer(socket => {
    accepts++;
    socket.on('data', data => { bytes += data.length; socket.end(); });
  });
  let swapped = false;
  interceptToken(t, space.run, async () => {
    await daemon.stop('SIGKILL');
    replacement.listen(daemon.port, '127.0.0.1');
    await once(replacement, 'listening');
    writeFileSync(`${space.run}/serve.token`, 'synthetic-only', { mode: 0o600 });
    swapped = true;
  });
  const dial = t.mock.method(Socket.prototype, 'connect');
  try {
    const result = await status('pi', 'swap', space.repo);
    assert.equal(swapped, true);
    assert.equal(result.error, 'voxd_unavailable');
    assert.equal(bytes, 0);
    assert.equal(accepts, 0);
    assert.equal(dial.mock.callCount(), 1);
  } finally {
    replacement.close();
    if (!swapped) await daemon.stop();
  }
});

test('an unrelated accepted socket cannot stand in for the published connection', async t => {
  const space = workspace(t);
  const daemon = await start(space);
  let accepts = 0, bytes = 0;
  writeFileSync(`${space.run}/serve.token`, 'synthetic-only');
  const other = createServer(socket => {
    accepts++;
    socket.on('data', data => { bytes += data.length; socket.end(); });
  }).listen(0, '127.0.0.1');
  await once(other, 'listening');
  const decoy = new Socket().connect(daemon.port, '127.0.0.1');
  await once(decoy, 'connect');
  const connect = Socket.prototype.connect;
  const dial = t.mock.method(Socket.prototype, 'connect', function () {
    return connect.call(this, other.address().port, '127.0.0.1');
  });
  try {
    const result = await status('pi', 'substitution', space.repo);
    assert.equal(result.error, 'voxd_unavailable');
    assert.equal(accepts, 1);
    assert.equal(bytes, 0);
    assert.equal(dial.mock.callCount(), 1);
  } finally {
    decoy.destroy();
    other.close();
    await daemon.stop();
  }
});

test('HTTP cannot substitute a different socket for the verified upgrade', async t => {
  const space = workspace(t);
  const daemon = await start(space);
  let bytes = 0;
  const other = createServer(socket => {
    socket.on('data', data => { bytes += data.length; socket.end(); });
  }).listen(0, '127.0.0.1');
  try {
    await once(other, 'listening');
    writeFileSync(`${space.run}/serve.token`, 'synthetic-only');
    const substitute = new Socket().connect(other.address().port, '127.0.0.1');
    await once(substitute, 'connect');
    const request = http.request;
    const upgrade = t.mock.method(http, 'request', options => request({ ...options, createConnection: () => substitute }));
    const result = await status('pi', 'upgrade', space.repo);
    assert.equal(upgrade.mock.callCount(), 1);
    assert.equal(result.error, 'voxd_unavailable');
    assert.equal(substitute.destroyed, true);
    assert.equal(bytes, 0);
  } finally {
    other.close();
    await daemon.stop();
  }
});

test('abort and deadline destroy the unauthenticated socket even during a stalled token read', async t => {
  const space = workspace(t);
  const daemon = await start(space);
  const dial = t.mock.method(Socket.prototype, 'connect');
  let controller;
  const release = Promise.withResolvers();
  let reads = 0;
  interceptToken(t, space.run, () => {
    reads++;
    controller?.abort();
    return release.promise;
  });
  try {
    for (const reason of ['cancelled', 'voxd_timeout']) {
      controller = reason === 'cancelled' ? new AbortController() : undefined;
      const result = await status('pi', 'bounded', space.repo, controller?.signal);
      assert.equal(result.error, reason);
      assert.equal(dial.mock.callCount(), reads);
      assert.equal(dial.mock.calls.at(-1).this.destroyed, true);
    }
    assert.equal(reads, 2);
  } finally {
    release.resolve();
    await daemon.stop();
  }
});
