import assert from 'node:assert/strict';
import test from 'node:test';
import { plainLines, lineText, type StyledLine } from '../src/components/quant/lines.js';
import { displayWidth } from '../src/layout.js';
import type {
  ExperimentComparison,
  ExperimentDetail,
  ExperimentSummary,
  ResearchPlan,
} from '../src/bridge/protocol.js';
import {
  PLAN_EDIT_FIELDS,
  buildExperimentCompareLines,
  buildExperimentDetailLines,
  buildExperimentRegistryLines,
  buildPlanEditorLines,
  buildResearchPlanLines,
  planEditPatch,
} from '../src/session/experiment-builders.js';

const PLAN: ResearchPlan = {
  revision: 1,
  plan_id: 'plan-abc12345',
  state: 'awaiting_confirmation',
  hypothesis: 'Momentum survives after controlling for short-term reversal',
  protocol: {
    market: 'cn_a',
    universe: 'CSI 300',
    as_of: '2024-01-01',
    train_start: '2019-01-01',
    train_end: '2022-12-31',
    validation: { start: '2023-01-01', end: '2023-12-31' },
    prediction_horizons: ['1d', '5d'],
    metrics: ['rank_ic', 'rank_icir'],
    primary_metric: { horizon: '5d', metric: 'rank_ic', role: 'delta' },
    control_text: 'rank(close)',
    variant_text: 'rank(ts_mean(close, 5))',
    falsification_criteria: 'Reject if 5d delta Rank IC is not positive',
    notes: 'Initial plan',
  },
  plan_fingerprint: 'planfp-1234',
  config_fingerprint: 'configfp-1234',
  dataset_fingerprint: 'datasetfp-1234',
  code_version: 'abcdef123456',
  created_at: '2024-01-02T00:00:00Z',
  approved_at: null,
  created_from: 'agent',
};

const LONG_PLAN: ResearchPlan = {
  ...PLAN,
  hypothesis: 'Momentum survives after controlling for short-term reversal in a very long hypothesis 动量因子在短期反转控制后仍然显著并且需要跨市场稳健性验证',
  protocol: {
    ...PLAN.protocol,
    control_text: 'rank(close) + rank(ts_mean(close, 20)) + rank(ts_std(close, 20)) + rank(volume) 控制组超长表达式',
    variant_text: 'rank(ts_mean(close, 5)) + rank(ts_mean(close, 10)) + rank(ts_mean(close, 20)) 实验组超长表达式',
  },
};

const SUMMARIES: ExperimentSummary[] = [
  {
    id: 'exp-aaaa1111',
    title: 'Momentum survives',
    parent_experiment_id: null,
    plan_status: 'approved',
    run_status: 'completed',
    stage: 'Training diagnostic',
    primary_metric: { label: '5d Δ Rank IC', value: 0.0123, text: '+0.0123' },
    active_revision: 1,
    config_fingerprint: 'config-1',
    dataset_fingerprint: 'dataset-1',
    code_version: 'abc123',
    source_session_id: 'sess-1',
    source_branch_id: 'main',
    source_turn_id: 1,
    created_at: '2024-01-02T00:00:00Z',
    updated_at: '2024-01-03T00:00:00Z',
    duplicate_of: null,
  },
  {
    id: 'exp-bbbb2222',
    title: 'Reversal variant',
    parent_experiment_id: null,
    plan_status: 'awaiting_confirmation',
    run_status: 'idle',
    stage: 'Awaiting confirmation',
    primary_metric: null,
    active_revision: 1,
    config_fingerprint: 'config-2',
    dataset_fingerprint: 'dataset-2',
    code_version: null,
    source_session_id: 'sess-1',
    source_branch_id: 'main',
    source_turn_id: 2,
    created_at: '2024-01-04T00:00:00Z',
    updated_at: '2024-01-04T00:00:00Z',
    duplicate_of: 'exp-aaaa1111',
  },
  {
    id: 'exp-cccc3333',
    title: 'Failed variant',
    parent_experiment_id: 'exp-aaaa1111',
    plan_status: 'approved',
    run_status: 'failed',
    stage: 'Failed',
    primary_metric: { label: '1d Rank IC', value: null, text: '—' },
    active_revision: 2,
    config_fingerprint: 'config-3',
    dataset_fingerprint: 'dataset-3',
    code_version: 'abc123',
    source_session_id: 'sess-1',
    source_branch_id: 'main',
    source_turn_id: 3,
    created_at: '2024-01-05T00:00:00Z',
    updated_at: '2024-01-05T00:00:00Z',
    duplicate_of: null,
  },
];

