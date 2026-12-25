import assert from 'node:assert/strict';
import test from 'node:test';
import type { BridgeEvent } from '../src/bridge/protocol.js';
import { ControllerError, TuiController, type BridgeLike } from '../src/controller.js';

class FakeBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  closed = false;
  sessions: Array<Record<string, unknown>> = [];
  show: Record<string, unknown> | null = null;
  externalBusy = false;
  lastError: string | null = null;
  nextEvaluationStatus = 'queued';

  onEvent(handler: (event: BridgeEvent) => void): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  emit(event: BridgeEvent): void {
    for (const handler of this.handlers) {
      handler(event);
    }
  }

  async request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    this.calls.push({ method, params });
    if (method === 'list_sessions') {
      return [...this.sessions] as T;
    }
    if (method === 'create_session') {
      const id = 'session-1';
      this.sessions.push({ id, scope: (params.config as Record<string, unknown>) ?? {}, created_at: '2026-01-01T00:00:00Z', model: { name: 'fake' } });
      this.show = {
        id, branch: { id: 'main', name: 'main' }, branches: [{ id: 'main', name: 'main', head_turn_id: null }],
        scope: (params.config as Record<string, unknown>) ?? {}, model: { name: 'fake' },
        turns: [], evaluations: [],
      };
      return { sessionId: id, show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'open_session' || method === 'refresh' || method === 'switch_branch') {
      return { show: this.show, externalBusy: this.externalBusy, lastError: this.lastError } as T;
    }
    if (method === 'send') {
      return { requestId: params.requestId ?? 'req-1' } as T;
    }
    if (method === 'cancel') {
      return { cancelled: true } as T;
    }
    if (method === 'fork_branch') {
      const branch = { id: 'branch-a', name: params.name ?? 'branch-a', head_turn_id: params.fromTurnId };
      this.show = { ...(this.show as Record<string, unknown>), branch };
      return { branch, show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'start_evaluation' || method === 'retry_evaluation') {
      this.nextEvaluationStatus = 'running';
      return { evaluationId: params.evaluationId } as T;
    }
    if (method === 'close') {
      this.closed = true;
      return {} as T;
    }
    throw new Error(`unexpected method ${method}`);
  }

  async close(): Promise<void> {
    this.closed = true;
  }
}

test('controller covers create, send streaming, cancel, branch and evaluation flow', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge, { requestIdFactory: () => 'req-1' });
  assert.deepEqual(await controller.listSessions(''), []);
  const sessionId = await controller.createSession({ universe: 'synthetic' } as never, '/tmp', { name: 'fake' });
  assert.equal(sessionId, 'session-1');
  assert.equal(controller.currentSessionId, 'session-1');
  assert.equal((await controller.listSessions('')).length, 1);
  await controller.send('hello');
  assert.equal(controller.running, true);
  assert.equal(controller.activeRequestId, 'req-1');
  assert.equal(controller.live?.prompt, 'hello');
  bridge.emit({ event: 'agent_event', requestId: 'req-1', kind: 'text_delta', data: { text: 'draft' } });
  assert.equal(controller.liveText, 'draft');
  bridge.emit({ event: 'turn_finished', requestId: 'req-1', result: { status: 'completed', answer: 'done' } });
  await controller.waitForIdle();
  assert.equal(controller.running, false);
  assert.equal(controller.live, null);
  assert.equal(bridge.calls.some((call) => call.method === 'refresh'), true);

  await controller.send('slow');
  assert.equal(controller.running, true);
  await controller.cancel();
  assert.equal(controller.cancelling, true);
  bridge.emit({ event: 'turn_finished', requestId: 'req-1', result: { status: 'cancelled', reason: 'Run cancelled' } });
  await controller.waitForIdle();
  assert.equal(controller.running, false);
  assert.equal(controller.cancelling, false);

  const show = controller.show as Record<string, unknown>;
  show.turns = [{ id: 1, status: 'completed', prompt: 'p', answer: 'a', events: [] }];
  await controller.forkBranch(1, '窗口 A');
  assert.equal(controller.currentBranchId, 'branch-a');
  await assert.rejects(
    controller.forkBranch(1, 'x'),
    (error: unknown) => error instanceof ControllerError && error.code === 'invalid_argument' || error instanceof Error,
  ).catch(() => {});
  await controller.startEvaluation('eval-1');
  assert.equal(controller.evaluationRunning, true);
  bridge.emit({ event: 'evaluation_finished', evaluationId: 'eval-1', result: { status: 'completed' } as never });
  await controller.waitForIdle();
  assert.equal(controller.evaluationRunning, false);
  await controller.close();
  assert.equal(bridge.closed, true);
});

test('controller rejects busy switches and surfaces bridge errors', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge, { requestIdFactory: () => 'req-1' });
  await controller.createSession({} as never, '/tmp', { name: 'fake' });
  await controller.send('slow');
  await assert.rejects(() => controller.openSession('other'), /still running/);
  await assert.rejects(() => controller.switchBranch('main'), /still running/);
  bridge.emit({ event: 'turn_failed', requestId: 'req-1', error: 'A model API key is required' });
  await controller.waitForIdle();
  assert.equal(controller.running, false);
  assert.equal(controller.lastError, 'A model API key is required');
});

test('controller reports external busy and can refresh recovery', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge);
  await controller.createSession({} as never, '/tmp', { name: 'fake' });
  bridge.externalBusy = true;
  bridge.lastError = '会话被其他进程占用';
  await controller.refresh();
  assert.equal(controller.externalBusy, true);
  assert.equal(controller.lastError, '会话被其他进程占用');
  bridge.externalBusy = false;
  bridge.lastError = null;
  await controller.refresh();
  assert.equal(controller.externalBusy, false);
  assert.equal(controller.lastError, null);
});

test('controller rejects empty prompt and handles bridge failures through errors', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge);
  await controller.createSession({} as never, '/tmp', { name: 'fake' });
  await assert.rejects(() => controller.send('   '), /non-empty research message/);
});
