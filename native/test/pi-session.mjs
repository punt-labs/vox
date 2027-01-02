// Run only in the private home created by hosts.mjs. No discovery or built-ins.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import extension from '../pi/index.ts';

const sdk = `${process.env.PI_MODULES}/@earendil-works`;
const pi = `${sdk}/pi-coding-agent`;
assert.equal(JSON.parse(readFileSync(`${pi}/package.json`)).version, '1.12.0');
const { createAgentSessionRuntime, createEventBus, createExtensionRuntime, createAgentSessionFromServices,
  SessionManager, SettingsManager, ModelRuntime } = await import(`${pi}/dist/index.js`);
const { fauxProvider, fauxAssistantMessage: answer, fauxToolCall: call } =
  await import(`${sdk}/pi-ai/dist/providers/faux.js`);
const { loadExtensionFromFactory } = await import(`${pi}/dist/core/extensions/loader.js`);
const cwd = process.cwd();
const agentDir = process.env.PI_CODING_AGENT_DIR;
const faux = fauxProvider({ tokensPerSecond: 100000 });
const modelRuntime = await ModelRuntime.create({ allowModelNetwork: false, refreshOnCreate: false, modelsPath: null });
modelRuntime.registerNativeProvider(faux.provider);
const empty = { diagnostics: [] };
async function factory({ sessionManager, sessionStartEvent }) {
  const runtime = createExtensionRuntime();
  const loaded = await loadExtensionFromFactory(extension, cwd, createEventBus(), runtime);
  const resourceLoader = {
    getExtensions: () => ({ runtime, errors: [], extensions: [loaded] }),
    getSkills: () => ({ ...empty, skills: [] }), getThemes: () => ({ ...empty, themes: [] }),
    getPrompts: () => ({ ...empty, prompts: [] }), getAgentsFiles: () => ({ agentsFiles: [] }),
    getSystemPrompt: () => 'Fixture', getSystemPromptSource: () => undefined,
    getAppendSystemPrompt: () => [], getAppendSystemPromptSources: () => [], extendResources() {},
  };
  const services = { cwd, agentDir, modelRuntime, resourceLoader, ...empty, settingsManager: SettingsManager.inMemory() };
  const result = await createAgentSessionFromServices({ services, sessionManager, sessionStartEvent,
    model: faux.getModel(), noTools: 'builtin', thinkingLevel: 'off' });
  return { ...result, services, ...empty };
}
const rt = await createAgentSessionRuntime(factory, { cwd, agentDir, sessionManager: SessionManager.inMemory(cwd) });
try {
  const session = rt.session;
  const notifications = [], results = [];
  await session.bindExtensions({ mode: 'rpc', uiContext: { notify: text => notifications.push(text) } });
  session.subscribe(e => {
    if (e.type === 'tool_execution_end') results.push(e.result.content[0].text);
  });
  assert.deepEqual(session.getActiveToolNames(), ['vox_status']);
  await session.prompt('/vox:status');
  assert.equal(faux.state.callCount, 0);
  assert.equal(notifications.length, 1);
  for (const args of [{}, {}, {}, {}, {}, {}]) {
    faux.setResponses([answer(call('vox_status', args, { id: 'same' }), { stopReason: 'toolUse' }), answer('done')]);
    await session.prompt('fixture');
    await session.waitForIdle();
  }
  assert.equal(results.length, 6);
  console.log(JSON.stringify({ session: session.sessionId, results: [...notifications, ...results].map(s => JSON.parse(s)) }));
} finally {
  await rt.dispose();
}
