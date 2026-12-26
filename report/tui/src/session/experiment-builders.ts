import {
  clipStyledLine,
  fillLineBackground,
  line,
  span,
  twoSided,
  type ColorRole,
  type StyledLine,
  type StyledSpan,
} from '../components/quant/lines.js';
import {
  alignCell,
  displayWidth,
  truncateDisplay,
  wrapDisplay,
} from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import type {
  ExperimentArtifact,
  ExperimentCheck,
  ExperimentCheckState,
  ExperimentComparison,
  ExperimentComparisonRow,
  ExperimentDetail,
  ExperimentEvidence,
  ExperimentPrimaryMetric,
  ExperimentSummary,
  ResearchPlan,
  ResearchProtocol,
} from '../bridge/protocol.js';

const MISSING = '—';

export const PLAN_EDIT_FIELDS: Array<{ key: string; label: string; kind: 'text' | 'date' | 'select' }> = [
  { key: 'hypothesis', label: 'Hypothesis', kind: 'text' },
  { key: 'falsification_criteria', label: 'Falsification', kind: 'text' },
  { key: 'validation_start', label: 'Validation start', kind: 'date' },
  { key: 'validation_end', label: 'Validation end', kind: 'date' },
  { key: 'notes', label: 'Notes', kind: 'text' },
  { key: 'primary_metric_horizon', label: 'Primary horizon', kind: 'select' },
  { key: 'primary_metric_metric', label: 'Primary metric', kind: 'select' },
  { key: 'primary_metric_role', label: 'Primary role', kind: 'select' },
];

const METRIC_LABELS: Record<string, string> = {
  rank_ic: 'Rank IC',
  rank_icir: 'ICIR',
  coverage: 'Coverage',
  turnover: 'Turnover',
};

const PLAN_STATE_META: Record<string, { label: string; role: ColorRole }> = {
  awaiting_confirmation: { label: 'Awaiting confirmation', role: 'warning' },
  approved: { label: 'Approved', role: 'success' },
  rejected: { label: 'Rejected', role: 'error' },
  superseded: { label: 'Superseded', role: 'muted' },
  stale: { label: 'Plan stale', role: 'warning' },
};

const CHECK_STATE_META: Record<ExperimentCheckState, { label: string; glyph: string; role: ColorRole }> = {
  checked: { label: 'Checked', glyph: SYMBOLS.completed, role: 'success' },
  warning: { label: 'Warning', glyph: SYMBOLS.dot, role: 'warning' },
  failed: { label: 'Failed', glyph: SYMBOLS.failed, role: 'error' },
  pending: { label: 'Pending', glyph: SYMBOLS.pending, role: 'warning' },
  unverified: { label: 'Unverified', glyph: SYMBOLS.cancelled, role: 'warning' },
};

function safeWidth(width: number): number {
  return Number.isFinite(width) ? Math.max(1, Math.floor(width)) : 1;
}

function clip(value: StyledLine, width: number): StyledLine {
  return clipStyledLine(value, safeWidth(width));
}

function textOrMissing(value: unknown): string {
  if (typeof value !== 'string') return MISSING;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : MISSING;
}

function numberOrMissing(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : MISSING;
}

function metricLabel(metric: string): string {
  return METRIC_LABELS[metric] ?? metric;
}

function metricList(metrics: string[] | null | undefined): string {
  if (!Array.isArray(metrics) || metrics.length === 0) return MISSING;
  return metrics.map((item) => metricLabel(String(item))).join(', ');
}

function horizonList(horizons: string[] | null | undefined): string {
  if (!Array.isArray(horizons) || horizons.length === 0) return MISSING;
  return horizons.map((item) => String(item)).join(', ');
}

function primarySpecText(spec: ResearchProtocol['primary_metric'] | null | undefined): string {
  if (!spec) return MISSING;
  const horizon = textOrMissing(spec.horizon);
  const metric = textOrMissing(spec.metric);
  const role = textOrMissing(spec.role);
  if (horizon === MISSING && metric === MISSING && role === MISSING) return MISSING;
  return `${horizon} ${metric === MISSING ? MISSING : metricLabel(metric)} · ${role}`;
}

function primaryMetricText(metric: ExperimentPrimaryMetric | null | undefined): string {
  if (!metric) return MISSING;
  const label = typeof metric.label === 'string' ? metric.label.trim() : '';
  const text = typeof metric.text === 'string' ? metric.text.trim() : '';
  if (!label && !text) return MISSING;
  if (!label) return text || MISSING;
  if (!text) return label;
  return `${label} ${text}`;
}

function rangeText(start: unknown, end: unknown): string {
  const first = textOrMissing(start);
  const second = textOrMissing(end);
  if (first === MISSING && second === MISSING) return MISSING;
  return `${first} ${SYMBOLS.arrow} ${second}`;
}

