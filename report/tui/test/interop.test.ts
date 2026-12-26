import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import test from 'node:test';
import { NodeBridgeClient } from '../src/bridge/client.js';
import { TuiController } from '../src/controller.js';

const REPO_ROOT = new URL('../../../', import.meta.url).pathname;

function pythonBin(): string {
  if (process.env.ALPHAX_PYTHON) return process.env.ALPHAX_PYTHON;
  const local = join(REPO_ROOT, '.venv', 'bin', 'python');
  return existsSync(local) ? local : 'python3';
}

function dates(count = 30): string[] {
  const result: string[] = [];
  const current = new Date(Date.UTC(2022, 0, 3));
  while (result.length < count) {
    const day = current.getUTCDay();
    if (day !== 0 && day !== 6) {
      result.push(current.toISOString().slice(0, 10));
    }
    current.setUTCDate(current.getUTCDate() + 1);
  }
  return result;
}

function writeFixture(root: string): Record<string, unknown> {
  mkdirSync(root, { recursive: true });
  const days = dates();
  const header = 'date,ticker,return_5d,target_open_close,target_open_close_5d,label_end_1d,label_end_5d';
  const rows = [header];
  for (let i = 0; i < days.length; i += 1) {
    for (let asset = 0; asset < 5; asset += 1) {
      const target = i + 1 < days.length ? (asset * 0.001 + i * 0.0001).toFixed(6) : '';
      const target5 = i + 5 < days.length ? (asset * 0.001 + i * 0.0002).toFixed(6) : '';
      rows.push([
        days[i], String(asset).padStart(3, '0'), ((asset - 2) * 0.01).toFixed(6),
        target, target5, i + 1 < days.length ? days[i + 1] : '', i + 5 < days.length ? days[i + 5] : '',
      ].join(','));
    }
  }
  writeFileSync(join(root, 'panel.csv'), `${rows.join('\n')}\n`, 'utf8');
  writeFileSync(join(root, 'calendar.csv'), `date\n${days.join('\n')}\n`, 'utf8');
  return {
    market: 'us', universe: 'synthetic-ts',
    panel: 'panel.csv', calendar: 'calendar.csv',
    as_of: days[24], train_start: days[0], train_end: days[18],
  };
}

function runCli(store: string, ...args: string[]) {
  const completed = spawnSync(pythonBin(), [join(REPO_ROOT, 'quant-method/alphacrafter/run_research_session.py'), '--store', store, ...args], {
    cwd: REPO_ROOT,
    env: { ...process.env, ALPHAX_PYTHON: pythonBin() },
    encoding: 'utf8',
    timeout: 20000,
  });
  assert.equal(completed.status, 0, completed.stderr);
  return JSON.parse(completed.stdout) as Record<string, unknown>;
}

test('TypeScript bridge and CLI share the same session store in both directions', async () => {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-interop-'));
  const store = join(root, 'store');
  try {
    const config = writeFixture(root);
    const client = new NodeBridgeClient({ store, env: { ...process.env, ALPHAX_PYTHON: pythonBin() } });
    const controller = new TuiController(client);
    try {
      const sessionId = await controller.createSession(config, root, { name: 'fake-model', baseUrl: '' });
      const listed = await controller.listSessions('synthetic-ts');
      assert.equal(listed.length, 1);
      assert.equal(listed[0]!.id, sessionId);
      const shownByCli = runCli(store, 'show', sessionId);
      assert.equal(shownByCli.id, sessionId);
      assert.equal((shownByCli.branch as Record<string, unknown>).id, 'main');
    } finally {
      await controller.close();
    }

    const scopePath = join(root, 'scope.json');
    writeFileSync(scopePath, JSON.stringify(config), 'utf8');
    const created = runCli(store, 'create', '--scope', scopePath, '--model', 'fake-model');
    const cliSessionId = String(created.session_id);
    const secondClient = new NodeBridgeClient({ store, env: { ...process.env, ALPHAX_PYTHON: pythonBin() } });
    const secondController = new TuiController(secondClient);
    try {
      const show = await secondController.openSession(cliSessionId);
      assert.equal(show.id, cliSessionId);
      assert.equal(show.scope.universe, 'synthetic-ts');
      const listedByCli = runCli(store, 'list') as unknown as Array<Record<string, unknown>>;
      const ids = listedByCli.map((item) => item.session_id);
      assert.equal(ids.length, 2);
      assert.ok(ids.includes(cliSessionId));
    } finally {
      await secondController.close();
    }
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
