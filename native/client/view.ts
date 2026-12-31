// SessionView.to_wire and VibeState.to_wire omit unset optional fields.
export const maximumBytes = 64 * 1024;

export class DaemonError extends Error {
  constructor() { super('voxd_error'); }
}

function record(value: unknown, keys: string[]): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    && Object.keys(value).every(key => keys.includes(key));
}

function optional(value: unknown) {
  if (value === undefined) return null;
  if (typeof value !== 'string') throw Error('invalid field');
  return value;
}

export function decodeView(text: string, id: string) {
  if (Buffer.byteLength(text) > maximumBytes) throw Error('oversize');
  const view: unknown = JSON.parse(text);
  if (record(view, ['id', 'type', 'message', 'code']) && view.id === id && view.type === 'error'
      && typeof view.message === 'string') throw new DaemonError();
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
