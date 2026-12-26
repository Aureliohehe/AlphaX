import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { cleanup, render } from 'ink-testing-library';
import React from 'react';
import test from 'node:test';
import type {
  BridgeEvent,
  ExperimentDetail,
  ExperimentSummary,
  ResearchPlan,
  ShowData,
} from '../src/bridge/protocol.js';
import { TuiController, type BridgeLike } from '../src/controller.js';
import { AlphaXTuiApp } from '../src/app.js';
import { getTheme } from '../src/theme.js';
import { displayWidth } from '../src/layout.js';
import { lineText, plainLines, type StyledLine } from '../src/components/quant/lines.js';
import { buildSessionInspectorLines } from '../src/session/builders.js';

const tick = (ms = 0) => new Promise<void>((resolve) => setTimeout(resolve, ms));

const EXPERIMENT_ID = 'exp-await001';
const SESSION_ID = 's1';

const AWAITING_PLAN: ResearchPlan = {
  revision: 1,
  plan_id: 'plan-await001',
  state: 'awaiting_confirmation',
  hypothesis: 'Low volatility persists after controlling for reversal',
  protocol: {
    market: 'us',
    universe: 'S&P 500',
    as_of: '2024-01-01',
    train_start: '2018-01-01',
    train_end: '2021-12-31',
    validation: { start: '2022-01-01', end: '2022-12-31' },
    prediction_horizons: ['1d', '5d'],
    metrics: ['rank_ic', 'rank_icir'],
    primary_metric: { horizon: '5d', metric: 'rank_ic', role: 'delta' },
    control_text: 'ts_std(return_1d, 20)',
    variant_text: 'ts_mean(ts_std(return_1d, 20), 5)',
    falsification_criteria: 'Reject if 5d delta Rank IC <= 0',
    notes: 'Initial plan',
  },
  plan_fingerprint: 'planfp-1',
  config_fingerprint: 'configfp-1',
  dataset_fingerprint: 'datasetfp-1',
  code_version: 'abcdef123456',
  created_at: '2024-01-02T00:00:00Z',
  approved_at: null,
  created_from: 'agent',
};

function makeSummary(overrides: Partial<ExperimentSummary> = {}): ExperimentSummary {
  return {
    id: EXPERIMENT_ID,
    title: 'Low volatility plan',
    parent_experiment_id: null,
    plan_status: 'awaiting_confirmation',
    run_status: 'idle',
    stage: 'Awaiting confirmation',
    primary_metric: null,
    active_revision: 1,
    config_fingerprint: 'configfp-1',
    dataset_fingerprint: 'datasetfp-1',
    code_version: 'abcdef123456',
    source_session_id: SESSION_ID,
    source_branch_id: 'main',
    source_turn_id: null,
    created_at: '2024-01-02T00:00:00Z',
    updated_at: '2024-01-02T00:00:00Z',
    duplicate_of: null,
    ...overrides,
  };
}

function makeDetail(
  plan: ResearchPlan = AWAITING_PLAN,
  overrides: Partial<ExperimentDetail> = {},
): ExperimentDetail {
  const summary = makeSummary({
    plan_status: plan.state,
    active_revision: plan.revision,
    stage: plan.state === 'approved'
      ? 'Approved'
      : plan.state === 'rejected'
        ? 'Rejected'
        : 'Awaiting confirmation',
  });
  return {
    ...summary,
    active_plan_id: plan.plan_id,
    evaluation_config: { protocol: plan.protocol },
    created_by: 'local_user',
    active_plan: plan,
    revisions: [
      {
        revision: plan.revision,
        plan_id: plan.plan_id,
        state: plan.state,
        plan_fingerprint: plan.plan_fingerprint,
        config_fingerprint: plan.config_fingerprint,
        dataset_fingerprint: plan.dataset_fingerprint,
        code_version: plan.code_version,
        hypothesis: plan.hypothesis,
        created_from: plan.created_from,
        created_at: plan.created_at,
        approved_at: plan.approved_at,
        notes: plan.notes ?? plan.protocol.notes,
      },
    ],
    evidence: [],
    artifacts: [],
    checks: [
      {
        name: 'protocol_complete',
        state: 'checked',
        detail: 'Protocol fields are valid',
        evidence: {},
      },
      {
        name: 'evaluation_evidence',
        state: 'pending',
        detail: 'No completed evaluation evidence matches the active plan revision',
        evidence: {},
      },
    ],
    ...overrides,
  };
}

