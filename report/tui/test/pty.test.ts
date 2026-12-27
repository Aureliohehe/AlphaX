import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';

const REPO_ROOT = new URL('../../../', import.meta.url).pathname;
const CLI = join(REPO_ROOT, 'report', 'tui', 'dist', 'cli.js');
const SEED = join(REPO_ROOT, 'report', 'tui', 'test', 'fixtures', 'seed_session.py');
const hasScript = spawnSync('sh', ['-c', 'command -v script'], { encoding: 'utf8' }).status === 0;

function pythonBin(): string {
  if (process.env.ALPHAX_PYTHON) return process.env.ALPHAX_PYTHON;
  const local = join(REPO_ROOT, '.venv', 'bin', 'python');
  return existsSync(local) ? local : 'python3';
}

function quote(value: string): string {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

function runInPty(
  command: string,
  input: string,
  env: NodeJS.ProcessEnv = {},
  options: { startup?: number; delay?: number; cols?: number; rows?: number } = {},
) {
  const startup = options.startup ?? 0.9;
  const delay = options.delay ?? 0.05;
  const cols = options.cols ?? 120;
  const rows = options.rows ?? 30;
  const sized = `stty cols ${cols} rows ${rows} 2>/dev/null; ${command}`;
  const characters = Array.from(input).map((char) => `printf ${quote(char)}; sleep ${delay};`).join(' ');
  const pipeline = `{ sleep ${startup}; ${characters} } | script -q -e -c ${quote(sized)} /dev/null`;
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
    const completed = runInPty(`node ${quote(CLI)} --store ${quote(join(root, 'store'))}`, '\u0003');
    assert.equal(completed.status, 0, completed.stderr);
    assert.match(completed.stdout, /AlphaX/);
    assert.ok(completed.stdout.includes('\x1b[?1049h'), 'entered alternate screen');
    assert.ok(completed.stdout.includes('\x1b[?1049l'), 'left alternate screen');
    assert.ok(completed.stdout.includes('\x1b[?25h'), 'restored cursor');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});


test('PTY smoke: real session renders backend data, history overlay and exits cleanly', { skip: hasScript ? false : 'script utility missing' }, () => {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-real-pty-'));
  try {
    const python = pythonBin();
    const seeded = spawnSync(python, [SEED, root], {
      cwd: REPO_ROOT,
      env: { ...process.env },
      encoding: 'utf8',
      timeout: 30000,
    });
    assert.equal(seeded.status, 0, seeded.stderr);
    const payload = JSON.parse(seeded.stdout.trim().split('\n').at(-1)!) as { session_id: string; store: string };
    const command = `node ${quote(CLI)} --store ${quote(payload.store)} --session ${quote(payload.session_id)} --theme quiet-quant`;
    const input = '/history\r\u000f\u0003/quit\r';
    const completed = runInPty(command, input, {
      ALPHAX_PYTHON: python,
      ALPHAX_TUI_COLOR: 'truecolor',
      COLORTERM: 'truecolor',
      FORCE_COLOR: '3',
    }, { startup: 2.0, delay: 0.12, cols: 160, rows: 50 });
    assert.equal(completed.status, 0, completed.stderr);
    const plain = completed.stdout.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '');
    assert.match(plain, /RESEARCH RESULT/);
    assert.match(plain, /EVALUATION [0-9a-f]{8}/);
    assert.match(plain, /EXPERIMENT HISTORY/);
    assert.match(plain, /EVALUATION DIFF/);
    assert.match(plain, /INSPECTOR/);
    assert.match(plain, /训练期配对诊断/);
    assert.ok(completed.stdout.includes('\x1b[?1049h'), 'entered alternate screen');
    assert.ok(completed.stdout.includes('\x1b[?1049l'), 'left alternate screen');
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
