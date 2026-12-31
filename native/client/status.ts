import { randomBytes } from 'node:crypto';
import { realpath, stat } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import WebSocket from 'ws';
import { activation, unknownActivation } from './activation.ts';
import { endpoint, VerificationToolUnavailable } from './endpoint.ts';
import { decodeView, maximumBytes, DaemonError } from './view.ts';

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
  const id = randomBytes(6).toString('hex');
  const { port, token, peer } = await endpoint(signal);
  const url = `ws://127.0.0.1:${port}/ws`;
  const options = { followRedirects: false, perMessageDeflate: false, maxPayload: maximumBytes };
  let socket: WebSocket;
  try {
    signal.throwIfAborted();
    const query = `?token=${encodeURIComponent(token)}`;
    socket = peer ? new WebSocket(url, {
      ...options,
      // agent:false creates a new Agent, which would ignore createConnection.
      createConnection: () => peer,
      finishRequest(request) {
        // Keep the credential out of the URL until HTTP confirms socket identity.
        request.once('socket', actual => {
          if (actual !== peer || peer.destroyed || signal.aborted) return request.destroy(Error('unverified peer'));
          request.path += query;
          request.end();
        });
      },
    }) : new WebSocket(url + query, { ...options, agent: false });
  } catch (error) {
    peer?.destroy();
    throw error;
  }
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
        if ([view.vibe, view.vibe_tags].some(value => value?.includes(token))) return reject(new InvalidView());
        resolve(view);
      } catch (error) {
        reject(error instanceof DaemonError ? error : new InvalidView());
      }
    });
  }).finally(() => {
    socket.terminate();
    peer?.destroy();
  });
}

// OpenCode needs an asynchronous session lookup. Run it inside the same
// deadline as the filesystem and socket, after identity validation.
type Directory = string | (() => Promise<string | undefined>);

async function canonical(source: Directory, signal: AbortSignal) {
  const directory = typeof source === 'function' ? await source() : source;
  signal.throwIfAborted();
  if (!directory || !isAbsolute(directory)) throw Error('not absolute');
  const repo = await realpath(directory);
  if (!(await stat(repo)).isDirectory()) throw Error('not a directory');
  return repo;
}

export async function status(host: 'pi' | 'opencode', id: unknown, directory: Directory, abort?: AbortSignal) {
  if (typeof id !== 'string' || !id.trim() || [...id].length + host.length + 1 > 256) {
    return { ...unavailable, error: 'session_unidentified' };
  }
  if (abort?.aborted) return { ...unavailable, error: 'cancelled' };
  const deadline = new AbortController();
  const timer = setTimeout(() => deadline.abort(), 3000);
  const signal = abort ? AbortSignal.any([abort, deadline.signal]) : deadline.signal;
  const interrupt = Promise.withResolvers<never>();
  const stop = () => interrupt.reject(Error('interrupted'));
  signal.addEventListener('abort', stop, { once: true });
  let phase = 'directory';
  let state: Awaited<ReturnType<typeof activation>> & { warning?: string } = unknownActivation;
  try {
    const repo = await Promise.race([canonical(directory, signal), interrupt.promise]);
    phase = 'activation';
    state = await Promise.race([activation(repo).catch(() => ({
      ...unknownActivation, warning: 'Activation lookup failed.',
    })), interrupt.promise]);
    phase = 'voxd';
    const view = await Promise.race([exchange(repo, `${host}:${id}`, signal), interrupt.promise]);
    const warning = [state.warning, view.warning].filter(Boolean).join(' ');
    return { ...state, ...view, ...(warning ? { warning } : {}) };
  } catch (error) {
    const reason = abort?.aborted ? 'cancelled' : signal.aborted ? `${phase}_timeout`
      : phase === 'directory' ? 'directory_unidentified'
      : error instanceof VerificationToolUnavailable ? 'voxd_unverified'
      : error instanceof DaemonError ? 'voxd_error'
      : error instanceof InvalidView ? 'invalid_session_view' : 'voxd_unavailable';
    return { ...state, ...unknownView, error: reason };
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', stop);
  }
}