function planStateMeta(state: string): { label: string; role: ColorRole } {
  return PLAN_STATE_META[state] ?? { label: textOrMissing(state), role: 'muted' };
}

function appendErrorLines(lines: StyledLine[], error: string | null | undefined, width: number): void {
  if (typeof error !== 'string' || !error.trim()) return;
  for (const piece of wrapDisplay(error, width)) {
    lines.push(clip(line(span(piece, 'error')), width));
  }
}

function pushTextBlock(
  lines: StyledLine[],
  text: string,
  width: number,
  options: { compact: boolean; role?: ColorRole; indent?: number },
): void {
  const indent = options.indent ?? 2;
  const contentWidth = Math.max(1, width - indent);
  const pieces = options.compact
    ? [truncateDisplay(text, contentWidth)]
    : wrapDisplay(text, contentWidth);
  for (const piece of pieces) {
    lines.push(clip(line(span(`${' '.repeat(indent)}${piece}`, options.role ?? 'foreground')), width));
  }
}

function pushLabeledValue(
  lines: StyledLine[],
  label: string,
  value: string,
  width: number,
  options: {
    compact: boolean;
    labelWidth: number;
    wrap?: boolean;
    role?: ColorRole;
    missingRole?: ColorRole;
  },
): void {
  const labelWidth = Math.max(1, Math.min(options.labelWidth, width - 1));
  const shownLabelWidth = displayWidth(truncateDisplay(label, labelWidth));
  const separator = shownLabelWidth < labelWidth ? '' : ' ';
  const contentWidth = Math.max(1, width - labelWidth - separator.length);
  const role = value === MISSING ? (options.missingRole ?? 'muted') : (options.role ?? 'foreground');
  const pieces = options.compact || !options.wrap
    ? [truncateDisplay(value, contentWidth)]
    : wrapDisplay(value, contentWidth);
  pieces.forEach((piece, index) => {
    const labelCell = index === 0
      ? alignCell(label, labelWidth, 'left')
      : ' '.repeat(labelWidth);
    lines.push(clip(line(
      span(`${labelCell}${separator}`, 'secondary'),
      span(piece, role),
    ), width));
  });
}

function pushLongValue(
  lines: StyledLine[],
  label: string,
  value: unknown,
  width: number,
): void {
  const text = textOrMissing(value);
  if (text === MISSING) {
    const labelWidth = Math.max(1, width - 2);
    const shownLabel = truncateDisplay(label, labelWidth);
    const gap = width - displayWidth(shownLabel) >= 2 ? '  ' : ' ';
    lines.push(clip(line(
      span(shownLabel, 'secondary'),
      span(gap, 'muted'),
      span(MISSING, 'warning'),
    ), width));
    return;
  }
  const oneLineWidth = displayWidth(label) + 2 + displayWidth(text);
  if (oneLineWidth <= width) {
    lines.push(clip(line(
      span(label, 'secondary'),
      span('  ', 'muted'),
      span(text, 'foreground'),
    ), width));
    return;
  }
  lines.push(clip(line(span(label, 'secondary')), width));
  for (const piece of wrapDisplay(text, Math.max(1, width - 2))) {
    lines.push(clip(line(span(`  ${piece}`, 'foreground')), width));
  }
}

function planEditorFallback(plan: ResearchPlan): Record<string, string> {
  const protocol = plan.protocol;
  return {
    hypothesis: plan.hypothesis ?? '',
    falsification_criteria: protocol?.falsification_criteria ?? '',
    validation_start: protocol?.validation?.start ?? '',
    validation_end: protocol?.validation?.end ?? '',
    notes: plan.notes ?? protocol?.notes ?? '',
    primary_metric_horizon: protocol?.primary_metric?.horizon ?? '',
    primary_metric_metric: protocol?.primary_metric?.metric ?? '',
    primary_metric_role: protocol?.primary_metric?.role ?? '',
  };
}

export function planEditPatch(values: Record<string, string>): Record<string, unknown> {
  const patch: Record<string, unknown> = {};
  if ('hypothesis' in values) {
    patch.hypothesis = values.hypothesis;
  }
  if ('falsification_criteria' in values) {
    patch.falsification_criteria = values.falsification_criteria;
  }
  if ('validation_start' in values || 'validation_end' in values) {
    const start = (values.validation_start ?? '').trim();
    const end = (values.validation_end ?? '').trim();
    patch.validation = start === '' && end === '' ? null : { start, end };
  }
  if ('notes' in values) {
    const notes = (values.notes ?? '').trim();
    patch.notes = notes === '' ? null : notes;
  }
  if (
    'primary_metric_horizon' in values
    || 'primary_metric_metric' in values
    || 'primary_metric_role' in values
  ) {
    patch.primary_metric = {
      horizon: (values.primary_metric_horizon ?? '').trim(),
      metric: (values.primary_metric_metric ?? '').trim(),
      role: (values.primary_metric_role ?? '').trim(),
    };
  }
  return patch;
}

