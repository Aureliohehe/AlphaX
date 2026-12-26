import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

const REPO_ROOT = new URL('../../../', import.meta.url).pathname;
const CLI = join(REPO_ROOT, 'report', 'tui', 'dist', 'cli.js');
const hasScript = spawnSync('sh', ['-c', 'command -v script'], { encoding: 'utf8' }).status === 0;

function quote(value: string): string {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

function runInPty(command: string, input: string, env: NodeJS.ProcessEnv = {}) {
  const sized = `stty cols 120 rows 30 2>/dev/null; ${command}`;
  const characters = Array.from(input).map((char) => `printf ${quote(char)}; sleep 0.05;`).join(' ');
  const pipeline = `{ sleep 0.9; ${characters} } | script -q -e -c ${quote(sized)} /dev/null`;
  return spawnSync('sh', ['-c', pipeline], {
    cwd: REPO_ROOT,
    env: { ...process.env, TERM: 'xterm-256color', ...env },
    encoding: 'utf8',
    timeout: 15000,
  });
}

test('PTY smoke: home screen quits with q and restores terminal state', { skip: hasScript ? false : 'script utility missing' }, () => {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-pty-'));
  try {
    const completed = runInPty(`node ${quote(CLI)} --store ${quote(join(root, 'store'))}`, 'q');
    assert.equal(completed.status, 0, completed.stderr);
    assert.match(completed.stdout, /AlphaX 研究会话/);
    assert.ok(completed.stdout.includes('\x1b[?1049h'), 'entered alternate screen');
    assert.ok(completed.stdout.includes('\x1b[?1049l'), 'left alternate screen');
    assert.ok(completed.stdout.includes('\x1b[?25h'), 'restored cursor');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('PTY smoke: prototype runs and exits while restoring terminal state', { skip: hasScript ? false : 'script utility missing' }, () => {
  const completed = runInPty(`node ${quote(CLI)} --prototype --theme ansi`, '/quit\r');
  assert.equal(completed.status, 0, completed.stderr);
  assert.match(completed.stdout, /RESEARCH WORKSPACE|AlphaX/);
  assert.ok(completed.stdout.includes('\x1b[?1049h'));
  assert.ok(completed.stdout.includes('\x1b[?1049l'));
  assert.ok(completed.stdout.includes('\x1b[?25h'));
});