function makeShow(): ShowData {
  return {
    id: SESSION_ID,
    branch: { id: 'main', name: 'main', head_turn_id: null },
    branches: [{ id: 'main', name: 'main', head_turn_id: null }],
    scope: { market: 'us', universe: 'S&P 500', as_of: '2024-01-01' },
    model: { name: 'fake-model' },
    turns: [],
    evaluations: [],
  };
}

function detailToSummary(detail: ExperimentDetail): ExperimentSummary {
  return {
    id: detail.id,
    title: detail.title,
    parent_experiment_id: detail.parent_experiment_id,
    plan_status: detail.plan_status,
    run_status: detail.run_status,
    stage: detail.stage,
    primary_metric: detail.primary_metric,
    active_revision: detail.active_revision,
    config_fingerprint: detail.config_fingerprint,
    dataset_fingerprint: detail.dataset_fingerprint,
    code_version: detail.code_version,
    source_session_id: detail.source_session_id,
    source_branch_id: detail.source_branch_id,
    source_turn_id: detail.source_turn_id,
    created_at: detail.created_at,
    updated_at: detail.updated_at,
    duplicate_of: detail.duplicate_of,
  };
}

class ExperimentBridge implements BridgeLike {
  handlers = new Set<(event: BridgeEvent) => void>();
  calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  sessions: Array<Record<string, unknown>> = [];
  show: ShowData = makeShow();
  experiments: ExperimentSummary[] = [];
  details: Record<string, ExperimentDetail> = {};
  failOnce: Record<string, string> = {};
  closed = false;

  onEvent(handler: (event: BridgeEvent) => void): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  emit(event: BridgeEvent): void {
    for (const handler of this.handlers) handler(event);
  }

  seedAwaiting(): void {
    const detail = makeDetail();
    this.details[detail.id] = detail;
    this.experiments = [detailToSummary(detail)];
  }

  private requireDetail(id: string): ExperimentDetail {
    const detail = this.details[id];
    if (!detail) throw new Error(`Unknown experiment ${id}`);
    return detail;
  }

  private persist(detail: ExperimentDetail): void {
    this.details[detail.id] = detail;
    const summary = detailToSummary(detail);
    const index = this.experiments.findIndex((item) => item.id === detail.id);
    if (index >= 0) this.experiments[index] = summary;
    else this.experiments.unshift(summary);
  }

