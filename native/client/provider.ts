import { record, reflectsToken, reply } from './view.ts';

export const noChoice = { provider: null, model: null, voice: null };
const results = ['ok', 'noCredentials', 'emptyRoster', 'unknownModel', 'unknownVoice', 'reselected'];

export function selection(text: string, id: string, token: string) {
  const frame = reply(text, id);
  if (!record(frame, ['type', 'id', 'result', 'reselected', 'message', 'provider', 'model', 'voice'])
      || frame.type !== 'voice_selection' || frame.id !== id || typeof frame.message !== 'string'
      || typeof frame.reselected !== 'boolean') throw Error('invalid selection');
  const { result, provider, model, voice } = frame;
  if (result === 'nothingUsable' && provider === undefined && model === undefined && voice === undefined) return null;
  // say uses an empty voice for its default speaker; null means no choice.
  if (typeof result !== 'string' || !results.includes(result)
      || typeof provider !== 'string' || !provider.trim() || typeof model !== 'string'
      || typeof voice !== 'string' || (!voice.trim() && !(provider === 'say' && voice === ''))
      || [provider, model, voice].some(value => reflectsToken(value, token) || /[\x00-\x1f\x7f]/.test(value))) {
    throw Error('invalid choice');
  }
  // Like SelectionReport.refused, distinguish unusable choices from reselection.
  const choice = { provider, model, voice };
  return result === 'ok' || result === 'reselected' ? choice : { ...choice, selection_error: result };
}

export function readiness(text: string, id: string, provider: string) {
  const frame = reply(text, id);
  if (!record(frame, ['type', 'id', 'providers', 'preferred']) || frame.type !== 'provider_status'
      || frame.id !== id || (frame.preferred !== null && typeof frame.preferred !== 'string')
      || !Array.isArray(frame.providers) || frame.providers.length !== 1) throw Error('invalid readiness');
  const row: unknown = frame.providers[0];
  if (!record(row, ['name', 'ready', 'reason', 'detail']) || row.name !== provider
      || typeof row.detail !== 'string' || row.ready !== (row.reason === 'ok')
      || (row.reason !== 'ok' && row.reason !== 'no_credentials' && row.reason !== 'unknown_provider')) {
    throw Error('invalid provider');
  }
  // Do not relay free-form daemon diagnostics into a host conversation.
  const detail = row.reason === 'no_credentials' ? 'Provider credentials unavailable.' : '';
  return { name: provider, ready: row.ready, reason: row.reason, detail };
}