const DETAIL: ExperimentDetail = {
  ...SUMMARIES[1]!,
  config_fingerprint: null,
  dataset_fingerprint: null,
  active_plan_id: PLAN.plan_id,
  evaluation_config: { protocol: PLAN.protocol },
  created_by: 'local_user',
  active_plan: PLAN,
  revisions: [
    {
      revision: 1,
      plan_id: PLAN.plan_id,
      state: PLAN.state,
      plan_fingerprint: PLAN.plan_fingerprint,
      config_fingerprint: PLAN.config_fingerprint,
      dataset_fingerprint: PLAN.dataset_fingerprint,
      code_version: PLAN.code_version,
      hypothesis: PLAN.hypothesis,
      created_from: PLAN.created_from,
      created_at: PLAN.created_at,
      approved_at: null,
      notes: 'Initial plan',
    },
  ],
  evidence: [
    {
      experiment_id: 'exp-bbbb2222',
      plan_revision: 1,
      plan_fingerprint: 'planfp-1234',
      config_fingerprint: 'configfp-1234',
      session_id: 'sess-1',
      evaluation_id: 'eval-9876',
      evidence_kind: 'paired_training_diagnostic',
      created_at: '2024-01-04T01:00:00Z',
      status: 'completed',
      reason: null,
      attempts: 1,
      result: { horizons: {} },
    },
  ],
  artifacts: [
    {
      artifact_id: 'artifact-1',
      kind: 'evaluation_result',
      path: 'evaluations/eval-9876/result.json',
      sha256: 'deadbeef',
      created_at: '2024-01-04T01:00:00Z',
    },
  ],
  checks: [
    {
      name: 'protocol_complete',
      state: 'checked',
      detail: 'Protocol fields, control/variant and primary metric are valid',
      evidence: {},
    },
    {
      name: 'evaluation_evidence',
      state: 'pending',
      detail: 'No completed evaluation evidence matches the active plan revision fingerprints',
      evidence: {},
    },
    {
      name: 'lookahead_bias',
      state: 'unverified',
      detail: 'Phase 1 records policy/label metadata but cannot mechanically prove lookahead-bias safety',
      evidence: {},
    },
  ],
};

const COMPARISON_ROWS = [
  { field: 'hypothesis', label: 'Hypothesis', base: 'Old hypothesis', current: 'New hypothesis', changed: true },
  {
    field: 'protocol',
    label: 'Protocol',
    base: { universe: 'CSI 300', metrics: ['rank_ic'] },
    current: { universe: 'CSI 500', metrics: ['rank_ic', 'rank_icir'] },
    changed: true,
  },
  { field: 'plan_fingerprint', label: 'Plan fingerprint', base: 'planfp-old', current: 'planfp-new', changed: true },
  { field: 'dataset_fingerprint', label: 'Dataset fingerprint', base: 'dataset-1', current: 'dataset-1', changed: false },
  { field: 'evidence_count', label: 'Evidence count', base: 0, current: 1, changed: true },
  {
    field: 'primary_metric_value',
    label: 'Primary metric value',
    base: null,
    current: { label: '5d Δ Rank IC', value: 0.02, text: '+0.0200' },
    changed: true,
  },
  { field: 'code_version', base: 'abc', current: 'abc', changed: false },
];

function baseProjection(experiment: ExperimentSummary) {
  return {
    ...experiment,
    hypothesis: 'Old hypothesis',
    protocol: {
      market: 'cn_a',
      universe: 'CSI 300',
      as_of: '2024-01-01',
      train_start: '2019-01-01',
      train_end: '2022-12-31',
      validation: null,
      prediction_horizons: ['1d'],
      metrics: ['rank_ic'],
      primary_metric: { horizon: '1d', metric: 'rank_ic', role: 'delta' },
      control_text: 'rank(close)',
      variant_text: 'rank(ts_mean(close, 5))',
      falsification_criteria: 'Reject if weak',
      notes: null,
    },
    windows: { train: ['2019-01-01', '2022-12-31'] as [string, string], validation: null },
    primary_metric_spec: { horizon: '1d', metric: 'rank_ic', role: 'delta' },
    plan_fingerprint: 'planfp-old',
    evidence_count: 0,
    checks: [],
  };
}

