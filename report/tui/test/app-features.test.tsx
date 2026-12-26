import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { cleanup, render } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import type { BridgeEvent } from '../src/bridge/protocol.js';
import { TuiController, type BridgeLike } from '../src/controller.js';
import { AlphaXTuiApp } from '../src/app.js';
import { getTheme } from '../src/theme.js';

const tick = (ms = 0) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const plain = (frame: string) => frame.replace(/[│┌┐└┘─╭╮╰╯]/g, ' ').replace(/\s+/g, ' ');

class FeatureBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  closed = false;
  sessions: Array<Record<string, unknown>> = [];
  show: Record<string, unknown> = {
    id: 's1',
    branch: { id: 'main', name: 'main', head_turn_id: 2 },
    branches: [
      { id: 'main', name: 'main', head_turn_id: 2 },
      { id: 'branch-a', name: '窗口 A', head_turn_id: 1 },
    ],
    scope: { universe: 'synthetic', as_of: '2023-01-10' },
    model: { name: 'fake-model' },
    turns: [],
    evaluations: [],
  };
  failFork = false;
  lastError: string | null = null;

  onEvent(handler: (event: BridgeEvent) => void): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  emit(event: BridgeEvent): void {
    for (const handler of this.handlers) handler(event);
  }

  async request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    this.calls.push({ method, params });
    if (method === 'list_sessions') return [...this.sessions] as T;
    if (method === 'open_session') {
      if (params.sessionId === 'missing') throw new Error('Unknown research session');
      return { show: this.show, externalBusy: this.lastError !== null, lastError: this.lastError } as T;
    }
    if (method === 'refresh') return { show: this.show, externalBusy: this.lastError !== null, lastError: this.lastError } as T;
    if (method === 'send') return { requestId: params.requestId } as T;
    if (method === 'cancel') return { cancelled: true } as T;
    if (method === 'fork_branch') {
      if (this.failFork) {
        this.failFork = false;
        throw new Error('Fork point must be a completed turn on the source branch');
      }
      const branch = { id: 'branch-new', name: params.name ?? 'branch-new', head_turn_id: params.fromTurnId };
      this.show = {
        ...this.show,
        branch,
        branches: [...(this.show.branches as unknown[]), branch],
        turns: (this.show.turns as unknown[]).slice(0, 1),
      };
      return { branch, show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'switch_branch') {
      const branch = (this.show.branches as Array<Record<string, unknown>>).find((item) => item.id === params.branchId)!;
      this.show = {
        ...this.show,
        branch,
        turns: branch.id === 'main'
          ? [
              { id: 1, prompt: 'one', answer: 'answer one', status: 'completed', events: [] },
              { id: 2, prompt: 'two', answer: 'answer two', status: 'completed', events: [] },
            ]
          : [{ id: 1, prompt: 'one', answer: 'answer one', status: 'completed', events: [] }],
      };
      return { show: this.show, externalBusy: this.lastError !== null, lastError: this.lastError } as T;
    }
    if (method === 'start_evaluation' || method === 'retry_evaluation') {
      return { evaluationId: params.evaluationId } as T;
    }
    if (method === 'close') {
      this.closed = true;
      return {} as T;
    }
    throw new Error(`unexpected ${method}`);
  }

  async close(): Promise<void> {
    this.closed = true;
  }
}

function setup() {
  const bridge = new FeatureBridge();
  const controller = new TuiController(bridge, { requestIdFactory: () => `req-${bridge.calls.length + 1}` });
  return { bridge, controller };
}

function renderApp(controller: TuiController, prefsPath: string, props: Record<string, unknown> = {}) {
  const tree = (extra: Record<string, unknown> = {}) => (
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('alpha-night')}
      prefsPath={prefsPath}
      env={{ TERM: 'xterm-256color', XDG_CONFIG_HOME: join(prefsPath, '..') }}
      {...props}
      {...extra}
    />
  );
  const instance = render(tree());
  return {
    instance,
    rerender: (extra: Record<string, unknown>) => instance.rerender(tree(extra)),
    update: (extra: Record<string, unknown>) => instance.rerender(tree(extra)),
  };
}

async function type(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick(1);
  }
}

async function key(instance: ReturnType<typeof render>, value: string, wait = 15) {
  instance.stdin.write(value);
  await tick(wait);
}

let tempRoots: string[] = [];
test.afterEach(() => {
  cleanup();
  for (const root of tempRoots) rmSync(root, { recursive: true, force: true });
  tempRoots = [];
});

function tempFile() {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-feature-'));
  tempRoots.push(root);
  return join(root, 'prefs.json');
}

