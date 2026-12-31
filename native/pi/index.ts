import { descriptor, parameters, status } from '../client/status.ts';

type Context = {
  cwd: string;
  sessionManager: { getSessionId(): string };
  ui: { notify(message: string, level: 'info' | 'warning' | 'error'): void };
};

const read = (ctx: Context, signal?: AbortSignal) =>
  status('pi', ctx.sessionManager.getSessionId(), ctx.cwd, signal);

const tool = {
  ...descriptor, label: 'Vox status', parameters,
  async execute(_id: string, _args: unknown, signal: AbortSignal | undefined, _update: unknown, ctx: Context) {
    const details = await read(ctx, signal);
    return { content: [{ type: 'text', text: JSON.stringify(details) }], details };
  },
};

const command = {
  description: descriptor.description,
  async handler(_args: string, ctx: Context) {
    const result = await read(ctx);
    ctx.ui.notify(JSON.stringify(result), 'error' in result ? 'error' : 'warning' in result ? 'warning' : 'info');
  },
};

export default function vox(pi: {
  registerTool(definition: typeof tool): void;
  registerCommand(name: string, definition: typeof command): void;
}) {
  pi.registerTool(tool);
  pi.registerCommand('vox:status', command);
}