function currentProjection(experiment: ExperimentSummary) {
  return {
    ...experiment,
    hypothesis: 'New hypothesis',
    protocol: {
      ...baseProjection(experiment).protocol,
      universe: 'CSI 500',
      metrics: ['rank_ic', 'rank_icir'],
    },
    windows: {
      train: ['2019-01-01', '2022-12-31'] as [string, string],
      validation: { start: '2023-01-01', end: '2023-12-31' },
    },
    primary_metric_spec: { horizon: '5d', metric: 'rank_ic', role: 'delta' },
    plan_fingerprint: 'planfp-new',
    evidence_count: 1,
    checks: [],
  };
}

const COMPARISON: ExperimentComparison = {
  base: baseProjection(SUMMARIES[0]!),
  current: currentProjection(SUMMARIES[1]!),
  diff: COMPARISON_ROWS,
  rows: COMPARISON_ROWS,
};

function assertWidthSafe(lines: StyledLine[], width: number): void {
  for (const item of lines) {
    const rendered = lineText(item);
    assert.ok(
      displayWidth(rendered) <= width,
      `line exceeds width ${width} (${displayWidth(rendered)}): ${rendered}`,
    );
  }
}

test('research plan overlay shows protocol, pending validation and footer', () => {
  const lines = buildResearchPlanLines(PLAN, { width: 80 });
  const text = plainLines(lines);
  assert.match(text, /◇ RESEARCH PLAN/);
  assert.match(text, /plan-abc12345/);
  assert.match(text, /rev(?:ision)? 1/);
  assert.match(text, /Awaiting confirmation/);
  assert.match(text, /\(Pending\)/);
  assert.match(text, /Unverified/);
  assert.doesNotMatch(text, /Checked|✓/);
  assert.match(text, /Hypothesis/);
  assert.match(text, /Momentum survives/);
  assert.match(text, /Universe/);
  assert.match(text, /CSI 300/);
  assert.match(text, /Training/);
  assert.match(text, /2019-01-01/);
  assert.match(text, /2022-12-31/);
  assert.match(text, /Validation/);
  assert.match(text, /2023-01-01/);
  assert.match(text, /2023-12-31/);
  assert.match(text, /Horizons/);
  assert.match(text, /1d/);
  assert.match(text, /5d/);
  assert.match(text, /Metrics/);
  assert.match(text, /Rank IC/);
  assert.match(text, /ICIR/);
  assert.match(text, /Control/);
  assert.match(text, /rank\(close\)/);
  assert.match(text, /Variant/);
  assert.match(text, /ts_mean\(close, 5\)/);
  assert.match(text, /Falsification/);
  assert.match(text, /Reject if 5d delta Rank IC is not positive/);
  assert.match(text, /Enter Approve · e Edit · Esc Cancel/);
  assertWidthSafe(lines, 80);
});

test('research plan inspector variant clips at 40 columns and shows errors', () => {
  const lines = buildResearchPlanLines(LONG_PLAN, {
    width: 40,
    variant: 'inspector',
    error: 'Plan revision is stale and cannot be approved',
  });
  assertWidthSafe(lines, 40);
  const text = plainLines(lines);
  assert.match(text, /◇ RESEARCH PLAN/);
  assert.match(text, /Error|stale/);
  assert.match(text, /Unverified/);
  assert.doesNotMatch(text, /Enter Approve/);
  const errorLine = lines.find((item) => plainLines([item]).includes('stale'));
  assert.ok(errorLine?.spans.some((part) => part.color === 'error'));

  for (const width of [40, 80, 120]) {
    assertWidthSafe(buildResearchPlanLines(LONG_PLAN, { width }), width);
  }
});

