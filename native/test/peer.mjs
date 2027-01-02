import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { once } from 'node:events';
import { WebSocketServer } from 'ws';

export async function fixture(t) {
  const scratch = process.platform === 'darwin' ? '/private/tmp' : '/tmp';
  const home = mkdtempSync(`${scratch}/native-`);
  const repo = `${home}/repo`;
  const run = `${home}/.punt-labs/vox/run`;
  for (const dir of [run, `${repo}/.git`, `${repo}/.punt-labs/vox`]) {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
  }
  writeFileSync(`${repo}/.punt-labs/vox/enabled`, '');
  const server = new WebSocketServer({ host: '127.0.0.1', port: 0 });
  await once(server, 'listening');
  t.after(() => {
    for (const client of server.clients) client.terminate();
    server.close();
    rmSync(home, { recursive: true, force: true });
  });
  const port = server.address().port;
  writeFileSync(`${run}/serve.port`, String(port));
  writeFileSync(`${run}/serve.pid`, String(process.pid));
  writeFileSync(`${run}/serve.token`, 'fixture-only', { mode: 0o600 });
  const requests = [];
  const peer = { home, repo, run, requests, port, server,
    reply(socket, id, type) {
      if (type === 'select_voice') return socket.send(JSON.stringify({ type: 'voice_selection', id,
        result: 'ok', reselected: false, message: '', provider: 'studio', model: 'alto', voice: 'Fern' }));
      if (type === 'provider_status') return socket.send(JSON.stringify({ type, id, preferred: 'other',
        providers: [{ name: 'studio', ready: true, reason: 'ok', detail: '' }] }));
      socket.send(JSON.stringify({ type: 'session_view', id, configured: false,
        notify: 'c', speak: 'n', vibe: { mode: 'auto' } }));
    },
  };
  server.on('connection', (socket, request) => {
    socket.on('message', bytes => {
      const body = JSON.parse(bytes.toString());
      requests.push({ url: request.url, ...body });
      peer.reply(socket, body.id, body.type);
    });
  });
  return peer;
}
