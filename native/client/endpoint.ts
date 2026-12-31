import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { constants } from 'node:fs';
import { Socket } from 'node:net';
import { lstat, open } from 'node:fs/promises';
import { homedir } from 'node:os';
import { basename, isAbsolute, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { promisify } from 'node:util';

function portNumber(value: string) {
  if (!/^\d{1,5}$/.test(value) || +value < 1 || +value > 65535) throw Error('invalid port');
  return +value;
}

async function publication(run: string, kind: 'port' | 'pid' | 'token') {
  const file = await open(join(run, `serve.${kind}`), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const info = await file.stat();
    if (!info.isFile() || info.uid !== process.getuid?.() || info.size > 4096
        || (info.mode & (kind === 'token' ? 0o077 : 0o022))) throw Error('unsafe publication');
    const data = Buffer.alloc(4097);
    const { bytesRead } = await file.read(data);
    if (bytesRead !== info.size) throw Error('publication changed');
    return new TextDecoder('utf-8', { fatal: true }).decode(data.subarray(0, bytesRead)).trim();
  } finally {
    await file.close();
  }
}

export class VerificationToolUnavailable extends Error {}

const lsof = process.platform === 'darwin' ? '/usr/sbin/lsof' : '/usr/bin/lsof';

async function verificationOutput(file: '/bin/ps' | typeof lsof, args: string[], signal: AbortSignal) {
  const env = { PATH: '/usr/bin:/bin', LC_ALL: file === '/bin/ps' ? 'C' : undefined };
  try {
    // A sandbox denial can throw before execFile returns a promise.
    const { stdout } = await promisify(execFile)(file, args, {
      cwd: '/', env, signal, timeout: file === '/bin/ps' ? 500 : 1200, maxBuffer: 4096,
    });
    return stdout;
  } catch (error) {
    signal.throwIfAborted();
    if (!(error instanceof Error)) throw error;
    // execFile marks its own timeout kill even when there is no exit code.
    if ('killed' in error && error.killed === true) throw new VerificationToolUnavailable();
    if (!('code' in error)) throw error;
    // No matching descriptors yet. Never retry a diagnostic or partial result.
    if (file === lsof && error.code === 1 && 'stdout' in error && error.stdout === ''
        && 'stderr' in error && error.stderr === '') return '';
    switch (error.code) {
      case 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER':
      case 'ENOENT': case 'EACCES': case 'EPERM': case 'ENOEXEC': case 'ENOTDIR':
        throw new VerificationToolUnavailable();
      default:
        throw error;
    }
  }
}

// Match ProcessIdentity.is_voxd: the console script must be the program
// or the script operand of Python, never just a later command argument.
async function verifyPublisher(pid: string, signal: AbortSignal) {
  const stdout = await verificationOutput('/bin/ps', ['-ww', '-p', pid, '-o', 'command='], signal);
  const [program, script] = stdout.trim().split(/\s+/);
  if (program && basename(program) === 'voxd') return;
  if (program && /^python[0-9.]*t?$/i.test(basename(program)) && script && basename(script) === 'voxd') return;
  throw Error('unverified publisher');
}

async function verifyPeer(peer: Socket, pid: string, uid: number, port: number, signal: AbortSignal) {
  const reversed = `n127.0.0.1:${port}->127.0.0.1:${peer.localPort}`;
  while (!peer.destroyed) {
    await verifyPublisher(pid, signal);
    const stdout = await verificationOutput(lsof, [
      '-w', '-nP', '-a', '-p', pid, '-u', String(uid), `-i4TCP:${port}`, '-sTCP:ESTABLISHED', '-Fpn',
    ], signal);
    if (peer.destroyed || peer.remotePort !== port) break;
    if (stdout) {
      const fields = stdout.trim().split('\n');
      if (fields[0] !== `p${pid}`) break;
      if (fields.includes(reversed)) return;
    }
    // TCP connect can precede accept. Only repeat the observation, not the dial.
    await delay(100, undefined, { signal });
  }
  throw Error('unverified peer');
}

type Endpoint = { port: number; token: string; peer?: Socket };

async function published(signal: AbortSignal): Promise<Endpoint> {
  const home = homedir();
  if (!isAbsolute(home)) throw Error('invalid home');
  const run = join(home, '.punt-labs/vox/run');
  const dir = await lstat(run);
  const uid = process.getuid?.();
  if (!dir.isDirectory() || dir.uid !== uid || (dir.mode & 0o077)) throw Error('unsafe run directory');
  const port = portNumber(await publication(run, 'port'));
  const pid = await publication(run, 'pid');
  if (!/^[1-9]\d{0,9}$/.test(pid) || +pid > 2147483647) throw Error('invalid pid');
  await verifyPublisher(pid, signal);
  signal.throwIfAborted();
  const peer = new Socket();
  const dispose = () => peer.destroy();
  signal.addEventListener('abort', dispose, { once: true });
  peer.once('close', () => signal.removeEventListener('abort', dispose));
  peer.on('error', dispose);
  try {
    peer.connect(port, '127.0.0.1');
    await once(peer, 'connect', { signal });
    await verifyPeer(peer, pid, uid, port, signal);
    signal.throwIfAborted();
    const token = await publication(run, 'token');
    if (!token || peer.destroyed || signal.aborted) throw Error('unavailable');
    return { port, token, peer };
  } catch (error) {
    dispose();
    throw error;
  }
}

export async function endpoint(signal: AbortSignal): Promise<Endpoint> {
  const host = process.env.VOXD_HOST?.trim();
  if (host && host !== '127.0.0.1') throw Error('not local');
  const override = process.env.VOXD_PORT?.trim();
  const auth = process.env.VOXD_TOKEN?.trim();
  // Never combine two authorities, even when both name loopback.
  if (!override && !auth) return published(signal);
  if (!auth || auth.length > 4096) throw Error('missing authentication');
  return { port: portNumber(override ?? ''), token: auth };
}