test('plan editor lists editable fields, errors and maps backend patch fields', () => {
  const keys = PLAN_EDIT_FIELDS.map((field) => field.key);
  assert.deepEqual(keys, [
    'hypothesis',
    'falsification_criteria',
    'validation_start',
    'validation_end',
    'notes',
    'primary_metric_horizon',
    'primary_metric_metric',
    'primary_metric_role',
  ]);
  assert.equal(PLAN_EDIT_FIELDS.find((field) => field.key === 'validation_start')?.kind, 'date');
  assert.equal(PLAN_EDIT_FIELDS.find((field) => field.key === 'primary_metric_role')?.kind, 'select');
  assert.ok(!keys.includes('control'));
  assert.ok(!keys.includes('variant'));

  const values: Record<string, string> = {
    hypothesis: 'Edited hypothesis',
    falsification_criteria: 'Reject if 5d delta Rank IC is not positive',
    validation_start: '2023-01-01',
    validation_end: '2023-12-31',
    notes: 'Keep an eye on turnover',
    primary_metric_horizon: '5d',
    primary_metric_metric: 'rank_ic',
    primary_metric_role: 'delta',
  };
  const lines = buildPlanEditorLines(PLAN, 1, values, {
    width: 80,
    error: 'validation start must be an ISO date string',
  });
  const text = plainLines(lines);
  assert.match(text, /◇ RESEARCH PLAN/);
  assert.match(text, /Hypothesis/);
  assert.match(text, /Edited hypothesis/);
  assert.match(text, /Validation start/);
  assert.match(text, /2023-01-01/);
  assert.match(text, /Primary horizon/);
  assert.match(text, /Primary metric/);
  assert.match(text, /Primary role/);
  assert.match(text, /Control \(read-only\)/);
  assert.match(text, /rank\(close\)/);
  assert.match(text, /Variant \(read-only\)/);
  assert.match(text, /ts_mean\(close, 5\)/);
  assert.match(text, /validation start must be an ISO date string/);
  const selectedRow = lines.find((item) => plainLines([item]).includes('Falsification'));
  assert.match(plainLines([selectedRow!]), /›/);
  assert.ok(selectedRow?.spans.some((part) => part.color === 'accent'));
  const errorLine = lines.find((item) => plainLines([item]).includes('ISO date'));
  assert.ok(errorLine?.spans.some((part) => part.color === 'error'));
  assertWidthSafe(lines, 80);
  assertWidthSafe(buildPlanEditorLines(PLAN, 0, values, { width: 40 }), 40);

  const patch = planEditPatch(values);
  assert.deepEqual(patch, {
    hypothesis: 'Edited hypothesis',
    falsification_criteria: 'Reject if 5d delta Rank IC is not positive',
    validation: { start: '2023-01-01', end: '2023-12-31' },
    notes: 'Keep an eye on turnover',
    primary_metric: { horizon: '5d', metric: 'rank_ic', role: 'delta' },
  });
  const blankValidation = planEditPatch({
    ...values,
    validation_start: '  ',
    validation_end: '',
    notes: '   ',
  });
  assert.equal(blankValidation.validation, null);
  assert.equal(blankValidation.notes, null);
  const changedMetric = planEditPatch({
    ...values,
    validation_start: '2023-02-01',
    validation_end: '2023-06-30',
    primary_metric_horizon: '1d',
    primary_metric_metric: 'rank_icir',
    primary_metric_role: 'variant',
  });
  assert.deepEqual(changedMetric.validation, { start: '2023-02-01', end: '2023-06-30' });
  assert.deepEqual(changedMetric.primary_metric, {
    horizon: '1d',
    metric: 'rank_icir',
    role: 'variant',
  });
});

test('experiment registry shows rows, markers, selection, errors and empty state', () => {
  const lines = buildExperimentRegistryLines(SUMMARIES, {
    width: 80,
    selectedIndex: 0,
    checkedIds: ['exp-bbbb2222'],
    error: 'compare requires exactly two experiments',
  });
  const text = plainLines(lines);
  assert.match(text, /◇ EXPERIMENTS\s+3/);
  assert.match(text, /exp-aaaa1111/);
  assert.match(text, /Training diagnostic/);
  assert.match(text, /5d Δ Rank IC/);
  assert.match(text, /\+0\.0123/);
  assert.match(text, /exp-bbbb2222/);
  assert.match(text, /Awaiting confirmation/);
  assert.match(text, /—/);
  assert.match(text, /dup exp-aaaa1111/);
  assert.match(text, /Enter Inspect · Space Select · d Compare · r Reproduce · Esc Close/);
  const selectedRow = lines.find((item) => plainLines([item]).includes('exp-aaaa1111'));
  assert.match(plainLines([selectedRow!]), /›/);
  assert.ok(selectedRow?.spans.some((part) => part.color === 'accent'));
  const checkedRow = lines.find((item) => plainLines([item]).includes('exp-bbbb2222'));
  assert.match(plainLines([checkedRow!]), /✓/);
  const errorLine = lines.find((item) => plainLines([item]).includes('compare requires'));
  assert.ok(errorLine?.spans.some((part) => part.color === 'error'));

  for (const width of [40, 80, 120]) {
    assertWidthSafe(
      buildExperimentRegistryLines(SUMMARIES, {
        width,
        selectedIndex: 1,
        checkedIds: ['exp-bbbb2222'],
      }),
      width,
    );
  }

  const empty = buildExperimentRegistryLines([], {
    width: 80,
    selectedIndex: 0,
    checkedIds: [],
  });
  const emptyText = plainLines(empty);
  assert.match(emptyText, /◇ EXPERIMENTS\s+0/);
  assert.match(emptyText, /No registered experiments/);
  assert.match(emptyText, /Enter Inspect · Space Select · d Compare · r Reproduce · Esc Close/);
  assertWidthSafe(empty, 80);
});

