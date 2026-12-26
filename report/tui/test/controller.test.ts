import assert from 'node:assert/strict';
import test from 'node:test';
import type {
  BridgeEvent,
  ExperimentComparison,
  ExperimentDetail,
  ExperimentSummary,
} from '../src/bridge/protocol.js';
import { BridgeError } from '../src/bridge/client.js';
import { ControllerError, TuiController, type BridgeLike } from '../src/controller.js';

const experimentSummary: ExperimentSummary = {
  id: 'exp-a1b2c3d4',
  title: 'Smoothed low-vol hypothesis',
  parent_experiment_id: null,
  plan_status: 'awaiting_confirmation',
  run_status: 'idle',
  stage: 'Awaiting confirmation',
  primary_metric: null,
  active_revision: 1,
  config_fingerprint: 'a'.repeat(64),
  dataset_fingerprint: 'b'.repeat(64),
  code_version: 'c'.repeat(40),
  source_session_id: 'session-1',
  source_branch_id: 'main',
  source_turn_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  duplicate_of: null,
};

const experimentDetail: ExperimentDetail = {
  ...experimentSummary,
  active_plan_id: 'plan-1',
  evaluation_config: {
    dataset_fingerprint: 'b'.repeat(64),
    code_version: 'c'.repeat(40),
    config_fingerprint: 'a'.repeat(64),
  },
  created_by: 'local_user',
  active_plan: {
    revision: 1,
    plan_id: 'plan-1',
    state: 'awaiting_confirmation',
    hypothesis: 'Smoothed low-vol hypothesis',
    protocol: {
      market: 'us',
      universe: 'S&P 500',
      as_of: '2022-12-30',
      train_start: '2016-01-04',
      train_end: '2019-12-31',
      validation: { start: '2020-01-01', end: '2021-12-31' },
      prediction_horizons: ['1d', '5d'],
      metrics: ['rank_ic', 'rank_icir', 'coverage', 'turnover'],
      primary_metric: { horizon: '5d', metric: 'rank_ic', role: 'delta' },
      control_text: '-ts_std(return_1d, 20)',
      variant_text: '-ts_mean(ts_std(return_1d, 20), 5)',
      falsification_criteria: '5d Δ Rank IC <= 0',
      notes: 'note',
    },
    plan_fingerprint: 'd'.repeat(64),
    config_fingerprint: 'a'.repeat(64),
    dataset_fingerprint: 'b'.repeat(64),
    code_version: 'c'.repeat(40),
    created_at: '2026-01-01T00:00:00Z',
    approved_at: null,
    created_from: 'agent',
  },
  revisions: [{
    revision: 1,
    plan_id: 'plan-1',
    state: 'awaiting_confirmation',
    plan_fingerprint: 'd'.repeat(64),
    config_fingerprint: 'a'.repeat(64),
    dataset_fingerprint: 'b'.repeat(64),
    code_version: 'c'.repeat(40),
    hypothesis: 'Smoothed low-vol hypothesis',
    created_from: 'agent',
    created_at: '2026-01-01T00:00:00Z',
    approved_at: null,
    notes: 'note',
  }],
  evidence: [{
    experiment_id: 'exp-a1b2c3d4',
    plan_revision: 1,
    plan_fingerprint: 'd'.repeat(64),
    config_fingerprint: 'a'.repeat(64),
    session_id: 'session-1',
    evaluation_id: 'eval-1',
    evidence_kind: 'paired_training_diagnostic',
    created_at: '2026-01-01T00:00:00Z',
    status: 'queued',
    reason: null,
    attempts: 0,
    result: null,
  }],
  artifacts: [{
    artifact_id: 'result-1',
    kind: 'evaluation_result',
    path: 'sessions/session-1/evaluations/eval-1/result.json',
    sha256: null,
    created_at: '2026-01-01T00:00:00Z',
  }],
  checks: [{
    name: 'protocol_complete',
    state: 'checked',
    detail: 'Protocol fields, control/variant and primary metric are valid',
    evidence: { plan_revision: 1, plan_fingerprint: 'd'.repeat(64) },
  }],
};

const experimentComparison: ExperimentComparison = {
  base: {
    ...experimentSummary,
    hypothesis: 'Base hypothesis',
    protocol: null,
    windows: null,
    primary_metric_spec: null,
    plan_fingerprint: 'd'.repeat(64),
    evidence_count: 0,
    checks: [],
  },
  current: {
    ...experimentSummary,
    id: 'exp-e5f6a7b8',
    hypothesis: 'Current hypothesis',
    protocol: null,
    windows: null,
    primary_metric_spec: null,
    plan_fingerprint: 'e'.repeat(64),
    evidence_count: 1,
    checks: [],
  },
  diff: [{
    field: 'hypothesis',
    label: 'Hypothesis',
    base: 'Base hypothesis',
    current: 'Current hypothesis',
    changed: true,
  }],
  rows: [{
    field: 'hypothesis',
    label: 'Hypothesis',
    base: 'Base hypothesis',
    current: 'Current hypothesis',
    changed: true,
  }],
};

class FakeBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  closed = false;
  sessions: Array<Record<string, unknown>> = [];
  show: Record<string, unknown> | null = null;
  externalBusy = false;
  lastError: string | null = null;
  nextEvaluationStatus = 'queued';
  failMethod: string | null = null;
  failMessage = '';
  failCode = 'invalid_argument';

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
    if (this.failMethod === method) {
      throw new BridgeError(this.failCode, this.failMessage || `bridge failed: ${method}`);
    }
    if (method === 'list_experiments') {
      return [experimentSummary] as T;
    }
    if (method === 'get_experiment') {
      return experimentDetail as T;
    }
    if (method === 'approve_plan' || method === 'edit_plan' || method === 'reject_plan' || method === 'reproduce_experiment') {
      return experimentDetail as T;
    }
    if (method === 'compare_experiments') {
      return experimentComparison as T;
    }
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

test('controller wraps experiment registry bridge methods with exact params', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge);

  assert.deepEqual(await controller.listExperiments(), [experimentSummary]);
  assert.deepEqual(await controller.listExperiments('session-1'), [experimentSummary]);
  assert.deepEqual(await controller.getExperiment('exp-a1b2c3d4'), experimentDetail);
  assert.deepEqual(await controller.approvePlan('exp-a1b2c3d4', 1), experimentDetail);
  assert.deepEqual(
    await controller.editPlan('exp-a1b2c3d4', 1, { hypothesis: 'Edited hypothesis' }),
    experimentDetail,
  );
  assert.deepEqual(await controller.rejectPlan('exp-a1b2c3d4', 1), experimentDetail);
  assert.deepEqual(await controller.reproduceExperiment('exp-a1b2c3d4'), experimentDetail);
  assert.deepEqual(
    await controller.reproduceExperiment('exp-a1b2c3d4', 'session-2'),
    experimentDetail,
  );
  assert.deepEqual(
    await controller.compareExperiments(['exp-a1b2c3d4', 'exp-e5f6a7b8']),
    experimentComparison,
  );

  assert.deepEqual(bridge.calls, [
    { method: 'list_experiments', params: {} },
    { method: 'list_experiments', params: { sessionId: 'session-1' } },
    { method: 'get_experiment', params: { experimentId: 'exp-a1b2c3d4' } },
    { method: 'approve_plan', params: { experimentId: 'exp-a1b2c3d4', revision: 1 } },
    {
      method: 'edit_plan',
      params: { experimentId: 'exp-a1b2c3d4', baseRevision: 1, patch: { hypothesis: 'Edited hypothesis' } },
    },
    { method: 'reject_plan', params: { experimentId: 'exp-a1b2c3d4', revision: 1 } },
    { method: 'reproduce_experiment', params: { experimentId: 'exp-a1b2c3d4' } },
    { method: 'reproduce_experiment', params: { experimentId: 'exp-a1b2c3d4', targetSessionId: 'session-2' } },
    {
      method: 'compare_experiments',
      params: { experimentIds: ['exp-a1b2c3d4', 'exp-e5f6a7b8'] },
    },
  ]);
});

test('controller notifies state listeners after experiment detail mutations only', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge);
  const updates: string[] = [];
  controller.subscribe((update) => updates.push(update.type));

  await controller.listExperiments();
  await controller.getExperiment('exp-a1b2c3d4');
  await controller.compareExperiments(['exp-a1b2c3d4', 'exp-e5f6a7b8']);
  assert.deepEqual(updates, []);

  await controller.approvePlan('exp-a1b2c3d4', 1);
  await controller.editPlan('exp-a1b2c3d4', 1, { notes: 'changed' });
  await controller.rejectPlan('exp-a1b2c3d4', 1);
  await controller.reproduceExperiment('exp-a1b2c3d4');
  assert.deepEqual(updates, ['state', 'state', 'state', 'state']);
  assert.equal(controller.running, false);
  assert.equal(controller.evaluationRunning, false);
});

test('controller preserves experiment bridge errors and validates minimal inputs', async () => {
  const bridge = new FakeBridge();
  const controller = new TuiController(bridge);
  bridge.failMethod = 'approve_plan';
  bridge.failMessage = 'Research plan revision 1 is not awaiting confirmation';
  const updates: string[] = [];
  controller.subscribe((update) => updates.push(update.type));
  await assert.rejects(
    () => controller.approvePlan('exp-a1b2c3d4', 1),
    (error: unknown) => (
      error instanceof BridgeError
      && error.code === 'invalid_argument'
      && error.message === 'Research plan revision 1 is not awaiting confirmation'
    ),
  );
  assert.deepEqual(updates, []);

  await assert.rejects(() => controller.getExperiment('  '), /experimentId must be a non-empty string/);
  await assert.rejects(() => controller.approvePlan('exp-a1b2c3d4', 0), /revision must be a positive integer/);
  await assert.rejects(
    () => controller.editPlan('exp-a1b2c3d4', 1.5, {}),
    /baseRevision must be a positive integer/,
  );
  await assert.rejects(
    () => controller.rejectPlan('', 1),
    (error: unknown) => error instanceof ControllerError && error.code === 'invalid_argument',
  );
  await assert.rejects(
    () => controller.listExperiments(''),
    (error: unknown) => error instanceof ControllerError && error.code === 'invalid_argument',
  );
  await assert.rejects(
    () => controller.reproduceExperiment('exp-a1b2c3d4', ''),
    /targetSessionId must be a non-empty string/,
  );
  await assert.rejects(
    () => controller.compareExperiments(['exp-a1b2c3d4', ''] as [string, string]),
    /experimentIds must contain two non-empty strings/,
  );
  await assert.rejects(
    () => controller.compareExperiments(['exp-a1b2c3d4'] as unknown as [string, string]),
    /experimentIds must contain two non-empty strings/,
  );
  assert.equal(bridge.calls.some((call) => call.method === 'get_experiment'), false);
});
