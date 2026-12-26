import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { parseCliArgs, runCli } from '../src/cli.js';
import { PrototypeScreen } from '../src/prototype/PrototypeScreen.js';

function capture() {
  let text = '';
  return {
    stream: { write: (chunk: string) => { text += chunk; return true; } } as unknown as NodeJS.WritableStream,
    text: () => text,
  };
}

test('parseCliArgs parses flags and environment defaults', () => {
  assert.equal(parseCliArgs([], {}).store, 'research-local');
  assert.equal(parseCliArgs([], { ALPHAX_TUI_STORE: '/tmp/store' }).store, '/tmp/store');
  const parsed = parseCliArgs(['--store', '/tmp/x', '--session', 's1', '--branch', 'main', '--theme', 'quiet-quant', '--prototype'], {});
  assert.deepEqual(parsed, {
    store: '/tmp/x', session: 's1', branch: 'main', theme: 'quiet-quant', prototype: true,
  });
});

test('runCli refuses NO_COLOR and TERM=dumb before touching the store', async () => {
  for (const [env, expected] of [
    [{ TERM: 'xterm-256color', NO_COLOR: '1' }, 'NO_COLOR'],
    [{ TERM: 'dumb' }, 'TERM=dumb'],
  ] as const) {
    const root = mkdtempSync(join(tmpdir(), 'alphax-tui-cli-'));
    try {
      const store = join(root, 'store');
      const captured = capture();
      const code = await runCli(['--store', store], { env: { ...env }, stderr: captured.stream, cwd: root });
      assert.equal(code, 2);
      assert.match(captured.text(), new RegExp(expected!));
      assert.equal(existsSync(store), false);
    } finally {
      rmSync(root, { recursive: true, force: true });
    }
  }
});

test('runCli rejects --branch without --session and unknown theme', async () => {
  const captured = capture();
  assert.equal(await runCli(['--branch', 'main'], { env: { TERM: 'xterm-256color' }, stderr: captured.stream }), 2);
  assert.match(captured.text(), /Use --branch together with --session/);
  const second = capture();
  assert.equal(
    await runCli(['--theme', 'missing-theme'], { env: { TERM: 'xterm-256color' }, stderr: second.stream }),
    2,
  );
  assert.match(second.text(), /Unknown TUI theme/);
});

test('runCli prototype renders the prototype screen and waits for exit', async () => {
  let renderedType: unknown = null;
  let waited = false;
  const code = await runCli(['--prototype', '--theme', 'ansi'], {
    env: { TERM: 'xterm-256color' },
    renderFn: (node: React.ReactElement) => {
      renderedType = node.type;
      return {
        unmount: () => {},
        waitUntilExit: async () => { waited = true; },
      };
    },
  });
  assert.equal(code, 0);
  assert.equal(waited, true);
  assert.equal(renderedType, PrototypeScreen);
});