test('experiment detail shows plan, scope, evidence, artifacts, checks and missing warnings', () => {
  const lines = buildExperimentDetailLines(DETAIL, { width: 80 });
  const text = plainLines(lines);
  assert.match(text, /◇ EXPERIMENT/);
  assert.match(text, /exp-bbbb2222/);
  assert.match(text, /Hypothesis/);
  assert.match(text, /Momentum survives/);
  assert.match(text, /Protocol/);
  assert.match(text, /Universe/);
  assert.match(text, /CSI 300/);
  assert.match(text, /Falsification\s+Reject if 5d delta Rank IC is not positive/);
  assert.match(text, /Dataset fingerprint/);
  assert.match(text, /Code version/);
  assert.match(text, /Evidence/);
  assert.match(text, /eval-9876/);
  assert.match(text, /completed/);
  assert.match(text, /Artifacts/);
  assert.match(text, /evaluations\/eval-9876\/result\.json/);
  assert.match(text, /Checks/);
  assert.match(text, /protocol_complete/);
  assert.match(text, /evaluation_evidence/);
  assert.match(text, /Pending/);
  assert.match(text, /lookahead_bias/);
  assert.match(text, /Unverified/);
  assert.doesNotMatch(text, /undefined/);

  const codeLine = lines.find((item) => plainLines([item]).includes('Code version'));
  assert.ok(codeLine?.spans.some((part) => part.color === 'warning'));
  assert.match(plainLines([codeLine!]), /—/);
  const fingerprintLine = lines.find((item) => plainLines([item]).includes('Dataset fingerprint'));
  assert.ok(fingerprintLine?.spans.some((part) => part.color === 'warning'));
  assert.match(plainLines([fingerprintLine!]), /—/);

  for (const width of [40, 80, 120]) {
    assertWidthSafe(buildExperimentDetailLines(DETAIL, { width }), width);
  }
});

test('experiment compare renders ids, diff rows and clips cleanly at 40 columns', () => {
  const lines = buildExperimentCompareLines(COMPARISON, { width: 80 });
  const text = plainLines(lines);
  assert.match(text, /EXPERIMENT DIFF/);
  assert.match(text, /exp-aaaa1111 → exp-bbbb2222/);
  assert.match(text, /Hypothesis/);
  assert.match(text, /Old hypothesis/);
  assert.match(text, /New hypothesis/);
  assert.match(text, /Protocol/);
  assert.match(text, /Plan fingerprint/);
  assert.match(text, /Dataset fingerprint/);
  assert.match(text, /Evidence count/);
  assert.match(text, /Primary metric value/);
  assert.match(text, /changed/);
  assert.match(text, /—/);
  assert.match(text, /Code version/);
  assert.doesNotMatch(text, /undefined/);
  const changedRow = lines.find((item) => plainLines([item]).includes('Hypothesis'));
  assert.ok(changedRow?.spans.some((part) => part.color === 'accent'));
  assertWidthSafe(lines, 80);

  const narrow = buildExperimentCompareLines(COMPARISON, { width: 40 });
  const narrowText = plainLines(narrow);
  assert.match(narrowText, /EXPERIMENT DIFF/);
  assert.match(narrowText, /exp-aaaa1111/);
  assert.match(narrowText, /exp-bbbb2222/);
  assert.match(narrowText, /Hypothesis/);
  assert.match(narrowText, /changed/);
  assertWidthSafe(narrow, 40);
  assertWidthSafe(buildExperimentCompareLines(COMPARISON, { width: 120 }), 120);

  const compactRows = COMPARISON_ROWS.map((row) => ({
    field: row.field,
    base: row.base,
    current: row.current,
    changed: row.changed,
  }));
  const diffOnly = {
    ...COMPARISON,
    diff: compactRows,
    rows: undefined,
  } as unknown as ExperimentComparison;
  const fallback = buildExperimentCompareLines(diffOnly, { width: 60 });
  const fallbackText = plainLines(fallback);
  assert.match(fallbackText, /Hypothesis/);
  assert.match(fallbackText, /Protocol/);
  assert.doesNotMatch(fallbackText, /undefined/);
});
