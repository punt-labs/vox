import assert from 'node:assert/strict';
import test from 'node:test';
import { decodeView } from '../client/view.ts';

test('surfaces a daemon error separately from an invalid reply without echoing the reason', () => {
  assert.throws(() => decodeView('{"type":"error","id":"abc","message":"sensitive"}', 'abc'),
    { message: 'voxd_error' });
});

const frame = { type: 'session_view', id: 'abc', configured: true, notify: 'c', speak: 'n',
  vibe: { mode: 'manual', mood: 'calm', tags: '[quiet]' } };

test('reports the matched session view, never infers activation from configured', () => {
  assert.deepEqual(decodeView(JSON.stringify(frame), 'abc'), {
    configured: true, notify: 'c', speak: 'n', vibe_mode: 'manual', vibe: 'calm', vibe_tags: '[quiet]',
  });
});

test('rejects malformed, unrelated and error frames instead of reporting defaults', () => {
  for (const patch of [{ id: 'other' }, { type: 'error' }, { configured: 1 }, { speak: 'c' },
    { notify: '' }, { vibe: { mode: 'manual', tags: [] } }, { vibe: { mode: 'oops' } },
    { unreadable: {} }, { repo_name: false }, { error: 'failure' }, { vibe: { mode: 'auto', mood: 'x'.repeat(65536) } }]) {
    assert.throws(() => decodeView(JSON.stringify({ ...frame, ...patch }), 'abc'));
  }
});
