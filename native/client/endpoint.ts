import { execFile } from 'node:child_process';
import { constants } from 'node:fs';
import { lstat, open } from 'node:fs/promises';
import { homedir } from 'node:os';
import { basename, isAbsolute, join } from 'node:path';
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

// Match ProcessIdentity.is_voxd: the console script must be the program
// or the script operand of Python, never just a later command argument.
async function verifyPublisher(pid: string, signal: AbortSignal) {
  const { stdout } = await promisify(execFile)('/bin/ps', ['-ww', '-p', pid, '-o', 'command='], {
    cwd: '/', env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' }, signal, timeout: 500, maxBuffer: 4096,
  });
  const [program, script] = stdout.trim().split(/\s+/);
  if (program && basename(program) === 'voxd') return;
  if (program && /^python[0-9.]*t?$/i.test(basename(program)) && script && basename(script) === 'voxd') return;
  throw Error('unverified publisher');
}

async function published(signal: AbortSignal) {
  const home = homedir();
  if (!isAbsolute(home)) throw Error('invalid home');
  const run = join(home, '.punt-labs/vox/run');
  const dir = await lstat(run);
  const uid = process.getuid?.();
  if (!dir.isDirectory() || dir.uid !== uid || (dir.mode & 0o077)) throw Error('unsafe run directory');
  const port = portNumber(await publication(run, 'port'));
  const pid = await publication(run, 'pid');
  if (!/^[1-9]\d{0,9}$/.test(pid) || +pid > 2147483647) throw Error('invalid pid');
  // A stale port after a crash must not forward the file token to its next owner.
  await verifyPublisher(pid, signal);
  const lsof = process.platform === 'darwin' ? '/usr/sbin/lsof' : '/usr/bin/lsof';
  const { stdout } = await promisify(execFile)(lsof, [
    '-nP', '-a', '-p', pid, '-u', String(uid), `-i4TCP:${port}`, '-sTCP:LISTEN', '-Fpn',
  ], { cwd: '/', env: { PATH: '/usr/bin:/bin' }, signal, timeout: 1200, maxBuffer: 4096 });
  const fields = stdout.trim().split('\n');
  if (fields[0] !== `p${pid}` || !fields.some(field => field === `n127.0.0.1:${port}` || field === `n*:${port}`)) {
    throw Error('unverified listener');
  }
  return { port, token: await publication(run, 'token') };
}

export async function endpoint(signal: AbortSignal) {
  const host = process.env.VOXD_HOST?.trim();
  if (host && host !== '127.0.0.1') throw Error('not local');
  const override = process.env.VOXD_PORT?.trim();
  const auth = process.env.VOXD_TOKEN?.trim();
  // Never combine two authorities, even when both name loopback.
  const { port, token } = override || auth
    ? { port: portNumber(override ?? ''), token: auth }
    : await published(signal);
  if (!token || token.length > 4096) throw Error('missing authentication');
  return `ws://127.0.0.1:${port}/ws?token=${encodeURIComponent(token)}`;
}
