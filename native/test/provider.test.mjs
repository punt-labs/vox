import assert from 'node:assert/strict';
import { symlinkSync, writeFileSync } from 'node:fs';
import test from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';
import { status } from '../client/status.ts';
import { maximumBytes, reflectsToken } from '../client/view.ts';
import { fixture } from './peer.mjs';

const choice = { type: 'voice_selection', result: 'ok', reselected: false, message: 'fixture-only',
  provider: 'studio', model: '', voice: 'Fern' };
const row = { name: 'studio', ready: false, reason: 'no_credentials', detail: 'fixture-only' };
const health = { type: 'provider_status', preferred: null, providers: [row] };

async function scenario(t) {
  const peer = await fixture(t);
  process.env.HOME = peer.home;
  delete process.env.VOXD_HOST;
  process.env.VOXD_PORT = String(peer.port);
  process.env.VOXD_TOKEN = 'fixture-only';
  const frames = { session_view: { type: 'session_view', configured: true, notify: 'y', speak: 'n',
    vibe: { mode: 'manual', mood: 'calm' }, unreadable: 'fixture-only' },
    select_voice: choice, provider_status: health };
  peer.reply = (socket, id, type) => socket.send(JSON.stringify({ id, ...frames[type] }));
  const get = async (signal, cwd = peer.repo) => {
    const result = await status('pi', 'session', cwd, signal);
    assert.doesNotMatch(JSON.stringify(result), /fixture-only|ws:\/\//);
    assert.equal(result.configured, true);
    assert.equal(result.notify, 'y');
    assert.equal(result.speak, 'n');
    assert.equal(result.vibe, 'calm');
    assert.equal(result.settings_unreadable, true);
    assert.match(result.warning, /unreadable/);
    return result;
  };
  return { peer, frames, get };
}

test('held provider without a model retains the daemon verdict, never the diagnostic text', async t => {
  const { frames, get } = await scenario(t);
  for (const reason of ['no_credentials', 'unknown_provider']) {
    frames.provider_status = { ...health, providers: [{ ...row, reason }] };
    const result = await get();
    assert.equal(result.model, '');
    assert.equal(result.provider_status.reason, reason);
    assert.equal(result.provider_status.ready, false);
    assert.equal(result.error, undefined);
  }
});

test('say default speaker is an empty string, not an absent choice', async t => {
  const { frames, get } = await scenario(t);
  frames.select_voice = { ...choice, provider: 'say', voice: '' };
  frames.provider_status = { ...health, providers: [{ ...row, name: 'say', ready: true, reason: 'ok' }] };
  const result = await get();
  assert.deepEqual([result.provider, result.model, result.voice], ['say', '', '']);
  assert.equal(result.provider_status.ready, true);
  assert.equal(result.error, undefined);
});

for (const code of ['ok', 'reselected', 'noCredentials', 'emptyRoster', 'unknownModel', 'unknownVoice']) {
  test(`${code}: selection verdict survives independent readiness and transport errors`, async t => {
    const { frames, get } = await scenario(t);
    frames.select_voice = { ...choice, result: code, reselected: code === 'reselected' };
    const refusal = ['ok', 'reselected'].includes(code) ? undefined : code;
    for (const reason of ['ok', 'no_credentials', 'voxd_unavailable']) {
      frames.provider_status = reason === 'voxd_unavailable' ? { type: 'error', message: 'fixture-only' }
        : { ...health, providers: [{ ...row, ready: reason === 'ok', reason }] };
      const result = await get();
      assert.equal(result.selection_error, refusal);
      assert.deepEqual([result.provider, result.model, result.voice], ['studio', '', 'Fern']);
      assert.equal(result.provider_status.reason, reason);
      assert.equal(result.provider_status.ready, reason === 'ok');
      assert.equal(result.error, reason === 'voxd_unavailable' ? 'voxd_error' : undefined);
    }
  });
}

test('nothingUsable has no triple or readiness request', async t => {
  const { frames, get, peer } = await scenario(t);
  frames.select_voice = { type: 'voice_selection', result: 'nothingUsable', reselected: false, message: 'fixture-only' };
  const result = await get();
  assert.deepEqual([result.provider, result.model, result.voice], [null, null, null]);
  assert.equal(result.provider_status.reason, 'unconfigured');
  assert.equal(result.error, undefined);
  assert.deepEqual(peer.requests.map(r => r.type), ['session_view', 'select_voice']);
});

test('raw and encoded token reflections in vibe stop before selection', async t => {
  const { frames, peer } = await scenario(t);
  process.env.VOXD_TOKEN = 'fixture+only';
  for (const key of ['mood', 'tags']) {
    for (const value of ['fixture+only', 'fixture%2Bonly']) {
      frames.session_view.vibe = { mode: 'manual', [key]: `prefix-${value}` };
      const result = await status('pi', 'session', peer.repo);
      assert.equal(result.error, 'invalid_session_view');
      assert.doesNotMatch(JSON.stringify(result), /fixture/);
      assert.deepEqual(peer.requests.splice(0).map(r => r.type), ['session_view']);
    }
  }
});

for (const [field, token, reflection] of [
  ['provider', 'ab+only', '%ab%2Bonly'],
  ['provider', 'ab+only', '%ab%2bo%6Ely'],
  ['voice', 'fixture+only', '%0fi%78ture%2bonly'],
  ['tags', 'Ab🌱', '%Ab%f0%9F%8C%b1'],
  ['mood', 'a+', '%0a%2b'],
  ['voice', 'fixture+only', 'fixture%2bonly'],
  ['provider', 'fixture+only', 'fi%78ture%2bonly'],
  ['model', "fixture'only", 'fixture%27only'],
  ['voice', 'fixture🌱é', '%zz%FF fixture%f0%9F%8c%b1é %'],
  ['mood', 'fixture+only', '100% fixture%2bonly%Q'],
  ['tags', 'fixture-only', 'fixture%2d%6fnly'],
  ['voice', 'fixture%41', 'fixture%41'],
]) {
  test(`${field}: reject ${reflection} without forwarding or losing prior reads`, async t => {
    const { frames, peer, get } = await scenario(t);
    process.env.VOXD_TOKEN = token;
    const value = `prefix-${reflection}-suffix`;
    if (field === 'mood' || field === 'tags') {
      frames.session_view.vibe[field] = value;
      const result = await status('pi', 'session', peer.repo);
      assert.equal(result.error, 'invalid_session_view');
      assert.doesNotMatch(JSON.stringify(result), /fixture|prefix/);
      assert.deepEqual(peer.requests.map(r => r.type), ['session_view']);
    } else {
      frames.select_voice = { ...choice, [field]: value };
      const result = await get();
      assert.deepEqual(peer.requests.map(r => r.type), ['session_view', 'select_voice']);
      assert.equal(result.error, 'invalid_provider_reply');
      assert.deepEqual([result.provider, result.model, result.voice], [null, null, null]);
      assert.equal(result.provider_status.reason, 'voxd_unavailable');
      assert.doesNotMatch(JSON.stringify(result), /fixture|prefix/);
    }
  });
}

test('ordinary percent text stays literal and escapes are not decoded twice', async t => {
  const { frames, get } = await scenario(t);
  const voice = '50% warm %ff %zz %41 %';
  const tags = 'fixture%252donly';
  frames.select_voice = { ...choice, voice };
  frames.session_view.vibe.tags = tags;
  const result = await get();
  assert.equal(result.voice, voice);
  assert.equal(result.vibe_tags, tags);
  assert.equal(result.provider_status.reason, 'no_credentials');
});

test('benign adjacent percent text stays literal and matching stops at field boundaries', async t => {
  const { frames, get } = await scenario(t);
  process.env.VOXD_TOKEN = 'ab+only';
  const model = '%ab%2bo';
  const voice = 'nly%ab%252Bonly%AB%2bonly';
  frames.select_voice = { ...choice, model, voice };
  const result = await get();
  assert.deepEqual([result.model, result.voice], [model, voice]);
  assert.equal(result.provider_status.reason, 'no_credentials');
});

test('frame-sized overlapping candidates distinguish a late match from a near miss', () => {
  const token = '41' + 'A'.repeat(8192) + '+';
  const field = 'x' + '%41'.repeat((maximumBytes - 4) / 3);
  assert.equal(reflectsToken(field + '%2a', token), false);
  assert.equal(reflectsToken(field + '%2b', token), true);
});

test('invalid selection cannot dispatch readiness or expose a partial triple', async t => {
  const { peer, frames, get } = await scenario(t);
  for (const patch of [{ id: 'stale' }, { type: 'select_voice' }, { result: 'unknown' },
    { result: 'nothingUsable' }, { message: null }, { reselected: 1 }, { provider: ' ' },
    { model: null }, { voice: 7 }, { voice: ' ' }, { voice: '' }, { extra: true }, { voice: 'fixture-only' },
    { provider: 'fixture-only' }, { model: 'prefix-fixture-only' }]) {
    frames.select_voice = { ...choice, ...patch };
    const result = await get();
    assert.equal(result.error, 'invalid_provider_reply');
    assert.equal(result.provider_status.reason, 'voxd_unavailable');
    assert.deepEqual([result.provider, result.model, result.voice], [null, null, null]);
    assert.deepEqual(peer.requests.splice(0).map(r => r.type), ['session_view', 'select_voice']);
  }
});

test('encoded authentication from the upgrade path cannot become a choice or a follow-up request', async t => {
  const { peer, frames, get } = await scenario(t);
  process.env.VOXD_TOKEN = 'fixture+only';
  frames.select_voice = { ...choice, provider: 'fixture%2Bonly' };
  const result = await get();
  assert.equal(result.provider, null);
  assert.doesNotMatch(JSON.stringify(result), /fixture/);
  assert.deepEqual(peer.requests.map(r => r.type), ['session_view', 'select_voice']);
});

test('invalid readiness retains the choice but cannot report another provider or false success', async t => {
  const { peer, frames, get } = await scenario(t);
  for (const patch of [{ id: 'stale' }, { type: 'error' }, { preferred: 1 }, { providers: [] },
    { providers: [row, row] }, { providers: [null] }, ...[{ name: 'other' }, { ready: true },
      { ready: 0 }, { detail: false }, { reason: 'ok' }, { reason: 'invented' }, { extra: true }]
      .map(change => ({ providers: [{ ...row, ...change }] }))]) {
    frames.provider_status = { ...health, ...patch };
    const result = await get();
    assert.equal(result.error, 'invalid_provider_reply');
    assert.equal(result.provider, 'studio');
    assert.equal(result.voice, 'Fern');
    assert.equal(result.provider_status.reason, 'voxd_unavailable');
    assert.equal(result.provider_status.ready, false);
    assert.deepEqual(peer.requests.splice(0).map(r => r.type), ['session_view', 'select_voice', 'provider_status']);
  }
});

test('unknown activation, no repository and opt-out never trigger selection', async t => {
  const { peer, get } = await scenario(t);
  assert.equal((await get(undefined, peer.home)).enablement_status, 'no_repo');
  symlinkSync('local', `${peer.repo}/.punt-labs/local`);
  assert.equal((await get()).enabled, 'unknown');
  writeFileSync(`${peer.repo}/.punt-labs/vox/opt-out`, '');
  assert.equal((await get()).provider_status, null);
  assert.deepEqual(peer.requests.map(r => r.type), Array(3).fill('session_view'));
});

for (const outcome of ['cancelled', 'voxd_timeout', 'voxd_unavailable']) {
  test(`${outcome} during readiness preserves settings and choice without replay`, async t => {
    const { peer, get } = await scenario(t);
    const controller = new AbortController();
    const reply = peer.reply;
    peer.reply = (socket, id, type) => {
      if (type !== 'provider_status') return reply(socket, id, type);
      if (outcome === 'cancelled') controller.abort();
      if (outcome === 'voxd_unavailable') socket.terminate();
    };
    const start = performance.now();
    const result = await get(controller.signal, async () => {
      if (outcome === 'voxd_timeout') await delay(1500);
      return peer.repo;
    });
    assert.equal(result.error, outcome);
    assert.equal(result.voice, 'Fern');
    assert.equal(result.provider_status.reason, 'voxd_unavailable');
    assert.equal(peer.requests.length, 3);
    if (outcome === 'voxd_timeout') assert.ok(performance.now() - start < 4200);
  });
}
