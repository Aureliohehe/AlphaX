import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { render, cleanup } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import type { BridgeEvent } from '../src/bridge/protocol.js';
import { TuiController, type BridgeLike } from '../src/controller.js';
import { AlphaXTuiApp } from '../src/app.js';
import { getTheme } from '../src/theme.js';

const tick = () => new Promise<void>((resolve) => setImmediate(resolve));
const tempRoots: string[] = [];

function presetFixture(): string {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-preset-'));
  tempRoots.push(root);
  const processed = join(root, 'quant-method', 'machine-learn', 'data', 'processed');
  mkdirSync(processed, { recursive: true });
  writeFileSync(join(processed, 'sp500_features_label_dates.csv.gz'), '');
  writeFileSync(
    join(processed, 'sp500_xnys_xcal_4_13_3.csv'),
    'date\n2016-01-04\n2022-12-30\n',
  );
  return root;
}

class FakeBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  closed = false;
  sessions: Array<Record<string, unknown>> = [];
  show: Record<string, unknown> | null = null;
  nextCreateError: string | null = null;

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
    if (method === 'create_session') {
      if (this.nextCreateError) {
        const message = this.nextCreateError;
        this.nextCreateError = null;
        throw new Error(message);
      }
      const id = 'session-new';
      this.show = {
        id,
        branch: { id: 'main', name: 'main', head_turn_id: null },
        branches: [{ id: 'main', name: 'main', head_turn_id: null }],
        scope: { universe: (params.config as Record<string, unknown>).universe ?? 'synthetic', as_of: '2023-01-10' },
        model: { name: 'fake-model' },
        turns: [],
        evaluations: [],
      };
      return { sessionId: id, show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'open_session' || method === 'refresh' || method === 'switch_branch') {
      return { show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'send') return { requestId: params.requestId } as T;
    if (method === 'cancel') return { cancelled: true } as T;
    if (method === 'fork_branch') {
      const branch = { id: 'branch-a', name: params.name ?? 'branch', head_turn_id: params.fromTurnId };
      this.show = { ...(this.show as Record<string, unknown>), branch };
      return { branch, show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'start_evaluation' || method === 'retry_evaluation') return { evaluationId: params.evaluationId } as T;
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

function fixture() {
  const bridge = new FakeBridge();
  let requestId = 0;
  const controller = new TuiController(bridge, { requestIdFactory: () => `req-${++requestId}` });
  return { bridge, controller };
}

function renderApp(controller: TuiController, props: Record<string, unknown> = {}) {
  return render(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('alpha-night')}
      prefsPath="/tmp/alphax-tui-test-prefs.json"
      env={{ TERM: 'xterm-256color' }}
      {...props}
    />,
  );
}

async function type(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick();
  }
}

async function key(instance: ReturnType<typeof render>, value: string, wait = 15) {
  instance.stdin.write(value);
  await new Promise<void>((resolve) => setTimeout(resolve, wait));
}

test.afterEach(() => {
  cleanup();
  for (const root of tempRoots.splice(0)) {
    rmSync(root, { recursive: true, force: true });
  }
});

test('empty home shows header, store and new-session guidance', async () => {
  const { bridge, controller } = fixture();
  const app = renderApp(controller);
  await tick();
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /◈/);
  assert.match(frame, /AlphaX/);
  assert.match(frame, /quantitative research/);
  assert.match(frame, /A workspace for quantitative discovery\./);
  assert.match(frame, /▄███▄/);
  assert.match(frame, /\/tmp\/research-local/);
  assert.match(frame, /START RESEARCH/);
  assert.match(frame, /Discover new alpha factors/);
  assert.match(frame, /Describe your research question/);
  app.unmount();
  await tick();
  assert.equal(bridge.closed, true);
});

