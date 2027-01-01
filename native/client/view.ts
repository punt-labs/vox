// SessionView.to_wire and VibeState.to_wire omit unset optional fields.
export const maximumBytes = 64 * 1024;

export class DaemonError extends Error {
  constructor() { super('voxd_error'); }
}

function hexDigit(byte: number) {
  if (byte >= 0x30 && byte <= 0x39) return byte - 0x30;
  if (byte >= 0x41 && byte <= 0x46) return byte - 0x41 + 10;
  if (byte >= 0x61 && byte <= 0x66) return byte - 0x61 + 10;
  return -1;
}

// KMP keeps overlapping near misses linear, even when every escape is a
// candidate. For interior starts, require the literal prefix at this offset.
function matches(bytes: Buffer, pattern: Buffer, starts?: Uint8Array) {
  if (pattern.length > bytes.length) return false;
  const fallback = new Uint32Array(pattern.length);
  function advance(length: number, byte: number) {
    while (length && pattern[length] !== byte) length = fallback[length - 1] ?? 0;
    return pattern[length] === byte ? length + 1 : length;
  }
  for (let i = 1; i < pattern.length; i++) {
    fallback[i] = advance(fallback[i - 1] ?? 0, pattern.readUInt8(i));
  }
  let length = 0;
  for (let i = 0; i < bytes.length; i++) {
    length = advance(length, bytes.readUInt8(i));
    if (length === pattern.length) {
      if (!starts || starts[i + 1 - length]) return true;
      length = fallback[length - 1] ?? 0;
    }
  }
  return false;
}

export function reflectsToken(value: string | null, token: string) {
  if (value === null) return false;
  if (value.includes(token)) return true;
  if (!value.includes('%')) return false;
  if (value.includes(encodeURIComponent(token))) return true;

  // Collapse %HH once in a private copy of the bounded reply field. Malformed
  // escapes stay literal; even invalid UTF-8 elsewhere cannot mask a match.
  const bytes = Buffer.from(value);
  const needle = Buffer.from(token);
  if (needle.length > bytes.length) return false;
  const afterOne = new Uint8Array(bytes.length);
  const afterTwo = new Uint8Array(bytes.length);
  let end = 0;
  for (let i = 0; i < bytes.length; i++) {
    if (bytes[i] === 0x25 && i + 2 < bytes.length) {
      const high = hexDigit(bytes.readUInt8(i + 1));
      const low = hexDigit(bytes.readUInt8(i + 2));
      if (high >= 0 && low >= 0) {
        // A preceding literal '%' can swallow the first one or two hex
        // characters of a match. Both starts rejoin this scan after %HH.
        // A match entirely inside HH was already caught by the raw check.
        if (bytes[i + 2] === needle[0]) afterOne[end + 1] = 1;
        if (bytes[i + 1] === needle[0] && bytes[i + 2] === needle[1]) afterTwo[end + 1] = 1;
        bytes[end++] = high * 16 + low;
        i += 2;
        continue;
      }
    }
    bytes[end++] = bytes.readUInt8(i);
  }
  const normalized = bytes.subarray(0, end);
  return matches(normalized, needle)
    || (needle.length > 1 && matches(normalized, needle.subarray(1), afterOne))
    || (needle.length > 2 && matches(normalized, needle.subarray(2), afterTwo));
}

export function record(value: unknown, keys: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    && Object.keys(value).every(key => keys.includes(key));
}

function optional(value: unknown) {
  if (value === undefined) return null;
  if (typeof value !== 'string') throw Error('invalid field');
  return value;
}

export function reply(text: string, id: string) {
  if (Buffer.byteLength(text) > maximumBytes) throw Error('oversize');
  const view: unknown = JSON.parse(text);
  if (record(view, ['id', 'type', 'message', 'code']) && view.id === id && view.type === 'error'
      && typeof view.message === 'string') throw new DaemonError();
  return view;
}

export function decodeView(text: string, id: string) {
  const view = reply(text, id);
  if (!record(view, ['type', 'id', 'configured', 'notify', 'speak', 'vibe', 'repo_name', 'unreadable'])
      || view.type !== 'session_view' || view.id !== id || typeof view.configured !== 'boolean'
      || (view.notify !== 'y' && view.notify !== 'n' && view.notify !== 'c')
      || (view.speak !== 'y' && view.speak !== 'n')
      || !record(view.vibe, ['mode', 'mood', 'tags'])) throw Error('invalid view');
  const { mode, mood, tags } = view.vibe;
  if (mode !== 'auto' && mode !== 'manual' && mode !== 'off') throw Error('invalid mode');
  optional(view.repo_name);
  const warning = optional(view.unreadable);
  return {
    configured: view.configured, notify: view.notify, speak: view.speak,
    vibe_mode: mode, vibe: optional(mood), vibe_tags: optional(tags),
    ...(warning === null ? {} : { settings_unreadable: true, warning: 'Settings unreadable; values may be defaults.' }),
  };
}
