import { descriptor, parameters, status } from '../client/status.ts';

type Invocation = { sessionID: string; signal: AbortSignal };
type Session = { id: string; location: { directory: string } };
type Tool = typeof descriptor & {
  input: typeof parameters;
  options: { codemode: false };
  execute(input: unknown, context: Invocation): Promise<{ content: { type: 'text'; text: string }[] }>;
};
type Host = {
  session: { get(query: { sessionID: string }): Promise<Session> };
  tool: { transform(edit: (editor: { add(tool: Tool): void }) => void): Promise<void> };
};

export default {
  id: 'vox',
  async setup(ctx: Host) {
    await ctx.tool.transform(editor => {
      editor.add({
        ...descriptor, input: parameters, options: { codemode: false },
        async execute(_input, { sessionID, signal }) {
          const result = await status('opencode', sessionID, async () => {
            const session = await ctx.session.get({ sessionID });
            return session.id === sessionID ? session.location.directory : undefined;
          }, signal);
          return { content: [{ type: 'text', text: JSON.stringify(result) }] };
        },
      });
    });
  },
};