test('home lists sessions, filters by typing and opens selected with Enter', async () => {
  const { bridge, controller } = fixture();
  bridge.sessions = [
    { id: 'a1', scope: { universe: 'alpha-one', as_of: '2023-01-10' }, created_at: '2026-01-01T00:00:00Z', model: { name: 'm' } },
    { id: 'b2', scope: { universe: 'beta-two', as_of: '2023-02-10' }, created_at: '2026-01-02T00:00:00Z', model: { name: 'm' } },
  ];
  bridge.show = {
    id: 'b2',
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { universe: 'beta-two', as_of: '2023-02-10' },
    model: { name: 'm' },
    turns: [{ id: 1, prompt: 'hello', answer: 'world', status: 'completed', events: [] }],
    evaluations: [],
  };
  const app = renderApp(controller);
  await tick();
  await tick();
  // Welcome stays stable even after sessions load; Tab opens the saved session list.
  assert.match(app.lastFrame() ?? '', /START RESEARCH/);
  assert.match(app.lastFrame() ?? '', /Tab Sessions \(2\)|Tab Sessions/);
  await key(app, '\t', 20);
  assert.match(app.lastFrame() ?? '', /beta-two/);
  assert.match(app.lastFrame() ?? '', /alpha-one/);
  await type(app, 'beta');
  assert.match(app.lastFrame() ?? '', /beta-two/);
  assert.doesNotMatch(app.lastFrame() ?? '', /alpha-one/);
  app.stdin.write('\r');
  await tick();
  await tick();
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /beta-two/);
  assert.match(frame, /hello/);
  assert.match(frame, /world/);
  app.unmount();
});

test('new session quick start validates errors and creates with built-in defaults', async () => {
  const { bridge, controller } = fixture();
  const app = renderApp(controller, { presetRoot: presetFixture() });
  await tick();
  app.stdin.write('\u000e');
  await tick();
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /新建研究会话/);
  assert.match(frame, /快速开始/);
  assert.match(frame, /S&P 500/);
  assert.match(frame, /2016-01-04 → 2022-12-30/);
  assert.match(frame, /Enter 直接创建/);

  // Advanced settings are prefilled and Esc returns to quick start.
  app.stdin.write('a');
  await tick();
  frame = app.lastFrame() ?? '';
  assert.match(frame, /高级设置/);
  assert.match(frame, /S&P 500/);
  assert.match(frame, /2022-12-30/);
  app.stdin.write('\u001b');
  await tick();

  bridge.nextCreateError = 'train_start <= train_end <= as_of';
  app.stdin.write('\r');
  await tick();
  await tick();
  assert.match(app.lastFrame() ?? '', /新建研究会话/);
  assert.match(app.lastFrame() ?? '', /train_start/);

  // Next submit succeeds with the detected preset.
  app.stdin.write('\r');
  await tick();
  await tick();
  frame = app.lastFrame() ?? '';
  assert.match(frame, /S&P 500/);
  assert.equal(controller.currentSessionId, 'session-new');
  const call = bridge.calls.filter((item) => item.method === 'create_session').at(-1)!;
  const config = call.params.config as Record<string, string>;
  assert.equal(config.market, 'us');
  assert.equal(config.universe, 'S&P 500');
  assert.equal(config.as_of, '2022-12-30');
  assert.equal(config.train_start, '2016-01-04');
  assert.equal(config.train_end, '2022-12-30');
  assert.match(config.panel, /sp500_features_label_dates\.csv\.gz$/);
  assert.match(config.calendar, /sp500_xnys_xcal_4_13_3\.csv$/);
  assert.deepEqual(call.params.model, { name: 'deepseek-flash', baseUrl: '' });
  app.unmount();
});

test('advanced new session can override fields before creating', async () => {
  const { bridge, controller } = fixture();
  const app = renderApp(controller, { presetRoot: presetFixture() });
  await tick();
  app.stdin.write('\u000e');
  await tick();
  app.stdin.write('a');
  await tick();
  // Fields: market, universe, panel, calendar, as_of, train_start, train_end, memory_db, model, base_url
  for (let index = 0; index < 8; index += 1) {
    app.stdin.write('\t');
    await tick();
  }
  // Clear the prefilled default model and type a custom one.
  for (let index = 0; index < 16; index += 1) {
    app.stdin.write('\u007f');
    await tick();
  }
  await type(app, 'fake-model');
  app.stdin.write('\r');
  await tick();
  await tick();
  const call = bridge.calls.filter((item) => item.method === 'create_session').at(-1)!;
  assert.equal((call.params.model as Record<string, unknown>).name, 'fake-model');
  assert.equal((call.params.config as Record<string, unknown>).universe, 'S&P 500');
  app.unmount();
});

