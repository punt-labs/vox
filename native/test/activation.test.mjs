import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import test from 'node:test';
import { activation } from '../client/activation.ts';
import { fixture } from './peer.mjs';

test('all marker combinations match the authoritative Vox resolver from a nested directory', async t => {
  const { home } = await fixture(t);
  const markers = ['vox/opt-out', 'local/vox/disabled', 'vox/enabled', 'local/vox/enabled'];
  const directories = [];
  for (let mask = 0; mask < 16; mask++) {
    const root = `${home}/case-${mask}`;
    for (const dir of ['.git', 'nested', '.punt-labs/vox', '.punt-labs/local/vox']) {
      mkdirSync(`${root}/${dir}`, { recursive: true });
    }
    markers.forEach((marker, bit) => {
      if (mask & (1 << bit)) writeFileSync(`${root}/.punt-labs/${marker}`, '');
    });
    directories.push(`${root}/nested`);
  }
  const plain = `${home}/plain`;
  mkdirSync(`${plain}/.git`, { recursive: true });
  writeFileSync(`${plain}/.punt-labs`, '');
  directories.push(plain);
  const python = resolve(import.meta.dirname, '../../.venv/bin/python');
  const expected = execFileSync(python, ['-IB', '-c', `
import json, sys
from pathlib import Path
from punt_vox.core.enablement_state import EnablementState
states = (EnablementState.resolve_cwd(Path(p)) for p in sys.argv[1:])
print(json.dumps([dict(enabled=s.on, enablement_status=s.status) for s in states]))
`, ...directories], { cwd: home, env: { HOME: home, PATH: '/usr/bin:/bin' } });
  assert.deepEqual(await Promise.all(directories.map(activation)), JSON.parse(expected));
});