  async request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    this.calls.push({ method, params });
    if (this.failOnce[method]) {
      const message = this.failOnce[method]!;
      delete this.failOnce[method];
      throw new Error(message);
    }
    if (method === 'list_sessions') return [...this.sessions] as T;
    if (method === 'open_session') {
      return { show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'refresh') {
      return { show: this.show, externalBusy: false, lastError: null } as T;
    }
    if (method === 'list_experiments') {
      const sessionId = params.sessionId;
      const list = typeof sessionId === 'string'
        ? this.experiments.filter((item) => item.source_session_id === sessionId)
        : [...this.experiments];
      return list as T;
    }
    if (method === 'get_experiment') {
      return this.requireDetail(String(params.experimentId)) as T;
    }
    if (method === 'approve_plan') {
      const detail = this.requireDetail(String(params.experimentId));
      const plan = detail.active_plan;
      if (!plan) throw new Error('Experiment has no active plan');
      const updated: ExperimentDetail = {
        ...detail,
        plan_status: 'approved',
        stage: 'Approved',
        active_plan: { ...plan, state: 'approved', approved_at: '2024-01-03T00:00:00Z' },
      };
      this.persist(updated);
      return updated as T;
    }
    if (method === 'edit_plan') {
      const detail = this.requireDetail(String(params.experimentId));
      const plan = detail.active_plan;
      if (!plan) throw new Error('Experiment has no active plan');
      const patch = params.patch as Record<string, unknown>;
      const primary = patch.primary_metric as Record<string, string> | undefined;
      const validation = patch.validation === null
        ? null
        : (patch.validation as { start: string; end: string } | undefined) ?? plan.protocol.validation;
      const revision = plan.revision + 1;
      const updatedPlan: ResearchPlan = {
        ...plan,
        revision,
        plan_id: `plan-rev${revision}`,
        state: 'awaiting_confirmation',
        hypothesis: typeof patch.hypothesis === 'string' ? patch.hypothesis : plan.hypothesis,
        notes: typeof patch.notes === 'string' ? patch.notes : plan.notes,
        protocol: {
          ...plan.protocol,
          falsification_criteria: typeof patch.falsification_criteria === 'string'
            ? patch.falsification_criteria
            : plan.protocol.falsification_criteria,
          validation,
          primary_metric: primary
            ? {
              horizon: primary.horizon ?? '',
              metric: primary.metric ?? '',
              role: primary.role ?? '',
            }
            : plan.protocol.primary_metric,
          notes: typeof patch.notes === 'string' ? patch.notes : plan.protocol.notes,
        },
        approved_at: null,
      };
      const updated: ExperimentDetail = {
        ...detail,
        plan_status: 'awaiting_confirmation',
        stage: 'Awaiting confirmation',
        active_revision: revision,
        active_plan_id: updatedPlan.plan_id,
        active_plan: updatedPlan,
        revisions: [
          ...detail.revisions,
          {
            revision,
            plan_id: updatedPlan.plan_id,
            state: 'awaiting_confirmation',
            plan_fingerprint: updatedPlan.plan_fingerprint,
            config_fingerprint: updatedPlan.config_fingerprint,
            dataset_fingerprint: updatedPlan.dataset_fingerprint,
            code_version: updatedPlan.code_version,
            hypothesis: updatedPlan.hypothesis,
            created_from: 'user_edit',
            created_at: '2024-01-03T00:00:00Z',
            approved_at: null,
            notes: updatedPlan.notes ?? updatedPlan.protocol.notes,
          },
        ],
      };
      this.persist(updated);
      return updated as T;
    }
    if (method === 'reject_plan') {
      const detail = this.requireDetail(String(params.experimentId));
      const plan = detail.active_plan;
      if (!plan) throw new Error('Experiment has no active plan');
      const updated: ExperimentDetail = {
        ...detail,
        plan_status: 'rejected',
        stage: 'Rejected',
        active_plan: { ...plan, state: 'rejected' },
      };
      this.persist(updated);
      return updated as T;
    }
    if (method === 'send') return { requestId: params.requestId } as T;
    if (method === 'cancel') return { cancelled: true } as T;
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

const tempRoots: string[] = [];

test.afterEach(() => {
  cleanup();
  for (const root of tempRoots.splice(0)) {
    rmSync(root, { recursive: true, force: true });
  }
});

function setup() {
  const bridge = new ExperimentBridge();
  let requestId = 0;
  const controller = new TuiController(bridge, { requestIdFactory: () => `req-${++requestId}` });
  return { bridge, controller };
}

function renderApp(controller: TuiController, props: Record<string, unknown> = {}) {
  const root = mkdtempSync(join(tmpdir(), 'alphax-tui-plan-'));
  tempRoots.push(root);
  const prefsPath = join(root, 'tui.json');
  const instance = render(
    <AlphaXTuiApp
      controller={controller}
      store="/tmp/research-local"
      uiTheme={getTheme('alpha-night')}
      prefsPath={prefsPath}
      env={{ TERM: 'xterm-256color', XDG_CONFIG_HOME: root }}
      columns={160}
      rows={48}
      {...props}
    />,
  );
  return instance;
}

async function type(instance: ReturnType<typeof render>, text: string) {
  for (const char of text) {
    instance.stdin.write(char);
    await tick(1);
  }
}

async function key(instance: ReturnType<typeof render>, value: string, wait = 40) {
  instance.stdin.write(value);
  await tick(wait);
}

function callsOf(bridge: ExperimentBridge, method: string) {
  return bridge.calls.filter((call) => call.method === method);
}

test('opening a session with an awaiting plan auto-opens overlay, approves on Enter and closes', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(60);

  let frame = app.lastFrame() ?? '';
  assert.match(frame, /Research Plan/);
  assert.match(frame, /◇ RESEARCH PLAN/);
  assert.match(frame, /Low volatility persists after controlling for reversal/);
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.equal(callsOf(bridge, 'get_experiment').length, 1);

  await key(app, '\r', 60);
  const approveCalls = callsOf(bridge, 'approve_plan');
  assert.equal(approveCalls.length, 1);
  assert.equal(approveCalls[0]!.params.experimentId, EXPERIMENT_ID);
  assert.equal(approveCalls[0]!.params.revision, 1);
  assert.equal(callsOf(bridge, 'send').length, 0);
  assert.equal(callsOf(bridge, 'create_session').length, 0);

  frame = app.lastFrame() ?? '';
  assert.doesNotMatch(frame, /Enter Approve/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  assert.match(frame, /Approved/);
  // Pending plan context remains visible in the Inspector after overlay close.
  assert.match(frame, /◇ RESEARCH PLAN/);
  assert.match(frame, /Low volatility persists/);

  // Composer editing still works after the overlay closes and draft was untouched.
  await type(app, 'follow up');
  assert.match(app.lastFrame() ?? '', /follow up/);
  assert.equal(callsOf(bridge, 'send').length, 0);
  app.unmount();
});

test('plan editor edits hypothesis, saves with complete patch and returns to plan overlay; Esc cancels', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(60);

  await key(app, 'e', 30);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /Edit Research Plan/);
  assert.match(frame, /Hypothesis/);
  assert.match(frame, /Tab Next · Enter Save · Esc Cancel/);

  await type(app, ' v2');
  await key(app, '\r', 80);
  const editCalls = callsOf(bridge, 'edit_plan');
  assert.equal(editCalls.length, 1);
  assert.equal(editCalls[0]!.params.experimentId, EXPERIMENT_ID);
  assert.equal(editCalls[0]!.params.baseRevision, 1);
  const patch = editCalls[0]!.params.patch as Record<string, unknown>;
  assert.equal(patch.hypothesis, `${AWAITING_PLAN.hypothesis} v2`);
  assert.equal(patch.falsification_criteria, AWAITING_PLAN.protocol.falsification_criteria);
  assert.deepEqual(patch.validation, { start: '2022-01-01', end: '2022-12-31' });
  assert.equal(patch.notes, 'Initial plan');
  assert.deepEqual(patch.primary_metric, { horizon: '5d', metric: 'rank_ic', role: 'delta' });

  frame = app.lastFrame() ?? '';
  assert.match(frame, /Research Plan/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  assert.match(frame, /rev 2/);
  assert.match(frame, /Low volatility persists after controlling for reversal v2/);

  // Esc in the editor returns to the plan overlay without a mutation.
  await key(app, 'e', 30);
  assert.match(app.lastFrame() ?? '', /Edit Research Plan/);
  await key(app, '\u001b', 80);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  assert.equal(callsOf(bridge, 'edit_plan').length, 1);
  assert.equal(callsOf(bridge, 'send').length, 0);
  app.unmount();
});

test('Esc in plan overlay rejects plan, closes overlay and never sends or creates', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(60);
  assert.match(app.lastFrame() ?? '', /Research Plan/);

  await key(app, '\u001b', 80);
  const rejectCalls = callsOf(bridge, 'reject_plan');
  assert.equal(rejectCalls.length, 1);
  assert.equal(rejectCalls[0]!.params.experimentId, EXPERIMENT_ID);
  assert.equal(rejectCalls[0]!.params.revision, 1);
  assert.equal(callsOf(bridge, 'send').length, 0);
  assert.equal(callsOf(bridge, 'create_session').length, 0);
  const frame = app.lastFrame() ?? '';
  assert.doesNotMatch(frame, /Enter Approve/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  app.unmount();
});

test('approve error keeps overlay open and renders the bridge error; busy mutations are blocked', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(60);

  controller.running = true;
  await key(app, '\r', 60);
  assert.equal(callsOf(bridge, 'approve_plan').length, 0);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /正在运行/);
  assert.match(frame, /Enter Approve/);