test('welcome keeps brand center on short narrow terminals with compact emblem', async () => {
  const { controller } = fixture();
  const app = renderApp(controller, { columns: 80, rows: 24 });
  await tick();
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /A workspace for quantitative discovery\./);
  assert.match(frame, /▄███▄/);
  assert.match(frame, /START RESEARCH/);
  assert.doesNotMatch(frame, /▄█▀   ▀█▄/);
  app.unmount();
});

test('missing built-in data degrades to explicit guidance in quick start and welcome', async () => {
  const emptyRoot = mkdtempSync(join(tmpdir(), 'alphax-tui-empty-preset-'));
  tempRoots.push(emptyRoot);
  const { bridge, controller } = fixture();
  const app = renderApp(controller, { presetRoot: emptyRoot });
  await tick();
  await key(app, '\u000e');
  await tick();
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /快速开始/);
  assert.match(frame, /未检测到内置数据/);
  assert.match(frame, /按 a 打开高级设置/);
  await key(app, 'a');
  await tick();
  frame = app.lastFrame() ?? '';
  assert.match(frame, /高级设置/);
  await key(app, '\u001b', 40);
  await tick();
  assert.match(app.lastFrame() ?? '', /快速开始/);
  await key(app, '\u001b', 40);
  await tick();
  await key(app, '\r', 40);
  await tick();
  frame = app.lastFrame() ?? '';
  assert.match(frame, /未检测到内置数据/);
  assert.match(frame, /未检测到内置 S&P 500 数据文件/);
  assert.equal(controller.currentSessionId, null);
  assert.equal(bridge.calls.some((call) => call.method === 'create_session'), false);
  app.unmount();
});

test('welcome suggestions start research and custom shortcut opens quick start', async () => {
  const { bridge, controller } = fixture();
  const app = renderApp(controller, { presetRoot: presetFixture() });
  await tick();
  assert.match(app.lastFrame() ?? '', /Start Research|START RESEARCH/);
  await key(app, '\u000e');
  await tick();
  assert.match(app.lastFrame() ?? '', /快速开始/);
  await key(app, '\u001b', 80);
  assert.match(app.lastFrame() ?? '', /START RESEARCH/);

  // Move to second suggestion and start research; it creates the preset session and sends its prompt.
  await key(app, '\u001b[B', 20);
  await tick();
  await key(app, '\r', 20);
  await tick();
  await tick();
  const createCall = bridge.calls.find((call) => call.method === 'create_session');
  assert.ok(createCall);
  assert.equal((createCall!.params.config as Record<string, unknown>).universe, 'S&P 500');
  const sendCall = bridge.calls.find((call) => call.method === 'send');
  assert.match(String(sendCall?.params.prompt ?? ''), /比较低波动窗口 2 与窗口 5/);
  app.unmount();
});

test('welcome composer accepts a typed research question', async () => {
  const { bridge, controller } = fixture();
  const app = renderApp(controller, { presetRoot: presetFixture() });
  await tick();
  await type(app, 'find robust factors');
  assert.match(app.lastFrame() ?? '', /find robust factors/);
  await key(app, '\r', 20);
  await tick();
  await tick();
  assert.equal((bridge.calls.find((call) => call.method === 'create_session')?.params.config as Record<string, unknown>).universe, 'S&P 500');
  assert.equal(bridge.calls.find((call) => call.method === 'send')?.params.prompt, 'find robust factors');
  app.unmount();
});

