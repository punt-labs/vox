import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { resolve } from 'node:path';
import test from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { status } from '../client/status.ts';

test('both origins require a current token and a live private voxd publisher', async t => {
  const root = resolve(import.meta.dirname, '../..');
  mkdirSync(`${root}/.tmp`, { recursive: true });
  const home = mkdtempSync(`${root}/.tmp/publication-`);
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const repo = `${home}/checkout`;
  mkdirSync(`${repo}/.git`, { recursive: true });
  process.env.HOME = home;
  for (const key of ['VOXD_HOST', 'VOXD_PORT', 'VOXD_TOKEN']) delete process.env[key];
  const reservation = createServer().listen(0, '127.0.0.1');
  await once(reservation, 'listening');
  const port = String(reservation.address().port);
  await new Promise(resolve => reservation.close(resolve));
  const daemon = spawn(`${root}/.venv/bin/voxd`, ['--host', '127.0.0.1', '--port', port], {
    cwd: repo, stdio: 'ignore', env: { HOME: home, TMPDIR: home, PATH: '/usr/bin:/bin',
      VOX_PCM_OUTPUT: 'silent', PUNT_TELEMETRY: 'off', VOX_TELEMETRY: 'off' },
  });
  const closed = once(daemon, 'close');
  const run = `${home}/.punt-labs/vox/run`;
  const origins = ['pi', 'opencode'];
  try {
    for (let i = 0; i < 160 && !existsSync(`${run}/serve.port`); i++) {
      assert.equal(daemon.exitCode, null);
      await delay(100);
    }
    assert.equal(readFileSync(`${run}/serve.pid`, 'utf8').trim(), String(daemon.pid));
    assert.equal(readFileSync(`${run}/serve.port`, 'utf8').trim(), port);
    for (const host of origins) {
      const result = await status(host, 'isolated', repo);
      assert.equal(result.error, undefined);
      assert.ok(['n', 'y', 'c'].includes(result.notify));
      assert.ok(['n', 'y'].includes(result.speak));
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
  } finally {
    daemon.kill();
    const force = setTimeout(() => daemon.kill('SIGKILL'), 12000);
    try { await closed; } finally { clearTimeout(force); }
  }
  for (const host of origins) {
    const result = await status(host, 'isolated', repo);
    assert.equal(result.error, 'voxd_unavailable');
    assert.equal(result.notify, 'unknown');
  }
});