export function buildResearchPlanLines(
  plan: ResearchPlan,
  options: { width: number; variant?: 'overlay' | 'inspector'; error?: string | null },
): StyledLine[] {
  const width = safeWidth(options.width);
  const compact = options.variant === 'inspector';
  const lines: StyledLine[] = [];
  const protocol = plan.protocol;
  const state = planStateMeta(plan.state);
  const labelWidth = compact ? 11 : 12;

  lines.push(clip(line(
    span(`${SYMBOLS.result} `, 'accent', true),
    span('RESEARCH PLAN', 'heading', true),
    span(`  rev ${numberOrMissing(plan.revision)}`, 'secondary'),
  ), width));
  lines.push(clip(line(
    span('plan ', 'secondary'),
    span(truncateDisplay(textOrMissing(plan.plan_id), Math.max(1, width - 5)), 'foreground'),
  ), width));
  lines.push(clip(line(
    span('State', 'secondary'),
    span(' '.repeat(Math.max(1, labelWidth - 5)), 'muted'),
    span(`${SYMBOLS.pending} `, state.role),
    span(state.label, state.role, true),
    ...(plan.state === 'awaiting_confirmation' ? [span(' (Pending)', 'warning')] : []),
  ), width));
  lines.push(clip(line(
    span('Checks', 'secondary'),
    span(' '.repeat(Math.max(1, labelWidth - 6)), 'muted'),
    span('Unverified', 'warning'),
  ), width));
  if (!compact) lines.push({ spans: [] });

  lines.push(clip(line(span('Hypothesis', 'heading', true)), width));
  pushTextBlock(lines, textOrMissing(plan.hypothesis), width, {
    compact,
    role: textOrMissing(plan.hypothesis) === MISSING ? 'warning' : 'foreground',
  });

  pushLabeledValue(lines, 'Universe', textOrMissing(protocol?.universe), width, {
    compact,
    labelWidth,
    wrap: !compact,
  });
  pushLabeledValue(
    lines,
    'Market',
    `${textOrMissing(protocol?.market)} · as_of ${textOrMissing(protocol?.as_of)}`,
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(
    lines,
    'Training',
    rangeText(protocol?.train_start, protocol?.train_end),
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(
    lines,
    'Validation',
    protocol?.validation
      ? rangeText(protocol.validation.start, protocol.validation.end)
      : MISSING,
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(lines, 'Horizons', horizonList(protocol?.prediction_horizons), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Metrics', metricList(protocol?.metrics), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Primary', primarySpecText(protocol?.primary_metric), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Control', textOrMissing(protocol?.control_text), width, {
    compact,
    labelWidth,
    wrap: !compact,
  });
  pushLabeledValue(lines, 'Variant', textOrMissing(protocol?.variant_text), width, {
    compact,
    labelWidth,
    wrap: !compact,
  });

  lines.push(clip(line(span('Falsification', 'heading', true)), width));
  pushTextBlock(lines, textOrMissing(protocol?.falsification_criteria), width, {
    compact,
    role: textOrMissing(protocol?.falsification_criteria) === MISSING ? 'warning' : 'foreground',
  });
  const notes = plan.notes ?? protocol?.notes ?? null;
  if (notes !== null && notes !== undefined) {
    pushLabeledValue(lines, 'Notes', textOrMissing(notes), width, {
      compact,
      labelWidth,
      wrap: !compact,
      role: 'secondary',
    });
  }

  if (options.error) {
    lines.push({ spans: [] });
    appendErrorLines(lines, options.error, width);
  }
  if (!compact) {
    lines.push({ spans: [] });
    lines.push(clip(line(span('Enter Approve · e Edit · Esc Cancel', 'secondary')), width));
  }
  return lines;
}

export function buildPlanEditorLines(
  plan: ResearchPlan,
  fieldIndex: number,
  values: Record<string, string>,
  options: { width: number; error?: string | null },
): StyledLine[] {
  const width = safeWidth(options.width);
  const lines: StyledLine[] = [];
  const fallback = planEditorFallback(plan);
  const safeIndex = Number.isFinite(fieldIndex)
    ? Math.min(Math.max(0, Math.floor(fieldIndex)), Math.max(0, PLAN_EDIT_FIELDS.length - 1))
    : 0;

  lines.push(clip(line(
    span(`${SYMBOLS.result} `, 'accent', true),
    span('RESEARCH PLAN', 'heading', true),
    span(`  Edit · rev ${numberOrMissing(plan.revision)}`, 'secondary'),
  ), width));

  const labelWidth = width >= 60
    ? 22
    : Math.max(10, Math.min(18, Math.floor(width * 0.45)));
  PLAN_EDIT_FIELDS.forEach((field, index) => {
    const selected = index === safeIndex;
    const rawValue = typeof values[field.key] === 'string'
      ? values[field.key]!
      : (fallback[field.key] ?? '');
    const valueText = rawValue.trim().length > 0 ? rawValue : MISSING;
    const marker = selected ? `${SYMBOLS.selected} ` : '  ';
    const valueWidth = Math.max(1, width - 2 - labelWidth);
    const row = line(
      span(marker, selected ? 'accent' : 'muted', selected),
      span(alignCell(field.label, labelWidth, 'left'), selected ? 'accent' : 'secondary', selected),
      span(
        truncateDisplay(valueText, valueWidth),
        valueText === MISSING ? 'muted' : selected ? 'strong' : 'foreground',
        selected,
      ),
    );
    lines.push(selected ? fillLineBackground(row, width, 'border') : clip(row, width));
  });

  lines.push({ spans: [] });
  const protocol = plan.protocol;
  const readOnlyLabelWidth = Math.min(19, Math.max(10, width - 8));
  const readOnlyValueWidth = Math.max(1, width - readOnlyLabelWidth - 2);
  for (const [label, value] of [
    ['Control (read-only)', textOrMissing(protocol?.control_text)],
    ['Variant (read-only)', textOrMissing(protocol?.variant_text)],
  ] as const) {
    lines.push(clip(line(
      span(alignCell(label, readOnlyLabelWidth, 'left'), 'secondary'),
      span('  ', 'muted'),
      span(truncateDisplay(value, readOnlyValueWidth), value === MISSING ? 'muted' : 'foreground'),
    ), width));
  }

  if (options.error) {
    lines.push({ spans: [] });
    appendErrorLines(lines, options.error, width);
  }
  lines.push({ spans: [] });
  lines.push(clip(line(span('Tab Next · Enter Save · Esc Cancel', 'secondary')), width));
  return lines;
}

function experimentStageMeta(experiment: ExperimentSummary): { glyph: string; role: ColorRole } {
  if (experiment.plan_status === 'awaiting_confirmation') {
    return { glyph: SYMBOLS.pending, role: 'warning' };
  }
  if (experiment.plan_status === 'rejected') {
    return { glyph: SYMBOLS.failed, role: 'error' };
  }
  if (experiment.plan_status === 'stale') {
    return { glyph: SYMBOLS.cancelled, role: 'warning' };
  }
  if (experiment.run_status === 'running') {
    return { glyph: SYMBOLS.running, role: 'accent' };
  }
  if (experiment.run_status === 'queued') {
    return { glyph: SYMBOLS.pending, role: 'warning' };
  }
  if (experiment.run_status === 'failed') {
    return { glyph: SYMBOLS.failed, role: 'error' };
  }
  if (experiment.run_status === 'cancelled') {
    return { glyph: SYMBOLS.cancelled, role: 'warning' };
  }
  if (experiment.run_status === 'completed') {
    return { glyph: SYMBOLS.completed, role: 'success' };
  }
  if (experiment.plan_status === 'approved') {
    return { glyph: SYMBOLS.dot, role: 'accent' };
  }
  return { glyph: SYMBOLS.pending, role: 'muted' };
}

export function buildExperimentRegistryLines(
  experiments: ExperimentSummary[],
  options: {
    width: number;
    selectedIndex: number;
    checkedIds: string[];
    error?: string | null;
    maxHeight?: number;
    windowStart?: number;
  },
): StyledLine[] {
  const width = safeWidth(options.width);
  const lines: StyledLine[] = [];
  const list = Array.isArray(experiments) ? experiments : [];
  const checked = new Set(Array.isArray(options.checkedIds) ? options.checkedIds : []);

  lines.push(clip(line(
    span(`${SYMBOLS.result} `, 'accent', true),
    span('EXPERIMENTS', 'heading', true),
    span(`  ${list.length}`, 'secondary'),
  ), width));
  if (options.error) {
    appendErrorLines(lines, options.error, width);
  }
  lines.push({ spans: [] });

  if (list.length === 0) {
    lines.push(clip(line(span('No registered experiments', 'secondary')), width));
  } else {
    const safeSelected = Number.isFinite(options.selectedIndex)
      ? Math.min(Math.max(0, Math.floor(options.selectedIndex)), list.length - 1)
      : 0;
    let maxRows: number | null = null;
    if (typeof options.maxHeight === 'number' && Number.isFinite(options.maxHeight)) {
      const errorLines = options.error ? wrapDisplay(String(options.error), width).length : 0;
      maxRows = Math.max(1, Math.max(1, Math.floor(options.maxHeight)) - 4 - errorLines);
    }
    let windowStart = 0;
    if (maxRows !== null && list.length > maxRows) {
      const maxStart = list.length - maxRows;
      if (typeof options.windowStart === 'number' && Number.isFinite(options.windowStart)) {
        windowStart = Math.min(Math.max(0, Math.floor(options.windowStart)), maxStart);
      }
      if (safeSelected < windowStart) windowStart = safeSelected;
      else if (safeSelected >= windowStart + maxRows) windowStart = safeSelected - maxRows + 1;
      windowStart = Math.min(Math.max(0, windowStart), maxStart);
    }
    const windowEnd = maxRows === null ? list.length : Math.min(list.length, windowStart + maxRows);
    list.slice(windowStart, windowEnd).forEach((experiment, visibleIndex) => {
      const index = windowStart + visibleIndex;
      const selected = index === safeSelected;
      const isChecked = checked.has(experiment.id);
      const stage = experimentStageMeta(experiment);
      const id = textOrMissing(experiment.id);
      const stageText = textOrMissing(experiment.stage);
      const metricText = primaryMetricText(experiment.primary_metric);
      const duplicate = textOrMissing(experiment.duplicate_of);
      const duplicateText = duplicate === MISSING ? '' : `dup ${duplicate}`;
      const markerText = `${selected ? SYMBOLS.selected : ' '}${isChecked ? SYMBOLS.completed : ' '} `;
      const markerRole: ColorRole = isChecked
        ? (selected ? 'accent' : 'success')
        : selected
          ? 'accent'
          : 'muted';

      const rightBudget = width >= 80
        ? 38
        : width >= 60
          ? 30
          : Math.max(8, Math.floor(width * 0.38));
      const showDuplicate = duplicateText.length > 0;
      const duplicateShown = showDuplicate
        ? truncateDisplay(duplicateText, Math.min(20, Math.max(8, rightBudget)))
        : '';
      const metricBudget = Math.max(
        4,
        rightBudget - (duplicateShown ? displayWidth(duplicateShown) + 2 : 0),
      );
      const rightSpans: StyledSpan[] = [
        span(
          truncateDisplay(metricText, metricBudget),
          experiment.primary_metric ? 'foreground' : 'muted',
        ),
      ];
      if (duplicateShown) {
        rightSpans.push(span(`  ${duplicateShown}`, 'warning'));
      }

      const rightWidth = rightSpans.reduce((total, item) => total + displayWidth(item.text), 0);
      const leftBudget = Math.max(8, width - Math.min(rightWidth + 1, Math.floor(width * 0.55)));
      const idBudget = Math.max(6, leftBudget - displayWidth(markerText) - 1);
      const idShown = truncateDisplay(id, idBudget);
      const stageBudget = Math.max(
        0,
        leftBudget - displayWidth(markerText) - displayWidth(idShown) - 1,
      );
      const leftSpans: StyledSpan[] = [
        span(markerText, markerRole, selected || isChecked),
        span(idShown, selected ? 'accent' : 'strong', selected),
      ];
      if (stageBudget >= 4) {
        leftSpans.push(span(` ${truncateDisplay(stageText, stageBudget)}`, stage.role));
      }

      const row = twoSided(leftSpans, rightSpans, width);
      lines.push(selected ? fillLineBackground(row, width, 'border') : clip(row, width));
    });
  }

  lines.push({ spans: [] });
  lines.push(clip(line(
    span('Enter Inspect · Space Select · d Compare · r Reproduce · Esc Close', 'secondary'),
  ), width));
  return lines;
}

function evidenceStatusRole(status: string): ColorRole {
  if (status === 'completed') return 'success';
  if (status === 'failed' || status === 'unavailable') return 'error';
  if (status === 'running') return 'accent';
  if (status === 'queued' || status === 'pending' || status === 'interrupted') return 'warning';
  return 'muted';
}

function scopeText(detail: ExperimentDetail): string {
  const snapshot = detail.active_plan?.scope_snapshot;
  if (snapshot && typeof snapshot === 'object') {
    const parts = ['market', 'universe', 'as_of']
      .map((key) => (typeof snapshot[key] === 'string' ? snapshot[key] : null))
      .filter((value): value is string => value !== null && value.trim().length > 0);
    if (parts.length > 0) return parts.join(' · ');
  }
  const protocol = detail.active_plan?.protocol;
  if (protocol && (textOrMissing(protocol.market) !== MISSING || textOrMissing(protocol.universe) !== MISSING)) {
    return `${textOrMissing(protocol.market)} · ${textOrMissing(protocol.universe)} · as_of ${textOrMissing(protocol.as_of)}`;
  }
  return MISSING;
}

function pushDetailProtocol(
  lines: StyledLine[],
  detail: ExperimentDetail,
  width: number,
): void {
  lines.push(clip(line(span('Protocol', 'heading', true)), width));
  const protocol = detail.active_plan?.protocol;
  if (!protocol) {
    lines.push(clip(line(span(`  ${MISSING}`, 'warning')), width));
    return;
  }
  const labelWidth = width >= 60 ? 13 : 10;
  const compact = width < 60;
  pushLabeledValue(lines, 'Universe', textOrMissing(protocol.universe), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(
    lines,
    'Market',
    `${textOrMissing(protocol.market)} · as_of ${textOrMissing(protocol.as_of)}`,
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(
    lines,
    'Training',
    rangeText(protocol.train_start, protocol.train_end),
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(
    lines,
    'Validation',
    protocol.validation
      ? rangeText(protocol.validation.start, protocol.validation.end)
      : MISSING,
    width,
    { compact, labelWidth, wrap: false },
  );
  pushLabeledValue(lines, 'Horizons', horizonList(protocol.prediction_horizons), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Metrics', metricList(protocol.metrics), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Primary', primarySpecText(protocol.primary_metric), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Control', textOrMissing(protocol.control_text), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Variant', textOrMissing(protocol.variant_text), width, {
    compact,
    labelWidth,
    wrap: false,
  });
  pushLabeledValue(lines, 'Falsification', textOrMissing(protocol.falsification_criteria), width, {
    compact,
    labelWidth,
    wrap: !compact,
  });
}

function pushEvidenceLines(
  lines: StyledLine[],
  evidence: ExperimentEvidence[],
  width: number,
): void {
  const rows = Array.isArray(evidence) ? evidence : [];
  lines.push(clip(line(
    span('Evidence', 'heading', true),
    span(`  ${rows.length}`, 'secondary'),
  ), width));
  if (rows.length === 0) {
    lines.push(clip(line(span(`  ${MISSING}`, 'muted')), width));
    return;
  }
  for (const item of rows) {
    const status = textOrMissing(item.status);
    const role = evidenceStatusRole(status);
    const evaluationId = textOrMissing(item.evaluation_id);
    const revision = numberOrMissing(item.plan_revision);
    const attempts = numberOrMissing(item.attempts);
    lines.push(clip(line(
      span(`  ${SYMBOLS.bullet} `, role),
      span(truncateDisplay(evaluationId, Math.max(8, Math.min(24, width - 16))), 'foreground'),
      span(` · ${status}`, role),
      span(` · rev ${revision}`, 'secondary'),
      span(` · attempts ${attempts}`, 'muted'),
    ), width));
    if (typeof item.reason === 'string' && item.reason.trim()) {
      for (const piece of wrapDisplay(item.reason.trim(), Math.max(1, width - 4))) {
        lines.push(clip(line(span(`    ${piece}`, 'warning')), width));
      }
    }
  }
}

function pushArtifactLines(
  lines: StyledLine[],
  artifacts: ExperimentArtifact[],
  width: number,
): void {
  const rows = Array.isArray(artifacts) ? artifacts : [];
  lines.push(clip(line(
    span('Artifacts', 'heading', true),
    span(`  ${rows.length}`, 'secondary'),
  ), width));
  if (rows.length === 0) {
    lines.push(clip(line(span(`  ${MISSING}`, 'muted')), width));
    return;
  }
  for (const artifact of rows) {
    const kind = textOrMissing(artifact.kind);
    const path = textOrMissing(artifact.path);
    const sha = typeof artifact.sha256 === 'string' && artifact.sha256.trim()
      ? truncateDisplay(artifact.sha256.trim(), 16)
      : MISSING;
    const pathWidth = Math.max(8, width - displayWidth(kind) - displayWidth(sha) - 10);
    lines.push(clip(line(
      span(`  ${SYMBOLS.bullet} `, 'secondary'),
      span(`${kind} `, 'secondary'),
      span(truncateDisplay(path, pathWidth), 'foreground'),
      span(` · sha256 ${sha}`, 'muted'),
    ), width));
  }
}

function pushCheckLines(
  lines: StyledLine[],
  checks: ExperimentCheck[],
  width: number,
): void {
  const rows = Array.isArray(checks) ? checks : [];
  lines.push(clip(line(
    span('Checks', 'heading', true),
    span(`  ${rows.length}`, 'secondary'),
  ), width));
  if (rows.length === 0) {
    lines.push(clip(line(span(`  ${MISSING}`, 'muted')), width));
    return;
  }
  const nameWidth = Math.min(24, Math.max(10, Math.floor(width * 0.35)));
  for (const check of rows) {
    const meta = CHECK_STATE_META[check.state] ?? {
      label: textOrMissing(check.state),
      glyph: SYMBOLS.pending,
      role: 'warning' as ColorRole,
    };
    const name = truncateDisplay(textOrMissing(check.name), nameWidth);
    lines.push(clip(line(
      span(`${meta.glyph} `, meta.role),
      span(alignCell(name, nameWidth, 'left'), 'foreground'),
      span(`  ${meta.label}`, meta.role, true),
    ), width));
    if (typeof check.detail === 'string' && check.detail.trim()) {
      for (const piece of wrapDisplay(check.detail.trim(), Math.max(1, width - 4))) {
        lines.push(clip(line(span(`    ${piece}`, 'secondary')), width));
      }
    }
  }
}

export function buildExperimentDetailLines(
  detail: ExperimentDetail,
  options: { width: number },
): StyledLine[] {
  const width = safeWidth(options.width);
  const lines: StyledLine[] = [];
  const stage = experimentStageMeta(detail);
  const activePlan = detail.active_plan;

  lines.push(clip(line(
    span(`${SYMBOLS.result} `, 'accent', true),
    span('EXPERIMENT', 'heading', true),
    span(`  ${textOrMissing(detail.id)}`, 'secondary'),
  ), width));
  lines.push(clip(line(
    span(textOrMissing(detail.title), 'strong', true),
    span(` ${SYMBOLS.separator} `, 'muted'),
    span(textOrMissing(detail.stage), stage.role),
    span(` ${SYMBOLS.separator} `, 'muted'),
    span(`rev ${numberOrMissing(detail.active_revision)}`, 'secondary'),
  ), width));
  lines.push(clip(line(
    span('Primary metric', 'secondary'),
    span('  ', 'muted'),
    span(
      primaryMetricText(detail.primary_metric),
      detail.primary_metric ? 'foreground' : 'muted',
    ),
  ), width));

  lines.push({ spans: [] });
  lines.push(clip(line(span('Hypothesis', 'heading', true)), width));
  const hypothesis = textOrMissing(activePlan?.hypothesis);
  for (const piece of wrapDisplay(hypothesis, Math.max(1, width - 2))) {
    lines.push(clip(line(
      span(`  ${piece}`, hypothesis === MISSING ? 'warning' : 'foreground'),
    ), width));
  }

  lines.push({ spans: [] });
  pushDetailProtocol(lines, detail, width);

  lines.push({ spans: [] });
  lines.push(clip(line(span('Scope', 'heading', true)), width));
  const scope = scopeText(detail);
  lines.push(clip(line(
    span('  ', 'secondary'),
    span(
      truncateDisplay(scope, Math.max(1, width - 2)),
      scope === MISSING ? 'warning' : 'foreground',
    ),
  ), width));
  pushLongValue(lines, 'Dataset fingerprint', detail.dataset_fingerprint, width);
  pushLongValue(lines, 'Config fingerprint', detail.config_fingerprint, width);
  pushLongValue(lines, 'Plan fingerprint', activePlan?.plan_fingerprint ?? null, width);
  pushLongValue(lines, 'Code version', detail.code_version, width);

  lines.push({ spans: [] });
  pushEvidenceLines(lines, detail.evidence, width);

  lines.push({ spans: [] });
  pushArtifactLines(lines, detail.artifacts, width);

  lines.push({ spans: [] });
  pushCheckLines(lines, detail.checks, width);

  return lines;
}

function humanizeField(field: string): string {
  const normalized = field.trim().replace(/_/g, ' ');
  if (!normalized) return '';
  return `${normalized.charAt(0).toUpperCase()}${normalized.slice(1)}`;
}

function scalarText(value: unknown): string {
  if (value === null || value === undefined) return MISSING;
  if (typeof value === 'string') {
    const clean = value.replace(/\s+/g, ' ').trim();
    return clean || MISSING;
  }
  if (typeof value === 'number') {
    return Number.isFinite(value) ? String(value) : MISSING;
  }
  if (typeof value === 'boolean') return String(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return MISSING;
    const items = value.map((item) => scalarText(item)).filter((item) => item !== MISSING);
    return items.length > 0 ? items.join(', ') : MISSING;
  }
  if (typeof value === 'object') {
    try {
      const serialized = JSON.stringify(value);
      return serialized && serialized !== '{}' ? serialized : MISSING;
    } catch {
      return MISSING;
    }
  }
  return MISSING;
}

function compareValueText(value: unknown): string {
  if (value === null || value === undefined) return MISSING;
  if (typeof value === 'string') {
    const clean = value.replace(/\s+/g, ' ').trim();
    return clean || MISSING;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return scalarText(value);
  }
  if (Array.isArray(value)) {
    return scalarText(value);
  }
  if (typeof value === 'object') {
    try {
      const entries = Object.entries(value as Record<string, unknown>)
        .filter(([, item]) => item !== undefined)
        .map(([key, item]) => `${key}=${scalarText(item)}`);
      return entries.length > 0 ? entries.join(' · ') : MISSING;
    } catch {
      return MISSING;
    }
  }
  return MISSING;
}

function optionalDeltaText(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === 'string' && value.trim() === '') return null;
  return compareValueText(value);
}

interface CompareDisplayRow {
  label: string;
  base: string;
  current: string;
  delta: string;
  changed: boolean;
}

export function buildExperimentCompareLines(
  comparison: ExperimentComparison,
  options: { width: number },
): StyledLine[] {
  const width = safeWidth(options.width);
  const lines: StyledLine[] = [];
  const baseId = textOrMissing(comparison.base?.id);
  const currentId = textOrMissing(comparison.current?.id);
  const rawRows: ExperimentComparisonRow[] = Array.isArray(comparison.rows) && comparison.rows.length > 0
    ? comparison.rows
    : Array.isArray(comparison.diff)
      ? comparison.diff
      : [];

  lines.push(clip(line(span('EXPERIMENT DIFF', 'heading', true)), width));
  lines.push(clip(line(
    span(baseId, 'strong', true),
    span(` ${SYMBOLS.arrow} `, 'accent'),
    span(currentId, 'strong', true),
  ), width));
  lines.push({ spans: [] });

  const displayRows: CompareDisplayRow[] = rawRows.map((row) => {
    const explicitLabel = typeof row.label === 'string' ? row.label.trim() : '';
    const field = typeof row.field === 'string' ? row.field : '';
    const label = explicitLabel || humanizeField(field) || MISSING;
    const changed = Boolean(row.changed);
    const delta = optionalDeltaText(row.delta) ?? (changed ? 'changed' : MISSING);
    return {
      label,
      base: compareValueText(row.base),
      current: compareValueText(row.current),
      delta,
      changed,
    };
  });

  if (displayRows.length === 0) {
    lines.push(clip(line(span('No comparison rows recorded', 'secondary')), width));
    return lines;
  }

  if (width < 62) {
    for (const row of displayRows) {
      lines.push(clip(line(
        span(truncateDisplay(row.label, Math.max(1, width)), row.changed ? 'accent' : 'secondary', row.changed),
      ), width));
      const prefixWidth = 11;
      const valueWidth = Math.max(1, width - prefixWidth);
      lines.push(clip(line(
        span(alignCell('  Base', prefixWidth, 'left'), 'secondary'),
        span(truncateDisplay(row.base, valueWidth), 'secondary'),
      ), width));
      lines.push(clip(line(
        span(alignCell('  Current', prefixWidth, 'left'), 'secondary'),
        span(truncateDisplay(row.current, valueWidth), row.changed ? 'strong' : 'foreground', row.changed),
      ), width));
      lines.push(clip(line(
        span(alignCell('  Δ', prefixWidth, 'left'), 'secondary'),
        span(
          truncateDisplay(row.delta, valueWidth),
          row.changed ? 'accent' : 'muted',
          row.changed,
        ),
      ), width));
    }
    return lines;
  }

  const labelWidth = Math.min(21, Math.max(12, Math.floor(width * 0.25)));
  const deltaWidth = 10;
  const columnWidth = Math.max(10, Math.floor((width - labelWidth - deltaWidth - 6) / 2));
  lines.push(clip(line(
    span(alignCell('Field', labelWidth, 'left'), 'secondary', true),
    span(`  ${alignCell('Base', columnWidth, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Current', columnWidth, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Δ', deltaWidth, 'right')}`, 'secondary', true),
  ), width));
  for (const row of displayRows) {
    lines.push(clip(line(
      span(
        alignCell(truncateDisplay(row.label, labelWidth), labelWidth, 'left'),
        row.changed ? 'accent' : 'secondary',
        row.changed,
      ),
      span(
        `  ${alignCell(truncateDisplay(row.base, columnWidth), columnWidth, 'left')}`,
        'secondary',
      ),
      span(
        `  ${alignCell(truncateDisplay(row.current, columnWidth), columnWidth, 'left')}`,
        row.changed ? 'strong' : 'foreground',
        row.changed,
      ),
      span(
        `  ${alignCell(truncateDisplay(row.delta, deltaWidth), deltaWidth, 'right')}`,
        row.changed ? 'accent' : 'muted',
        row.changed,
      ),
    ), width));
  }
  return lines;
}
