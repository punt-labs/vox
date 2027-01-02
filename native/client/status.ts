import { randomBytes } from 'node:crypto';
import { realpath, stat } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import WebSocket from 'ws';
import { scope, unknownActivation } from './activation.ts';
import { noChoice, readiness, selection } from './provider.ts';
import { endpoint, VerificationToolUnavailable } from './endpoint.ts';
import { decodeView, maximumBytes, DaemonError, reflectsToken } from './view.ts';

export const descriptor = {
  name: 'vox_status', description: 'Read Vox activation, notification, speech and vibe settings, held voice and provider readiness.',
};
export const parameters = { type: 'object', properties: {}, additionalProperties: false } as const;
const unknownView = {
  configured: 'unknown', notify: 'unknown', speak: 'unknown', vibe_mode: 'unknown', vibe: null, vibe_tags: null,
};
const skipped = { ...noChoice, provider_status: null };
const unavailable = { ...unknownActivation, ...unknownView, ...skipped };

type Progress = {
  view?: ReturnType<typeof decodeView>;
  choice?: NonNullable<ReturnType<typeof selection>>;
};

class InvalidReply extends Error {}

async function connect(signal: AbortSignal) {
  signal.throwIfAborted();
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
  return { socket, peer, token };
}

// A completed read survives failure of the next one, including deadline expiry.
async function exchange(cwd: string, session: string, root: string | undefined, progress: Progress, signal: AbortSignal) {
  const { socket, peer, token } = await connect(signal);
  return new Promise<ReturnType<typeof readiness> | null>((resolve, reject) => {
    let id: string;
    function send(fields: Record<string, string>) {
      if (signal.aborted) return;
      id = randomBytes(6).toString('hex');
      socket.send(JSON.stringify({ ...fields, id }));
    }
    const fail = () => reject(Error('unavailable'));
    signal.addEventListener('abort', fail, { once: true });
    socket.on('error', fail);
    socket.once('close', () => {
      signal.removeEventListener('abort', fail);
      fail();
    });
    if (signal.aborted) return fail();
    socket.once('open', () => send({ type: 'session_view', repo: cwd, session }));
    function receive(data: WebSocket.RawData, binary: boolean) {
      if (signal.aborted) return;
      if (binary) return reject(new InvalidReply());
      try {
        const text = data.toString();
        if (!progress.view) {
          const view = decodeView(text, id);
          if ([view.vibe, view.vibe_tags].some(value => reflectsToken(value, token))) return reject(new InvalidReply());
          progress.view = view;
          if (!root) return resolve(null);
          socket.once('message', receive);
          send({ type: 'select_voice', repo: root });
        } else if (!progress.choice) {
          const choice = selection(text, id, token);
          if (!choice) return resolve({ name: '', ready: false, reason: 'unconfigured', detail: 'No usable provider.' });
          progress.choice = choice;
          socket.once('message', receive);
          send({ type: 'provider_status', provider: choice.provider });
        } else {
          resolve(readiness(text, id, progress.choice.provider));
        }
      } catch (error) {
        reject(error instanceof DaemonError ? error : new InvalidReply());
      }
    }
    socket.once('message', receive);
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
  let state: Awaited<ReturnType<typeof scope>>['state'] & { warning?: string } = unknownActivation;
  let root: string | undefined;
  const progress: Progress = {};
  function reading() {
    const warning = [state.warning, progress.view?.warning].filter(Boolean).join(' ');
    return { ...state, ...(progress.view ?? unknownView), ...(progress.choice ?? noChoice), ...(warning ? { warning } : {}) };
  }
  try {
    const repo = await Promise.race([canonical(directory, signal), interrupt.promise]);
    phase = 'activation';
    const lookup = await Promise.race([scope(repo).catch(() => ({
      root: undefined, state: { ...unknownActivation, warning: 'Activation lookup failed.' },
    })), interrupt.promise]);
    state = lookup.state;
    if (state.enabled === true) root = lookup.root;
    phase = 'voxd';
    const provider_status = await Promise.race([
      exchange(repo, `${host}:${id}`, root, progress, signal), interrupt.promise,
    ]);
    return { ...reading(), provider_status };
  } catch (error) {
    const reason = abort?.aborted ? 'cancelled' : signal.aborted ? `${phase}_timeout`
      : phase === 'directory' ? 'directory_unidentified'
      : error instanceof VerificationToolUnavailable ? 'voxd_unverified'
      : error instanceof DaemonError ? 'voxd_error'
      : error instanceof InvalidReply ? (progress.view ? 'invalid_provider_reply' : 'invalid_session_view') : 'voxd_unavailable';
    const provider_status = root ? { name: progress.choice?.provider ?? '', ready: false,
      reason: 'voxd_unavailable', detail: reason } : null;
    return { ...reading(), provider_status, error: reason };
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', stop);
  }
}