  controller.running = false;
  bridge.failOnce.approve_plan = 'Revision 1 is not awaiting confirmation';
  await key(app, '\r', 60);
  assert.equal(callsOf(bridge, 'approve_plan').length, 1);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Revision 1 is not awaiting confirmation/);
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  assert.equal(callsOf(bridge, 'send').length, 0);
  app.unmount();
});

test('plan and editor backend errors stay visible on an 80x24 terminal', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller, { columns: 80, rows: 24 });
  await tick(60);
  assert.match(app.lastFrame() ?? '', /Enter Approve/);

  bridge.failOnce.approve_plan = 'Revision 1 is stale and cannot be approved';
  await key(app, '\r', 60);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /Revision 1 is stale and cannot be approved/);
  assert.match(frame, /Research Plan/);
  assert.match(frame, /Enter Approve/);

  await key(app, 'e', 30);
  assert.match(app.lastFrame() ?? '', /Edit Research Plan/);
  bridge.failOnce.edit_plan = 'validation start must be an ISO date string';
  await key(app, '\r', 60);
  frame = app.lastFrame() ?? '';
  assert.match(frame, /validation start must be an ISO date string/);
  assert.match(frame, /Edit Research Plan/);
  assert.match(frame, /Tab Next · Enter Save · Esc Cancel/);
  assert.equal(callsOf(bridge, 'send').length, 0);
  app.unmount();
});