test('session streams draft text, cancels and continues with next turn', async () => {
  const { bridge, controller } = fixture();
  bridge.show = {
    id: 's1',
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { universe: 'synthetic', as_of: '2023-01-10' },
    model: { name: 'fake-model' },
    turns: [],
    evaluations: [],
  };
  await controller.openSession('s1');
  const app = renderApp(controller);
  await tick();
  assert.match(app.lastFrame() ?? '', /还没有研究轮次/);
  await type(app, 'hello');
  app.stdin.write('\r');
  await tick();
  const request = controller.activeRequestId!;
  bridge.emit({ event: 'agent_event', requestId: request, kind: 'text_delta', data: { text: 'draft text' } });
  await tick();
  assert.match(app.lastFrame() ?? '', /draft text/);
  assert.match(app.lastFrame() ?? '', /运行中/);
  app.stdin.write('\u001b');
  await new Promise<void>((resolve) => setTimeout(resolve, 80));
  await tick();
  assert.equal(controller.cancelling, true);
  bridge.show = {
    ...(bridge.show as Record<string, unknown>),
    turns: [{ id: 1, prompt: 'hello', status: 'cancelled', reason: 'Run cancelled', events: [] }],
  };
  bridge.emit({ event: 'turn_finished', requestId: request, result: { status: 'cancelled', reason: 'Run cancelled' } });
  await tick();
  await tick();
  await tick();
  const frame = app.lastFrame() ?? '';
  assert.match(frame, /cancelled/);
  assert.match(frame, /Run cancelled/);
  // Next turn works.
  await type(app, 'next');
  app.stdin.write('\r');
  await tick();
  const nextRequest = controller.activeRequestId!;
  bridge.show = {
    ...(bridge.show as Record<string, unknown>),
    turns: [
      { id: 1, prompt: 'hello', status: 'cancelled', reason: 'Run cancelled', events: [] },
      { id: 2, prompt: 'next', status: 'completed', answer: 'next answer', events: [] },
    ],
  };
  bridge.emit({ event: 'turn_finished', requestId: nextRequest, result: { status: 'completed', answer: 'next answer' } });
  await tick();
  await tick();
  await tick();
  assert.match(app.lastFrame() ?? '', /next answer/);
  app.unmount();
});

test('model failure reason is visible in the session screen', async () => {
  const { bridge, controller } = fixture();
  bridge.show = {
    id: 's1',
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { universe: 'synthetic', as_of: '2023-01-10' },
    model: { name: 'fake-model' },
    turns: [],
    evaluations: [],
  };
  await controller.openSession('s1');
  const app = renderApp(controller);
  await tick();
  await type(app, 'fail');
  app.stdin.write('\r');
  await tick();
  const request = controller.activeRequestId!;
  bridge.emit({ event: 'turn_failed', requestId: request, error: 'A model API key is required' });
  await tick();
  await tick();
  assert.match(app.lastFrame() ?? '', /A model API key is required/);
  app.unmount();
});

test('widths 40, 80 and 120 show core session content without crashing', async () => {
  const { bridge, controller } = fixture();
  bridge.show = {
    id: 's1',
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { universe: 'synthetic', as_of: '2023-01-10' },
    model: { name: 'fake-model' },
    turns: [{ id: 1, prompt: 'p', answer: 'saved answer', status: 'completed', events: [] }],
    evaluations: [],
  };
  await controller.openSession('s1');
  for (const columns of [40, 80, 120]) {
    const app = renderApp(controller, { columns });
    await tick();
    const frame = app.lastFrame() ?? '';
    assert.match(frame, /synthetic/);
    assert.match(frame, /saved answer/);
    assert.match(frame, /输入研究问题/);
    assert.match(frame, /Idle/);
    app.unmount();
    await tick();
  }
});

test('ctrl+c clears draft, then double empty ctrl+c sends an interrupt/exit intent', async () => {
  const { bridge, controller } = fixture();
  bridge.show = {
    id: 's1',
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { universe: 'synthetic', as_of: '2023-01-10' },
    model: { name: 'fake-model' },
    turns: [],
    evaluations: [],
  };
  await controller.openSession('s1');
  const app = renderApp(controller);
  await tick();
  await type(app, 'draft');
  app.stdin.write('\u0003');
  await tick();
  assert.match(app.lastFrame() ?? '', /已清空草稿/);
  await tick();
  app.stdin.write('\u0003');
  await tick();
  assert.match(app.lastFrame() ?? '', /再按一次 Ctrl\+C 退出/);
  await tick();
  app.stdin.write('\u0003');
  await tick();
  await tick();
  app.unmount();
});