const TWO_TURNS = [
  { id: 1, prompt: 'one', answer: 'answer one', status: 'completed', events: [] },
  { id: 2, prompt: 'two', answer: 'answer two', status: 'completed', events: [] },
];

test('branch selector creates isolated branch and switches back to main', async () => {
  const { bridge, controller } = setup();
  bridge.show = {
    ...bridge.show,
    turns: TWO_TURNS,
  };
  await controller.openSession('s1');
  const prefs = tempFile();
  const { instance: app } = renderApp(controller, prefs, { columns: 100 });
  await tick();
  assert.match(app.lastFrame() ?? '', /answer two/);
  await type(app, '/branch');
  await key(app, '\r', 30);
  assert.match(app.lastFrame() ?? '', /head 2/);
  await type(app, 'c');
  // Default turn id is latest completed (2); replace with 1.
  await key(app, '\u007f');
  await type(app, '1');
  await key(app, '\t');
  await type(app, '窗口 A');
  await key(app, '\r', 40);
  assert.equal(controller.currentBranchId, 'branch-new');
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /窗口 A/);
  assert.match(frame, /answer one/);
  assert.doesNotMatch(frame, /answer two/);

  await type(app, '/branch');
  await key(app, '\r', 30);
  await key(app, '\u001b[A');
  await key(app, '\u001b[A');
  await key(app, '\r', 40);
  assert.equal(controller.currentBranchId, 'main');
  const mainFrame = app.lastFrame() ?? '';
  assert.match(mainFrame, /answer one/);
  assert.match(mainFrame, /answer two/);

  await type(app, '/branch');
  await key(app, '\r', 30);
  await type(app, 'c');
  bridge.failFork = true;
  await key(app, '\r', 40);
  assert.match(app.lastFrame() ?? '', /completed turn on the source branch/);
  await key(app, '\u001b', 80);
  await key(app, '\u001b', 80);
  assert.match(app.lastFrame() ?? '', /answer two/);
});

test('evaluation inspector shows unavailable, retries failed evaluation and opens detail', async () => {
  const { bridge, controller } = setup();
  const evaluations = [
    {
      evaluation_id: 'e1', status: 'unavailable', attempts: 1,
      reason: 'Published evaluation artifact is missing',
      pair: { control: { op: 'feature', feature: 'return_5d' }, variant: { op: 'negate', input: { op: 'feature', feature: 'return_5d' } } },
      result: null,
    },
    {
      evaluation_id: 'e2', status: 'failed', attempts: 1, reason: 'Simulated evaluation failure',
      pair: { control: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 2 } }, variant: { op: 'negate', input: { op: 'ts_std', feature: 'return_5d', window: 5 } } },
      result: null,
    },
    {
      evaluation_id: 'e3', status: 'completed', attempts: 1, reason: null,
      pair: { control: { op: 'feature', feature: 'return_5d' }, variant: { op: 'negate', input: { op: 'feature', feature: 'return_5d' } } },
      result: { horizons: {
        '1d': { sample: { paired_rows: 12, paired_sessions: 4 }, control: { rank_ic: 0.01, rank_icir: 0.2 }, variant: { rank_ic: 0.03, rank_icir: 0.4 }, variant_minus_control: { rank_ic: 0.02 }, reason: null },
        '5d': { sample: { paired_rows: 8, paired_sessions: 2 }, control: { rank_ic: 0.0, rank_icir: 0.1 }, variant: { rank_ic: 0.01, rank_icir: 0.2 }, variant_minus_control: { rank_ic: 0.01 }, reason: 'No common session' },
      } },
    },
  ];
  bridge.show = { ...bridge.show, turns: TWO_TURNS, evaluations };
  await controller.openSession('s1');
  const prefs = tempFile();
  const { instance: app } = renderApp(controller, prefs, { columns: 160 });
  await tick();
  let frame = app.lastFrame() ?? '';
  let flat = plain(frame);
  assert.match(flat, /EXPERIMENTS\s+3/);
  assert.match(flat, /EVALUATION e1/);
  assert.match(flat, /结果不可用：Published evaluation artifact is missing/);
  assert.match(flat, /Control/);
  assert.match(flat, /Variant/);

  // Ctrl+B toggles wide Inspector closed and open again (with focus).
  await key(app, '\u0002');
  assert.doesNotMatch(app.lastFrame() ?? '', /EXPERIMENTS\s+3/);
  await key(app, '\u0002');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /EXPERIMENTS\s+3/);
  assert.match(frame, /↑↓ Select · Enter Run \/ Retry \/ Details/);

  // Move to failed e2 and retry.
  await key(app, '\u001b[B');
  await tick(20);
  frame = app.lastFrame() ?? '';
  assert.match(plain(frame), /Simulated evaluation failure/);
  await key(app, '\r', 20);
  assert.equal(bridge.calls.at(-1)?.method, 'retry_evaluation');
  assert.equal(bridge.calls.at(-1)?.params.evaluationId, 'e2');
  bridge.show = {
    ...bridge.show,
    evaluations: evaluations.map((item) => item.evaluation_id === 'e2'
      ? { ...item, status: 'completed', result: evaluations[2]!.result }
      : item),
  };
  bridge.emit({ event: 'evaluation_finished', evaluationId: 'e2', result: { evaluation_id: 'e2' } as never });
  await tick(30);
  await tick(30);
  frame = app.lastFrame() ?? '';
  flat = plain(frame);
  assert.match(flat, /completed/);
  assert.match(flat, /e1 unavailable/);
  assert.match(flat, /Sample 12 rows · 4 sessions/);
  assert.match(flat, /No common session/);

  // Move to completed e3, open detail and close back to Inspector focus.
  await key(app, '\u001b[B');
  await key(app, '\r', 30);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /EVALUATION DETAIL/);
  assert.match(frame, /Sample 12 rows · 4 sessions/);
  assert.match(frame, /No common session/);
  assert.match(frame, /evaluations\/e3\/result\.json/);
  await key(app, '\u001b', 80);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /EXPERIMENTS\s+3/);
  assert.match(frame, /INSPECTOR\s+Focus/);

  // Narrow columns 80 opens full Inspector overlay; Esc closes.
  app.rerender(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('quiet-quant')}
      prefsPath={prefs}
      env={{ TERM: 'xterm-256color', XDG_CONFIG_HOME: join(prefs, '..') }}
      columns={80}
    />,
  );
  await tick();
  await key(app, '\u0002');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /INSPECTOR\s+Standalone/);
  assert.match(frame, /EXPERIMENTS\s+3/);
  await key(app, '\u001b', 80);
  assert.doesNotMatch(app.lastFrame() ?? '', /INSPECTOR\s+Standalone/);
});