test('turn completion returning awaiting plan refreshes and auto-opens; approved plan does not', async () => {
  const { bridge, controller } = setup();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(40);
  assert.doesNotMatch(app.lastFrame() ?? '', /Enter Approve/);
  assert.equal(callsOf(bridge, 'get_experiment').length, 0);

  await type(app, 'propose a plan');
  await key(app, '\r', 30);
  const requestId = controller.activeRequestId;
  assert.ok(requestId);
  assert.equal(callsOf(bridge, 'send').length, 1);

  // The backend registers an awaiting plan while the turn runs.
  bridge.seedAwaiting();
  const refreshBefore = callsOf(bridge, 'refresh').length;
  bridge.emit({
    event: 'turn_finished',
    requestId: requestId!,
    result: { status: 'completed', answer: 'Plan proposed' },
  });
  await tick(100);

  assert.equal(callsOf(bridge, 'refresh').length, refreshBefore + 1);
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /Research Plan/);
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.match(frame, /Low volatility persists/);
  assert.equal(callsOf(bridge, 'get_experiment').length, 1);

  // Approve the plan, then finish another turn with only an approved plan.
  await key(app, '\r', 80);
  assert.match(app.lastFrame() ?? '', /Approved/);
  await type(app, 'next question');
  await key(app, '\r', 30);
  const secondRequest = controller.activeRequestId;
  assert.ok(secondRequest);
  bridge.experiments = [
    makeSummary({
      plan_status: 'approved',
      stage: 'Approved',
      active_revision: 1,
      updated_at: '2024-01-04T00:00:00Z',
    }),
  ];
  bridge.emit({
    event: 'turn_finished',
    requestId: secondRequest!,
    result: { status: 'completed', answer: 'Done' },
  });
  await tick(100);
  frame = app.lastFrame() ?? '';
  assert.doesNotMatch(frame, /Enter Approve/);
  assert.doesNotMatch(frame, /Edit Research Plan/);
  assert.equal(callsOf(bridge, 'get_experiment').length, 1);
  app.unmount();
});

