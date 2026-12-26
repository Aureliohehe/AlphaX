import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

const REPO_ROOT = new URL('../../../', import.meta.url).pathname;

test('root ./tui forwards store and arguments to the built TypeScript CLI', () => {
  const root = mkdtempSync(join(tmpdir(), 'alphax-launcher-'));
  try {
    const fakeNode = join(root, 'fake-node.sh');
    const argsFile = join(root, 'args.txt');
    const envFile = join(root, 'env.txt');
    writeFileSync(fakeNode, `#!/bin/sh
printf '%s\\n' "$@" > "$ALPHAX_FAKE_OUT"
printf '%s' "\${NO_COLOR-unset}" > "$ALPHAX_FAKE_ENV"
exit 7
`, 'utf8');
    chmodSync(fakeNode, 0o755);
    const completed = spawnSync(join(REPO_ROOT, 'tui'), ['--session', 's1', '--branch', 'main', '--theme', 'ansi'], {
      cwd: root,
      env: {
        ...process.env,
        ALPHAX_NODE: fakeNode,
        ALPHAX_FAKE_OUT: argsFile,
        ALPHAX_FAKE_ENV: envFile,
        ALPHAX_TUI_STORE: '/tmp/demo-store',
        NO_COLOR: '1',
      },
      encoding: 'utf8',
    });
    assert.equal(completed.status, 7, completed.stderr);
    const args = readFileSync(argsFile, 'utf8').trim().split('\n');
    assert.equal(args[0], join(REPO_ROOT, 'report', 'tui', 'dist', 'cli.js'));
    assert.equal(args[1], '--store');
    assert.equal(args[2], '/tmp/demo-store');
    assert.deepEqual(args.slice(3), ['--session', 's1', '--branch', 'main', '--theme', 'ansi']);
    assert.equal(readFileSync(envFile, 'utf8'), 'unset');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