test('responsive resize preserves draft, handles CJK and too-small placeholder', async () => {
  const { bridge, controller } = setup();
  bridge.show = {
    ...bridge.show,
    scope: { universe: '这是一个非常长的中文股票池名称用于测试截断和宽度适配', as_of: '2023-01-10' },
    turns: [{ id: 1, prompt: '中文问题', answer: '中文回答 '.repeat(40), status: 'completed', events: [] }],
  };
  await controller.openSession('s1');
  const prefs = tempFile();
  const app = render(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('alpha-night')}
      prefsPath={prefs}
      env={{ TERM: 'xterm-256color' }}
      columns={120}
    />,
  );
  await tick();
  assert.match(app.lastFrame() ?? '', /EXPERIMENTS\s+0/);
  await type(app, '保留草稿');
  const rerender = (columns: number) => app.rerender(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('alpha-night')}
      prefsPath={prefs}
      env={{ TERM: 'xterm-256color' }}
      columns={columns}
    />,
  );
  rerender(80);
  await tick();
  assert.doesNotMatch(app.lastFrame() ?? '', /EXPERIMENTS\s+0/);
  assert.match(app.lastFrame() ?? '', /保留草稿/);
  rerender(40);
  await tick();
  assert.match(app.lastFrame() ?? '', /保留草稿/);
  assert.match(app.lastFrame() ?? '', /…/);
  assert.doesNotMatch(app.lastFrame() ?? '', /非常长的中文股票池名称用于测试截断和宽度适配/);
  rerender(24);
  await tick();
  assert.match(app.lastFrame() ?? '', /终端过小/);
  assert.doesNotMatch(app.lastFrame() ?? '', /保留草稿/);
  rerender(100);
  await tick();
  assert.match(app.lastFrame() ?? '', /保留草稿/);
  assert.match(app.lastFrame() ?? '', /中文回答/);
});

