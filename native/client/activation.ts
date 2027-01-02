import { lstat, stat } from 'node:fs/promises';
import { dirname, join } from 'node:path';

export const unknownActivation = { enabled: 'unknown', enablement_status: 'unknown' } as const;

async function inspect(path: string, follow = false) {
  try {
    return await (follow ? stat : lstat)(path);
  } catch (error) {
    if (error instanceof Error && 'code' in error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')) return;
    throw error;
  }
}

// Marker metadata only. Keep in lockstep with EnablementState.resolve_cwd;
// neither a configured session nor a successful connection proves activation.
export async function scope(directory: string) {
  let root = directory;
  while (!await inspect(join(root, '.git'), true)) {
    if (dirname(root) === root) return { root: undefined, state: { enabled: 'unknown', enablement_status: 'no_repo' } };
    root = dirname(root);
  }
  return { root, state: await markersAt(root) };
}

export async function activation(directory: string) {
  return (await scope(directory)).state;
}

async function markersAt(root: string) {
  const project = join(root, '.punt-labs/vox');
  const local = join(root, '.punt-labs/local/vox');
  const markers = [
    [project, 'opt-out', false, 'opted_out'],
    [local, 'disabled', false, 'disabled_local'],
    [project, 'enabled', true, 'enabled_project'],
    [local, 'enabled', true, 'enabled_local'],
  ] as const;
  for (const [base, name, enabled, enablement_status] of markers) {
    if ((await inspect(join(base, name)))?.isFile()) return { enabled, enablement_status };
  }
  return { enabled: false, enablement_status: (await inspect(project, true))?.isDirectory() ? 'dormant' : 'absent' };
}