test('/refresh and evaluation_finished refresh experiments and auto-open once per revision', async () => {
  const { bridge, controller } = setup();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(40);
  const listBefore = callsOf(bridge, 'list_experiments').length;
  const refreshBefore = callsOf(bridge, 'refresh').length;

  await type(app, '/refresh');
  await key(app, '\r', 80);
  assert.equal(callsOf(bridge, 'refresh').length, refreshBefore + 1);
  assert.ok(callsOf(bridge, 'list_experiments').length > listBefore);
  assert.equal(callsOf(bridge, 'get_experiment').length, 0);

  bridge.seedAwaiting();
  const listBeforeEvent = callsOf(bridge, 'list_experiments').length;
  bridge.emit({
    event: 'evaluation_finished',
    evaluationId: 'eval-1',
    result: {
      evaluation_id: 'eval-1',
      status: 'completed',
      attempts: 1,
      pair: {},
      result: null,
    },
  });
  await tick(100);
  assert.ok(callsOf(bridge, 'list_experiments').length > listBeforeEvent);
  assert.match(app.lastFrame() ?? '', /Enter Approve · e Edit · Esc Cancel/);
  assert.equal(callsOf(bridge, 'get_experiment').length, 1);

  // Repeating events for the same awaiting revision refreshes the list but
  // does not refetch/reopen the same plan revision in a loop.
  bridge.emit({
    event: 'evaluation_finished',
    evaluationId: 'eval-1',
    result: {
      evaluation_id: 'eval-1',
      status: 'completed',
      attempts: 1,
      pair: {},
      result: null,
    },
  });
  await tick(100);
  assert.equal(callsOf(bridge, 'get_experiment').length, 1);
  app.unmount();
});

test('overlay key exclusivity: typing and slash keys do not reach composer or send', async () => {
  const { bridge, controller } = setup();
  bridge.seedAwaiting();
  await controller.openSession(SESSION_ID);
  const app = renderApp(controller);
  await tick(60);
  assert.match(app.lastFrame() ?? '', /Enter Approve/);

  await type(app, '/history');
  let frame = app.lastFrame() ?? '';
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.doesNotMatch(frame, /Edit Research Plan|EXPERIMENT HISTORY/);
  await type(app, 'abc xyz q');
  frame = app.lastFrame() ?? '';
  assert.match(frame, /Enter Approve · e Edit · Esc Cancel/);
  assert.equal(callsOf(bridge, 'send').length, 0);
  assert.equal(callsOf(bridge, 'create_session').length, 0);
  assert.equal(callsOf(bridge, 'approve_plan').length, 0);
  assert.equal(callsOf(bridge, 'reject_plan').length, 0);

  // Closing via Esc reject shows the session still open with an empty composer.
  await key(app, '\u001b', 80);
  frame = app.lastFrame() ?? '';
  assert.doesNotMatch(frame, /abc xyz q/);
  assert.doesNotMatch(frame, /\/history/);
  assert.match(frame, /◇ RESEARCH PLAN/);
  assert.equal(callsOf(bridge, 'reject_plan').length, 1);
  app.unmount();
});

test('inspector with pendingPlan renders compact RESEARCH PLAN width-safely at 38 columns', () => {
  const lines = buildSessionInspectorLines({
    width: 38,
    height: 60,
    show: makeShow(),
    live: null,
    running: false,
    cancelling: false,
    focus: 'inspector',
    selectedEval: 0,
    expandedTools: false,
    pendingPlan: AWAITING_PLAN,
  });
  const text = plainLines(lines);
  assert.match(text, /RESEARCH PLAN/);
  assert.match(text, /plan-await001/);
  assert.match(text, /Awaiting confirmation/);
  assert.match(text, /Low volatility/);
  assert.doesNotMatch(text, /Enter Approve/);
  assertWidthSafe(lines, 38);

  const approved = buildSessionInspectorLines({
    width: 38,
    height: 60,
    show: makeShow(),
    live: null,
    running: false,
    cancelling: false,
    focus: 'composer',
    selectedEval: 0,
    expandedTools: false,
    pendingPlan: { ...AWAITING_PLAN, state: 'approved', approved_at: '2024-01-03T00:00:00Z' },
  });
  assert.match(plainLines(approved), /Approved/);
  assertWidthSafe(approved, 38);
});

function assertWidthSafe(lines: StyledLine[], width: number): void {
  for (const item of lines) {
    const rendered = lineText(item);
    assert.ok(
      displayWidth(rendered) <= width,
      `line exceeds width ${width} (${displayWidth(rendered)}): ${rendered}`,
    );
  }
}