test('overlays, slash commands, help and theme persistence keep keys exclusive', async () => {
  const { bridge, controller } = setup();
  bridge.show = { ...bridge.show, turns: TWO_TURNS };
  await controller.openSession('s1');
  const prefs = tempFile();
  const selectedThemes: string[] = [];
  const { instance: app } = renderApp(controller, prefs, {
    columns: 80,
    onThemeChange: (theme: { name: string }) => selectedThemes.push(theme.name),
  });
  await tick();
  await key(app, '?');
  assert.match(app.lastFrame() ?? '', /AlphaX 研究终端帮助/);
  assert.match(app.lastFrame() ?? '', /\/sessions/);
  assert.match(app.lastFrame() ?? '', /Ctrl\+B/);
  await key(app, '\u001b', 80);
  assert.doesNotMatch(app.lastFrame() ?? '', /AlphaX 研究终端帮助/);

  await type(app, 'draft');
  assert.match(app.lastFrame() ?? '', /draft/);
  for (let i = 0; i < 5; i += 1) await key(app, '\u007f', 1);
  await type(app, '/theme');
  await key(app, '\r');
  assert.match(app.lastFrame() ?? '', /主题/);
  await key(app, '\u001b[B');
  await key(app, '\r', 30);
  assert.deepEqual(selectedThemes, ['ansi']);
  assert.match(readFileSync(prefs, 'utf8'), /"theme": "ansi"/);
  assert.match(app.lastFrame() ?? '', /已切换主题：ansi/);

  for (const [command, openPattern, closePattern] of [
    ['/branch', /↑\/↓ 选择分支/ , /↑\/↓ 选择分支/],
    ['/new', /新建研究会话/, /新建研究会话/],
    ['/evals', /INSPECTOR\s+Standalone/, /INSPECTOR\s+Standalone/],
    ['/help', /AlphaX 研究终端帮助/, /AlphaX 研究终端帮助/],
  ] as const) {
    await type(app, command);
    await key(app, '\r', 30);
    assert.match(app.lastFrame() ?? '', openPattern);
    await key(app, '\u001b', 80);
    assert.doesNotMatch(app.lastFrame() ?? '', closePattern);
  }

  await type(app, '/unknown-command');
  await key(app, '\r');
  const sendCall = bridge.calls.filter((call) => call.method === 'send').at(-1);
  assert.equal(sendCall?.params.prompt, '/unknown-command');
  bridge.emit({ event: 'turn_finished', requestId: controller.activeRequestId!, result: { status: 'completed', answer: 'ok' } });
  await tick(40);

  await type(app, '/sessions');
  await key(app, '\r');
  await tick(30);
  assert.match(app.lastFrame() ?? '', /AlphaX/);
  assert.match(app.lastFrame() ?? '', /START RESEARCH/);
});

test('long session tail window, tool details, recovery and ctrl+r refresh', async () => {
  const { bridge, controller } = setup();
  const turns = Array.from({ length: 10 }, (_, index) => ({
    id: index + 1,
    prompt: `prompt-${index}`,
    answer: `answer-${index}`,
    status: 'completed',
    events: index === 9 ? [
      { id: 1, kind: 'tool_started', data: { id: 'c1', name: 'list_features', arguments: '{}' } },
      { id: 2, kind: 'tool_finished', data: { id: 'c1', name: 'list_features', output: { ok: true, result: { x: 1 } } } },
    ] : [],
  }));
  bridge.show = { ...bridge.show, turns };
  await controller.openSession('s1');
  const prefs = tempFile();
  const { instance: app } = renderApp(controller, prefs, { columns: 100, tailTurns: 3 });
  await tick();
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /已折叠 7 个更早轮次/);
  assert.match(frame, /answer-9/);
  assert.match(frame, /answer-7/);
  assert.doesNotMatch(frame, /answer-6/);
  assert.match(frame, /✓ list_features/);
  assert.doesNotMatch(frame, /args\s+\{\}/);
  await key(app, '\u0005');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /已折叠 4 个更早轮次/);
  assert.match(frame, /answer-4/);
  await key(app, '\u000f');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /args\s+\{\}/);
  assert.match(frame, /out\s+\{"x":1\}/);
  await key(app, '\u000f');
  assert.doesNotMatch(app.lastFrame() ?? '', /args\s+\{\}/);

  bridge.lastError = '会话被其他进程占用，无法恢复或写入：Another process is already writing';
  const refreshCallsBefore = bridge.calls.filter((call) => call.method === 'refresh').length;
  await type(app, '/refresh');
  await key(app, '\r', 40);
  assert.equal(bridge.calls.filter((call) => call.method === 'refresh').length, refreshCallsBefore + 1);
  assert.match(app.lastFrame() ?? '', /会话被其他进程占用/);
  bridge.show = {
    ...bridge.show,
    turns: [
      ...turns.slice(0, 9),
      { id: 10, prompt: 'stale', answer: null, status: 'interrupted', reason: 'Previous process ended before committing a reply', events: [] },
    ],
  };
  bridge.lastError = null;
  await type(app, '/refresh');
  await key(app, '\r', 40);
  await tick(30);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Interrupted/);
  assert.match(frame, /Previous process ended before committing a reply/);
  assert.match(frame, /Ctrl\+R/);
});
