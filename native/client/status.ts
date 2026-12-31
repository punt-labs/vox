import { randomBytes } from 'node:crypto';
import { realpath, stat } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import WebSocket from 'ws';
import { activation, unknownActivation } from './activation.ts';
import { endpoint } from './endpoint.ts';
import { decodeView, maximumBytes, Refusal } from './view.ts';

export const descriptor = {
  name: 'vox_status', description: 'Read Vox activation, notification, speech and vibe settings for this session.',
};
export const parameters = { type: 'object', properties: {}, additionalProperties: false } as const;
const unknownView = {
  configured: 'unknown', notify: 'unknown', speak: 'unknown', vibe_mode: 'unknown', vibe: null, vibe_tags: null,
};
const unavailable = { ...unknownActivation, ...unknownView };

class InvalidView extends Error {}

async function exchange(repo: string, session: string, signal: AbortSignal) {
  signal.throwIfAborted();
  const url = await endpoint(signal);
  signal.throwIfAborted();
  const id = randomBytes(6).toString('hex');
  const socket = new WebSocket(url, {
    agent: false, followRedirects: false, perMessageDeflate: false, maxPayload: maximumBytes,
  });
  return new Promise<ReturnType<typeof decodeView>>((resolve, reject) => {
    const fail = () => reject(Error('unavailable'));
    signal.addEventListener('abort', fail, { once: true });
    socket.on('error', fail);
    socket.once('close', () => {
      signal.removeEventListener('abort', fail);
      fail();
    });
    socket.once('open', () => {
      if (!signal.aborted) socket.send(JSON.stringify({ type: 'session_view', id, repo, session }));
    });
    socket.once('message', (data, binary) => {
      if (binary) return reject(new InvalidView());
      try {
        const view = decodeView(data.toString(), id);
        const token = new URL(url).searchParams.get('token')!;
        if ([view.vibe, view.vibe_tags].some(value => value?.includes(token))) return reject(new InvalidView());
        resolve(view);
      } catch (error) {
        reject(error instanceof Refusal ? error : new InvalidView());
      }
    });
  }).finally(() => socket.terminate());
}

// OpenCode needs an asynchronous session lookup. Run it inside the same
// deadline as the filesystem and socket, after identity validation.
type Directory = string | (() => Promise<string | undefined>);

async function read(source: Directory, session: string, signal: AbortSignal) {
  let repo: string;
  try {
    const directory = typeof source === 'function' ? await source() : source;
    signal.throwIfAborted();
    if (!directory || !isAbsolute(directory)) throw Error('not absolute');
    repo = await realpath(directory);
    if (!(await stat(repo)).isDirectory()) throw Error('not a directory');
  } catch {
    return { ...unavailable, error: 'directory_unidentified' };
  }
  const state = await activation(repo).catch(() => unknownActivation);
  try {
    const view = await exchange(repo, session, signal);
    return { ...state, ...view };
  } catch (error) {
    const reason = error instanceof Refusal ? 'voxd_rejected'
      : error instanceof InvalidView ? 'invalid_session_view' : 'voxd_unavailable';
    return { ...state, ...unknownView, error: reason };
  }
}

export async function status(host: 'pi' | 'opencode', id: unknown, directory: Directory, abort?: AbortSignal) {
  if (typeof id !== 'string' || !id.trim() || [...id].length + host.length + 1 > 256) {
    return { ...unavailable, error: 'session_unidentified' };
  }
  const deadline = AbortSignal.timeout(3000);
  const signal = abort ? AbortSignal.any([abort, deadline]) : deadline;
  // Also bound path resolution: a stalled filesystem must not hold a host turn.
  const stopped = () => ({ ...unavailable, error: abort?.aborted ? 'cancelled' : 'voxd_timeout' });
  if (signal.aborted) return stopped();
  const interrupt = Promise.withResolvers<ReturnType<typeof stopped>>();
  const stop = () => interrupt.resolve(stopped());
  signal.addEventListener('abort', stop, { once: true });
  try {
    return await Promise.race([read(directory, `${host}:${id}`, signal), interrupt.promise]);
  } finally {
    signal.removeEventListener('abort', stop);
  }
}
