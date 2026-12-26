import { buildArtifactListLines } from '../components/quant/ResearchArtifact.js';
import {
  agentStatusGlyph,
  agentStatusRole,
} from '../components/quant/AgentPipeline.js';
import {
  clipStyledLine,
  fillLineBackground,
  line,
  padSurfacePanel,
  prefixTimelineRail,
  span,
  spansWidth,
  twoSided,
  type ColorRole,
  type StyledLine,
  type StyledSpan,
} from '../components/quant/lines.js';
import { buildHeaderTextLines } from '../components/header-lines.js';
import type {
  ArtifactType,
  ResearchArtifactData,
} from '../components/quant/types.js';
import {
  alignCell,
  displayWidth,
  truncateDisplay,
  truncateMiddle,
  wrapDisplay,
} from '../layout.js';
import { renderMarkdownLines } from '../markdown.js';
import { SYMBOLS } from '../symbols.js';
import type {
  ExperimentSummary,
  ResearchPlan,
  ShowData,
} from '../bridge/protocol.js';
import { buildResearchPlanLines } from './experiment-builders.js';
import {
  evaluationCards,
  projectTurns,
  type EvaluationCard,
  type HorizonSummary,
  type LiveTurn,
  type ToolCard,
  type TurnView,
  type TokenTotals,
} from '../view.js';

export type SessionFocus = 'composer' | 'transcript' | 'inspector';

export interface SessionSuggestion {
  kind: 'command' | 'artifact';
  value: string;
  label: string;
  description: string;
}

export interface SessionComposerState {
  width: number;
  draft: string;
  focus: SessionFocus;
  running: boolean;
  cancelling: boolean;
  suggestions: SessionSuggestion[];
  suggestionIndex: number;
  overlayOpen: boolean;
  message: string | null;
  lastError: string | null;
  scrollNotice: string | null;
  exitArmed: boolean;
  placeholder?: string;
  idleHint?: string;
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function formatNumber(value: unknown, digits: number, signed = false): string {
  const number = finite(value);
  if (number === null) return '—';
  const sign = signed && number > 0 ? '+' : '';
  return `${sign}${number.toFixed(digits)}`;
}

function formatRatio(value: unknown, digits = 1, signed = false): string {
  const number = finite(value);
  if (number === null) return '—';
  const scaled = number * 100;
  const sign = signed && scaled > 0 ? '+' : '';
  return `${sign}${scaled.toFixed(digits)}%`;
}

function formatClock(iso: string | null): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const hours = String(date.getHours()).padStart(2, '0');
  const minutes = String(date.getMinutes()).padStart(2, '0');
  return `${hours}:${minutes}`;
}

export function formatCompactTokens(value: number): string {
  if (!Number.isFinite(value) || value < 0) return '—';
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  return String(Math.round(value));
}

function shortId(value: string): string {
  return value.slice(0, 8);
}

export function turnStatusMeta(status: string): { glyph: string; role: ColorRole; label: string } {
  if (status === 'completed') return { glyph: SYMBOLS.completed, role: 'success', label: 'Research summary' };
  if (status === 'running') return { glyph: SYMBOLS.running, role: 'accent', label: 'Researching' };
  if (status === 'failed') return { glyph: SYMBOLS.failed, role: 'error', label: 'Failed' };
  if (status === 'cancelled' || status === 'interrupted') return { glyph: SYMBOLS.cancelled, role: 'warning', label: status === 'interrupted' ? 'Interrupted' : 'Cancelled' };
  if (status === 'timed_out' || status === 'budget_exhausted') {
    return { glyph: SYMBOLS.cancelled, role: 'warning', label: status === 'timed_out' ? 'Timed out' : 'Budget exhausted' };
  }
  return { glyph: SYMBOLS.pending, role: 'muted', label: status || 'Idle' };
}

function parseJsonValue(text: string | null | undefined): unknown {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function describeValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

interface ToolSummary {
  summary: string;
  details: string[];
}

export function toolSummary(tool: ToolCard): ToolSummary {
  const rawArgs = parseJsonValue(tool.arguments);
  const args = asRecord(rawArgs);
  const rawOutput = parseJsonValue(tool.output);
  const output = asRecord(rawOutput);
  const ok = typeof output?.ok === 'boolean' ? output.ok : null;
  const result = asRecord(output?.result) ?? (rawOutput !== null && typeof rawOutput !== 'object' ? { value: rawOutput } : null);
  const error = asRecord(output?.error);
  const errorMessage = typeof error?.message === 'string' ? error.message : null;
  let summary = '';
  const detailLines: string[] = [];

  if (args) {
    const pairs = Object.entries(args).map(([key, value]) => `${key}=${describeValue(value)}`);
    if (pairs.length > 0) {
      detailLines.push(`args  ${pairs.join('  ')}`);
    } else {
      detailLines.push('args  {}');
    }
  } else if (tool.arguments) {
    detailLines.push(`args  ${tool.arguments}`);
  }

  if (ok === false) {
    summary = errorMessage ?? 'tool failed';
  } else if (tool.name === 'list_features' && result) {
    const features = Array.isArray(result.features) ? result.features : [];
    const asOf = result.as_of ? ` · as_of ${String(result.as_of)}` : '';
    summary = `${features.length} approved fields${asOf}`;
  } else if (tool.name === 'validate_expression' && result) {
    const rendered = typeof result.rendered === 'string' ? result.rendered : describeValue(result.expression);
    summary = rendered;
  } else if (tool.name === 'recall_evidence' && result) {
    const evidence = Array.isArray(result.evidence) ? result.evidence.length : 0;
    const configured = result.memory_configured === true ? 'on' : 'off';
    summary = `${evidence} evidence · memory ${configured}`;
  } else if ((tool.name === 'submit_pair_evaluation' || tool.name === 'get_pair_evaluation') && result) {
    const evaluationId = typeof result.evaluation_id === 'string' ? shortId(result.evaluation_id) : 'evaluation';
    const status = typeof result.status === 'string' ? result.status : 'unknown';
    summary = `${evaluationId} · ${status}`;
  } else if (result) {
    const rendered = typeof result.rendered === 'string'
      ? result.rendered
      : typeof result.name === 'string'
        ? result.name
        : null;
    if (rendered) {
      summary = rendered;
    } else {
      const entries = Object.entries(result);
      summary = entries.length <= 4 && entries.every(([, value]) => typeof value !== 'object')
        ? entries.map(([key, value]) => `${key}=${describeValue(value)}`).join(' · ')
        : `result · ${entries.length} fields`;
    }
  } else if (typeof rawOutput === 'string') {
    summary = rawOutput;
  } else if (tool.output) {
    summary = tool.output.replace(/\s+/g, ' ').trim();
  } else {
    summary = tool.status === 'running' ? 'running…' : tool.status;
  }

  if (ok === true && result) {
    if (tool.name === 'list_features' && Array.isArray(result.features)) {
      detailLines.push(`fields  ${result.features.map((item) => String(item)).join(', ')}`);
    } else if (tool.name === 'validate_expression') {
      if (typeof result.rendered === 'string') detailLines.push(`rendered  ${result.rendered}`);
      if (Array.isArray(result.features)) detailLines.push(`uses  ${result.features.map((item) => String(item)).join(', ')}`);
    } else if (tool.name === 'recall_evidence') {
      detailLines.push(`out  ${describeValue(result)}`);
    } else if (tool.name === 'submit_pair_evaluation' || tool.name === 'get_pair_evaluation') {
      detailLines.push(`out  evaluation ${String(result.evaluation_id ?? '—')} · status ${String(result.status ?? '—')} · attempts ${String(result.attempts ?? '—')}`);
    } else {
      detailLines.push(`out  ${describeValue(result)}`);
    }
  } else if (tool.output && ok !== false) {
    for (const row of tool.output.split('\n')) {
      if (row.trim()) detailLines.push(`out  ${row.trim()}`);
    }
  } else if (ok === false) {
    detailLines.push(`error  ${errorMessage ?? 'tool execution failed'}`);
  }
  return { summary, details: detailLines };
}

function wrapPrefixed(prefix: string, value: string, width: number): StyledLine[] {
  const safeWidth = Math.max(8, width);
  const available = Math.max(4, safeWidth - displayWidth(prefix));
  return wrapDisplay(value, available).map((text) => line(span(prefix, 'muted'), span(text, 'foreground')));
}

function timelineUserHeader(meta: string): StyledLine {
  return line(
    span(`${SYMBOLS.brandDetail} `, 'accent', true),
    span('You', 'heading', true),
    span(` ${SYMBOLS.separator} `, 'muted'),
    span(meta, 'muted'),
  );
}

function timelineAgentHeader(
  label: string,
  role: ColorRole,
  turnId: number | null,
  leadingGlyph?: string,
): StyledLine {
  const spans: StyledSpan[] = [
    span(`${SYMBOLS.agent} `, 'accent', true),
    span('AlphaX Agent', 'heading', true),
    span(' · ', 'muted'),
    span(`${leadingGlyph ? `${leadingGlyph} ` : ''}${label}`, role, role === 'accent'),
  ];
  if (turnId !== null) {
    spans.push(span(` · #${turnId}`, 'muted'));
  }
  return line(...spans);
}

function railMarkdown(text: string, width: number): StyledLine[] {
  return renderMarkdownLines(text, Math.max(8, width - 2))
    .map((entry) => prefixTimelineRail(entry, width));
}

function buildTurnLines(
  turn: TurnView,
  width: number,
  expandedTools: boolean,
): StyledLine[] {
  const lines: StyledLine[] = [];
  const status = turnStatusMeta(turn.status);
  const clock = formatClock(turn.startedAt);
  lines.push(timelineUserHeader(clock ?? `#${turn.turnId ?? '?'}`));
  for (const text of wrapDisplay(turn.prompt, Math.max(8, width - 2))) {
    lines.push(prefixTimelineRail(
      line(span(text, 'foreground')),
      width,
      { contentBackground: 'surface' },
    ));
  }
  lines.push({ spans: [] });
  lines.push(clipStyledLine(timelineAgentHeader(status.label, status.role, turn.turnId), width));
  if (turn.status === 'completed' && turn.answer) {
    lines.push(...railMarkdown(turn.answer, width));
  } else if (turn.status === 'completed') {
    lines.push(prefixTimelineRail(line(span('（无回复内容）', 'secondary')), width));
  } else {
    lines.push(prefixTimelineRail(line(span(
      turn.status === 'failed' ? '（本轮未完成）' : '（无完整回复）',
      'secondary',
    )), width));
  }
  if (turn.reason) {
    const reasonRole: ColorRole = turn.status === 'failed' ? 'error' : 'warning';
    for (const text of wrapDisplay(`原因：${turn.reason}`, Math.max(8, width - 2))) {
      lines.push(prefixTimelineRail(line(span(text, reasonRole)), width));
    }
  }
  lines.push(...buildToolLines(turn.tools, width, expandedTools));
  for (const compaction of turn.compactions) {
    lines.push(prefixTimelineRail(line(span(
      `[context compacted] covered ${String(compaction.covered_turns ?? '—')} turns · ${String(compaction.mode ?? '—')}`,
      'muted',
    )), width));
  }
  return lines;
}

function buildLiveLines(
  live: LiveTurn,
  width: number,
  expandedTools: boolean,
  cancelling: boolean,
  spinnerFrame = 0,
): StyledLine[] {
  const lines: StyledLine[] = [];
  lines.push(timelineUserHeader('current'));
  for (const text of wrapDisplay(live.prompt, Math.max(8, width - 2))) {
    lines.push(prefixTimelineRail(
      line(span(text, 'foreground')),
      width,
      { contentBackground: 'surface' },
    ));
  }
  lines.push({ spans: [] });
  lines.push(clipStyledLine(timelineAgentHeader(
    cancelling ? 'Cancelling' : 'Researching',
    cancelling ? 'warning' : 'accent',
    null,
    agentStatusGlyph('running', spinnerFrame),
  ), width));
  const text = live.sourceText.trim();
  if (text) {
    lines.push(...railMarkdown(text, width));
  } else {
    lines.push(prefixTimelineRail(line(span('等待模型响应…', 'secondary')), width));
  }
  if (live.reason) {
    for (const row of wrapDisplay(`原因：${live.reason}`, Math.max(8, width - 2))) {
      lines.push(prefixTimelineRail(line(span(row, 'warning')), width));
    }
  }
  lines.push(...buildToolLines(live.tools, width, expandedTools));
  for (const compaction of live.compactions) {
    lines.push(prefixTimelineRail(line(span(
      `[context compacted] covered ${String(compaction.covered_turns ?? '—')} turns · ${String(compaction.mode ?? '—')}`,
      'muted',
    )), width));
  }
  return lines;
}

function buildToolLines(tools: ToolCard[], width: number, expanded: boolean): StyledLine[] {
  if (tools.length === 0) return [];
  const lines: StyledLine[] = [];
  const summaries = tools.map((tool) => ({ tool, ...toolSummary(tool) }));
  const rowWidth = Math.max(8, width - 2);
  const nameWidth = Math.min(24, Math.max(...summaries.map((item) => displayWidth(item.tool.name)), 10));
  const runningCount = tools.filter((tool) => tool.status === 'running').length;
  const callMeta = `${tools.length} call${tools.length === 1 ? '' : 's'}${runningCount > 0 ? ` · ${runningCount} running` : ''}`;
  lines.push(prefixTimelineRail(line(
    span('TOOLS', 'heading', true),
    span(`  ${callMeta}`, 'secondary'),
    span(` · Ctrl+O ${expanded ? 'collapse' : 'details'}`, 'muted'),
  ), width));
  for (const item of summaries) {
    const statusRole = agentStatusRole(item.tool.status as never);
    const glyph = agentStatusGlyph(item.tool.status as never);
    const summaryWidth = Math.max(4, rowWidth - nameWidth - 6);
    const summary = truncateDisplay(item.summary, summaryWidth);
    lines.push(prefixTimelineRail(line(
      span(`  ${glyph} `, statusRole, item.tool.status === 'running'),
      span(alignCell(item.tool.name, nameWidth, 'left'), item.tool.status === 'pending' ? 'muted' : 'strong', item.tool.status === 'running'),
      span(`  ${summary}`, item.tool.status === 'failed' ? 'error' : 'secondary'),
    ), width));
    if (expanded) {
      const detailLines = item.details.slice(0, 14);
      for (const detail of detailLines) {
        const role: ColorRole = detail.startsWith('error') ? 'error' : detail.startsWith('out') ? 'foreground' : 'secondary';
        for (const wrapped of wrapDisplay(detail, Math.max(8, width - 7))) {
          lines.push(prefixTimelineRail(line(span(`    ${wrapped}`, role)), width));
        }
      }
      if (item.details.length > detailLines.length) {
        lines.push(prefixTimelineRail(line(span('    …（更多输出已折叠）', 'secondary')), width));
      }
    }
  }
  return lines;
}

function deltaRole(metric: 'rank_ic' | 'rank_icir' | 'turnover', value: number | null): ColorRole {
  if (value === null || Math.abs(value) < 1e-9) return 'muted';
  if (metric === 'turnover') return value > 0 ? 'warning' : 'success';
  return value > 0 ? 'success' : 'warning';
}

function metricCell(value: unknown, type: 'ic' | 'icir' | 'turnover', signed = false): string {
  if (type === 'ic') return formatNumber(value, 4, signed);
  if (type === 'icir') return formatNumber(value, 2, signed);
  return formatRatio(value, 1, signed);
}

function metricColor(metric: 'rank_ic' | 'rank_icir' | 'turnover', value: unknown): ColorRole {
  const number = finite(value);
  if (number === null) return 'muted';
  if (metric === 'turnover') return 'foreground';
  return number < 0 ? 'warning' : 'foreground';
}

function roleFromHorizon(summary: HorizonSummary, role: 'control' | 'variant') {
  return summary[role] ?? null;
}

export interface EvaluationBlockOptions {
  width: number;
  expanded?: boolean;
  showTitle?: boolean;
  titlePrefix?: string;
}

function deltaColor(value: number | null): ColorRole {
  if (value === null || Math.abs(value) < 1e-9) return 'secondary';
  return value > 0 ? 'success' : 'warning';
}

function signNumber(value: number | null | undefined, digits: number): string {
  const number = finite(value);
  if (number === null) return '—';
  return formatNumber(number, digits, true);
}

export function buildEvaluationCardLines(
  card: EvaluationCard,
  options: EvaluationBlockOptions,
): StyledLine[] {
  const { width, expanded = false, showTitle = true, titlePrefix } = options;
  const lines: StyledLine[] = [];
  const statusRole: ColorRole = card.unavailable
    ? 'warning'
    : card.status === 'completed'
      ? 'success'
      : card.status === 'running'
        ? 'accent'
        : card.status === 'failed'
          ? 'error'
          : 'muted';
  const glyph = card.status === 'completed' && !card.unavailable
    ? SYMBOLS.completed
    : card.status === 'running'
      ? SYMBOLS.running
      : card.status === 'failed'
        ? SYMBOLS.failed
        : card.unavailable
          ? SYMBOLS.cancelled
          : SYMBOLS.pending;
  if (showTitle) {
    const compactTitle = width < 52;
    const prefix = compactTitle ? 'EVAL' : (titlePrefix ?? 'EVALUATION');
    lines.push(clipStyledLine(line(
      span(`${prefix} `, 'secondary', true),
      span(shortId(card.evaluationId), 'accent', true),
      span(' · ', 'muted'),
      span(`${glyph} ${card.status}`, statusRole),
      ...(compactTitle ? [] : [span(` · attempts ${card.attempts}`, 'muted')]),
    ), width));
  }
  const labelWidth = 8;
  const expressionWidth = Math.max(8, width - labelWidth);
  const controlExpressions = expanded
    ? wrapDisplay(card.control, expressionWidth)
    : [truncateDisplay(card.control, expressionWidth)];
  controlExpressions.forEach((text, index) => {
    lines.push(clipStyledLine(line(
      span(index === 0 ? alignCell('Control', labelWidth, 'left') : ' '.repeat(labelWidth), 'secondary'),
      span(text, 'foreground'),
    ), width));
  });
  const variantExpressions = expanded
    ? wrapDisplay(card.variant, expressionWidth)
    : [truncateDisplay(card.variant, expressionWidth)];
  variantExpressions.forEach((text, index) => {
    lines.push(clipStyledLine(line(
      span(index === 0 ? alignCell('Variant', labelWidth, 'left') : ' '.repeat(labelWidth), 'secondary'),
      span(text, 'foreground'),
    ), width));
  });

  if (card.unavailable) {
    for (const text of wrapDisplay(`结果不可用：${card.reason ?? '评估产物缺失'}`, width)) {
      lines.push(line(span(text, 'warning')));
    }
    lines.push(line(span('当前评估没有可展示指标，不会生成推测数值。', 'secondary')));
    return lines;
  }
  if (card.reason) {
    for (const text of wrapDisplay(`原因：${card.reason}`, width)) {
      lines.push(line(span(text, 'warning')));
    }
  }
  if (card.status !== 'completed') {
    if (card.status === 'queued' || card.status === 'failed' || card.status === 'interrupted') {
      const action = card.canRetry ? '重试' : '启动';
      lines.push(line(span(`在 Inspector 聚焦后按 Enter ${action}该评估。`, 'secondary')));
    } else if (card.status === 'running') {
      lines.push(line(span('评估运行中…', 'accent')));
    }
    return lines;
  }

  // Key takeaways: large primary metrics before detail table.
  const d1 = finite(card.horizons['1d'].delta?.rank_ic);
  const d5 = finite(card.horizons['5d'].delta?.rank_ic);
  const pairs1 = card.horizons['1d'].pairedRows;
  const pairs5 = card.horizons['5d'].pairedRows;
  const tiles: Array<{ label: string; value: string; color: ColorRole }> = [
    { label: '1d Δ Rank IC', value: signNumber(d1, 4), color: deltaColor(d1) },
    { label: '5d Δ Rank IC', value: signNumber(d5, 4), color: deltaColor(d5) },
    {
      label: width >= 48 && Math.floor((width - 4) / 3) >= 16 ? 'Paired rows 1d/5d' : 'Paired rows',
      value: `${pairs1 ?? '—'} / ${pairs5 ?? '—'}`,
      color: 'foreground',
    },
  ];
  lines.push({ spans: [] });
  if (width >= 48) {
    const gap = 2;
    const colWidth = Math.max(10, Math.floor((width - gap * 2) / 3));
    lines.push(clipStyledLine(line(
      ...tiles.flatMap((tile, index) => [
        ...(index > 0 ? [span(' '.repeat(gap), 'muted')] : []),
        span(alignCell(tile.label, colWidth, 'left'), 'secondary'),
      ]),
    ), width));
    lines.push(clipStyledLine(line(
      ...tiles.flatMap((tile, index) => [
        ...(index > 0 ? [span(' '.repeat(gap), 'muted')] : []),
        span(alignCell(tile.value, colWidth, 'left'), tile.color, true),
      ]),
    ), width));
  } else {
    for (const tile of tiles) {
      lines.push(clipStyledLine(line(
        span(alignCell(tile.label, 12, 'left'), 'secondary'),
        span(tile.value, tile.color, true),
      ), width));
    }
  }

  const diagnosticNote = width >= 64
    ? '训练期配对诊断 · 非样本外回测 · 无年化收益 / 最大回撤 / 净值曲线数据'
    : width >= 36
      ? '训练期诊断 · 非样本外回测 · 无净值曲线'
      : '训练期诊断 · 非回测';
  lines.push({ spans: [] });
  for (const text of wrapDisplay(diagnosticNote, width)) {
    lines.push(line(span(text, 'warning')));
  }
  lines.push({ spans: [] });

  const showTurnover = width >= 42;
  const horizonWidth = 7;
  const roleWidth = 8;
  const icWidth = 9;
  const icirWidth = 7;
  const turnoverWidth = 9;
  const header = line(
    span(alignCell('Horizon', horizonWidth, 'left'), 'secondary', true),
    span(' ', 'secondary'),
    span(alignCell('Role', roleWidth, 'left'), 'secondary', true),
    span(' ', 'secondary'),
    span(alignCell('Rank IC', icWidth, 'right'), 'secondary', true),
    span(' ', 'secondary'),
    span(alignCell('ICIR', icirWidth, 'right'), 'secondary', true),
  );
  if (showTurnover) {
    header.spans.push(span(' ', 'secondary'), span(alignCell('Turnover', turnoverWidth, 'right'), 'secondary', true));
  }
  lines.push(clipStyledLine(header, width));

  for (const horizon of ['1d', '5d'] as const) {
    const item = card.horizons[horizon];
    if (item.pairedRows === null) {
      const reason = item.reason ? `（${item.reason}）` : '';
      lines.push(clipStyledLine(line(
        span(alignCell(horizon, horizonWidth, 'left'), 'secondary'),
        span(' ', 'muted'),
        span(truncateDisplay(`无可用样本${reason}`, Math.max(8, width - horizonWidth - 1)), 'warning'),
      ), width));
      continue;
    }
    const control = roleFromHorizon(item, 'control');
    const variant = roleFromHorizon(item, 'variant');
    const delta = item.delta;
    const roles: Array<{ label: string; data: Record<string, unknown> | null; deltaRow?: boolean }> = [
      { label: 'control', data: control },
      { label: 'variant', data: variant },
      { label: 'Δ', data: delta, deltaRow: true },
    ];
    roles.forEach((role, index) => {
      const row = line(
        span(alignCell(index === 0 ? horizon : '', horizonWidth, 'left'), 'secondary'),
        span(' ', 'secondary'),
        span(alignCell(role.label, roleWidth, 'left'), role.deltaRow ? 'accent' : 'secondary'),
        span(' ', 'secondary'),
        span(alignCell(
          role.deltaRow
            ? formatNumber(role.data?.rank_ic, 4, true)
            : metricCell(role.data?.rank_ic, 'ic'),
          icWidth,
          'right',
        ), role.deltaRow ? deltaRole('rank_ic', finite(role.data?.rank_ic)) : metricColor('rank_ic', role.data?.rank_ic), role.deltaRow),
        span(' ', 'secondary'),
        span(alignCell(
          role.deltaRow
            ? formatNumber(role.data?.rank_icir, 2, true)
            : metricCell(role.data?.rank_icir, 'icir'),
          icirWidth,
          'right',
        ), role.deltaRow ? deltaRole('rank_icir', finite(role.data?.rank_icir)) : metricColor('rank_icir', role.data?.rank_icir), role.deltaRow),
      );
      if (showTurnover) {
        const turnoverValue = role.data?.turnover;
        row.spans.push(
          span(' ', 'secondary'),
          span(alignCell(
            role.deltaRow
              ? formatRatio(turnoverValue, 1, true)
              : formatRatio(turnoverValue, 1),
            turnoverWidth,
            'right',
          ), role.deltaRow ? deltaRole('turnover', finite(turnoverValue)) : 'foreground'),
        );
      }
      lines.push(clipStyledLine(row, width));
    });
    const sampleText = item.pairedSessions !== null
      ? `Sample ${item.pairedRows} rows · ${item.pairedSessions} sessions`
      : `Sample ${item.pairedRows} rows`;
    lines.push(line(span(truncateDisplay(`  ${sampleText}`, width), 'muted')));
    if (item.reason) {
      for (const text of wrapDisplay(`    原因：${item.reason}`, width)) {
        lines.push(line(span(text, 'warning')));
      }
    }
  }
  return lines;
}

export interface TranscriptOptions {
  width: number;
  show: ShowData | null;
  live: LiveTurn | null;
  running: boolean;
  cancelling: boolean;
  visibleTurns: number;
  selectedEval: number;
  expandedTools: boolean;
  spinnerFrame?: number;
}

export function buildSessionTranscriptLines(options: TranscriptOptions): StyledLine[] {
  const {
    width, show, live, running, cancelling, visibleTurns, selectedEval,
    expandedTools, spinnerFrame = 0,
  } = options;
  const lines: StyledLine[] = [];
  const turns = projectTurns(show);
  const cards = evaluationCards(show);

  if (turns.length === 0 && !live) {
    lines.push(line(
      span(SYMBOLS.result, 'accent', true),
      span('  RESEARCH WORKSPACE', 'heading', true),
    ));
    lines.push({ spans: [] });
    lines.push(line(span('A workspace for quantitative discovery.', 'secondary')));
    lines.push({ spans: [] });
    lines.push(line(span('还没有研究轮次。输入问题后按 Enter 发送。', 'foreground')));
    for (const text of wrapDisplay(
      '研究会话会把模型回复、工具调用与训练期配对评估保存在本地存储中；Inspector 与实验历史可随时回看。',
      width,
    )) {
      lines.push(line(span(text, 'secondary')));
    }
    lines.push({ spans: [] });
    lines.push(line(span('Ctrl+B Inspector · Ctrl+R Experiments · / Commands · ? Help', 'secondary')));
    return lines;
  }

  const hidden = Math.max(0, turns.length - visibleTurns);
  if (hidden > 0) {
    lines.push(line(span(`… 已折叠 ${hidden} 个更早轮次，按 Ctrl+E 加载更早轮次 …`, 'warning')));
    lines.push({ spans: [] });
  }
  const visible = turns.slice(hidden);
  for (const turn of visible) {
    lines.push(...buildTurnLines(turn, width, expandedTools));
    lines.push({ spans: [] });
  }
  if (cards.length > 0) {
    const safeSelected = Math.min(Math.max(0, selectedEval), cards.length - 1);
    const card = cards[safeSelected]!;
    const done = cards.filter((item) => item.status === 'completed' && !item.unavailable).length;
    const selectedText = `viewing ${safeSelected + 1}/${cards.length} · ${shortId(card.evaluationId)}`;
    const resultMeta = width >= 80
      ? `  ${done}/${cards.length} completed · ${selectedText} · training-only`
      : width >= 56
        ? `  ${done}/${cards.length} · ${selectedText}`
        : width >= 40
          ? `  ${done}/${cards.length} · ${safeSelected + 1}/${cards.length} ${shortId(card.evaluationId)}`
          : `  ${safeSelected + 1}/${cards.length}`;
    const resultLines: StyledLine[] = [
      line(
        span(SYMBOLS.result, 'accent', true),
        span(' RESEARCH RESULT', 'heading', true),
        span(resultMeta, 'secondary'),
      ),
      ...buildEvaluationCardLines(card, { width, expanded: expandedTools }),
    ];
    lines.push(...padSurfacePanel(resultLines, width, null));
    const resultHint = width >= 62
      ? 'Ctrl+R Experiments   Tab · Focus Inspector'
      : width >= 40
        ? 'Ctrl+R Experiments · Tab · Inspector'
        : 'Ctrl+R Experiments';
    if (cards.length > 1 || width >= 40) {
      lines.push(line(span(resultHint, 'secondary')));
    }
    lines.push({ spans: [] });
  }
  if (live) {
    lines.push(...buildLiveLines(live, width, expandedTools, cancelling, spinnerFrame));
    lines.push({ spans: [] });
  }
  return lines;
}

function totalTokens(turns: TurnView[], live: LiveTurn | null): TokenTotals | null {
  let total: TokenTotals | null = null;
  const add = (value: TokenTotals | null) => {
    if (!value) return;
    if (!total) total = { ...value };
    else {
      total = {
        prompt: total.prompt + value.prompt,
        completion: total.completion + value.completion,
        total: total.total + value.total,
      };
    }
  };
  for (const turn of turns) add(turn.tokens);
  add(live?.tokens ?? null);
  return total;
}

export function evaluationArtifacts(show: ShowData | null): Array<{ card: EvaluationCard; artifact: ResearchArtifactData }> {
  const result: Array<{ card: EvaluationCard; artifact: ResearchArtifactData }> = [];
  for (const card of evaluationCards(show)) {
    if (card.unavailable || card.status !== 'completed') continue;
    const short = shortId(card.evaluationId);
    result.push({
      card,
      artifact: {
        id: card.evaluationId,
        name: `result-${short}.json`,
        type: 'json' as ArtifactType,
        path: `evaluations/${card.evaluationId}/result.json`,
        summary: 'paired diagnostic · 1d/5d',
      },
    });
  }
  return result;
}

export interface InspectorBuildOptions {
  width: number;
  height: number;
  show: ShowData | null;
  live: LiveTurn | null;
  running: boolean;
  cancelling: boolean;
  focus: SessionFocus;
  selectedEval: number;
  expandedTools: boolean;
  standalone?: boolean;
  store?: string;
  pad?: boolean;
  spinnerFrame?: number;
  pendingPlan?: ResearchPlan | null;
  experiments?: ExperimentSummary[];
}

function section(title: string, body: StyledLine[], extra?: string): StyledLine[] {
  return [
    line(span(title, 'heading', true), ...(extra ? [span(`  ${extra}`, 'secondary')] : [])),
    ...body,
  ];
}

export function buildSessionInspectorLines(options: InspectorBuildOptions): StyledLine[] {
  const {
    width, height, show, live, running, cancelling, focus, selectedEval,
    standalone = false, store, pad = true, spinnerFrame = 0, pendingPlan = null,
    experiments,
  } = options;
  const turns = projectTurns(show);
  const cards = evaluationCards(show);
  const lastTurn = turns.at(-1) ?? null;
  const dense = standalone && height < 22;
  const trim = (value: StyledLine) => clipStyledLine(value, width);
  const sections: StyledLine[][] = [];

  const titleLeft: StyledSpan[] = [span('INSPECTOR', 'heading', true)];
  if (standalone) titleLeft.push(span('  Standalone', 'secondary'));
  else if (focus === 'inspector') titleLeft.push(span('  Focus', 'accent'));
  sections.push([trim(twoSided(titleLeft, [span('Ctrl+B', 'muted')], width))]);

  // AGENT STATUS — current state only; execution history lives in Transcript.
  const agentBody: StyledLine[] = [];
  if (running) {
    const tools = live?.tools.length ?? 0;
    agentBody.push(trim(line(
      span(`${agentStatusGlyph('running', spinnerFrame)} `, 'accent', true),
      span('Research Agent', 'strong', true),
      span(` · ${cancelling ? 'Cancelling' : 'Researching'}`, cancelling ? 'warning' : 'accent'),
    )));
    agentBody.push(trim(line(span(
      `model calls ${live?.modelCalls ?? 0} · tools ${Math.max(live?.toolCalls ?? 0, tools)}`,
      'secondary',
    ))));
  } else if (lastTurn) {
    const status = turnStatusMeta(lastTurn.status);
    agentBody.push(trim(line(
      span(`${status.glyph} `, status.role, false),
      span('Research Agent', 'strong', true),
      span(` · ${status.label}`, status.role),
    )));
    if (!dense) {
      const counts: string[] = [];
      if (lastTurn.modelCalls !== null) counts.push(`model calls ${lastTurn.modelCalls}`);
      if (lastTurn.toolCalls !== null) counts.push(`tools ${lastTurn.toolCalls}`);
      counts.push(`turns ${turns.length}`);
      agentBody.push(trim(line(span(counts.join(' · '), 'secondary'))));
    }
  } else {
    agentBody.push(trim(line(
      span(`${SYMBOLS.pending} `, 'muted'),
      span('Research Agent', 'foreground'),
      span(' · Idle', 'secondary'),
    )));
    agentBody.push(trim(line(span('等待研究问题', 'secondary'))));
  }
  const doneAgents = running ? 'active' : lastTurn ? '1/1' : '0/1';
  sections.push(section('AGENT STATUS', agentBody.map(trim), doneAgents));

  // SCOPE
  const scope = (show?.scope ?? {}) as Record<string, unknown>;
  const windows = (scope.windows ?? {}) as Record<string, unknown>;
  const train = Array.isArray(windows.train) ? windows.train.map(String) : [];
  const features = Array.isArray(scope.features) ? scope.features : [];
  const featureLabel = `${features.length} feature${features.length === 1 ? '' : 's'}`;
  const scopeBody: StyledLine[] = [];
  if (dense) {
    scopeBody.push(trim(line(
      span(`${String(scope.market ?? '—')} · ${String(scope.universe ?? '—')}`, 'strong'),
      span(` · ${String(scope.as_of ?? '—')} · ${featureLabel}`, 'secondary'),
    )));
  } else {
    scopeBody.push(trim(line(span(`${String(scope.market ?? '—')} · ${String(scope.universe ?? '—')}`, 'strong'))));
    scopeBody.push(trim(line(span(`as_of ${String(scope.as_of ?? '—')} · ${featureLabel}`, 'secondary'))));
    if (train.length >= 2) {
      scopeBody.push(trim(line(span(`train ${train[0]} – ${train[1]}`, 'muted'))));
    }
  }
  sections.push(section('SCOPE', scopeBody));

  // RESEARCH PLAN — compact read-only context for the active plan.
  // On short inspectors collapse the plan summary so EVALUATIONS / EXPERIMENTS stay visible.
  if (pendingPlan) {
    const planLines = buildResearchPlanLines(pendingPlan, { width, variant: 'inspector' }).map(trim);
    const planBudget = height < 28 ? Math.min(4, planLines.length) : planLines.length;
    sections.push(planLines.slice(0, planBudget));
  }

  // EVALUATIONS
  const evalBody: StyledLine[] = [];
  if (cards.length === 0) {
    evalBody.push(line(span('暂无配对评估', 'secondary')));
  } else {
    const safeSelected = Math.min(Math.max(0, selectedEval), cards.length - 1);
    cards.forEach((card, index) => {
      const selected = index === safeSelected;
      const statusRole: ColorRole = card.unavailable
        ? 'warning'
        : card.status === 'completed'
          ? 'success'
          : card.status === 'running'
            ? 'accent'
            : card.status === 'failed'
              ? 'error'
              : 'muted';
      const glyph = card.status === 'completed' && !card.unavailable
        ? SYMBOLS.completed
        : card.status === 'running'
          ? SYMBOLS.running
          : card.status === 'failed'
            ? SYMBOLS.failed
            : card.unavailable
              ? SYMBOLS.cancelled
              : SYMBOLS.pending;
      const viewing = selected && width >= 34 ? `  viewing` : '';
      const row = line(
        span(selected ? `${SYMBOLS.selected} ` : '  ', selected ? 'accent' : 'muted', selected),
        span(`${glyph} `, statusRole),
        span(shortId(card.evaluationId), selected ? 'strong' : 'foreground', selected),
        span(`  ${card.status}${card.unavailable ? '?' : ''}`, statusRole),
        ...(viewing ? [span(viewing, 'accent')] : []),
      );
      evalBody.push(selected ? fillLineBackground(row, width, 'border') : trim(row));
    });
    if (focus === 'inspector' && !dense) {
      evalBody.push(line(span('↑↓ Select · Enter Run / Retry / Details', 'secondary')));
    }
  }
  sections.push(section('EVALUATIONS', evalBody, String(cards.length)));

  // EXPERIMENTS — read-only session experiment registry summary.
  if (experiments !== undefined) {
    const registered = Array.isArray(experiments) ? experiments : [];
    const registryBody: StyledLine[] = [];
    if (registered.length === 0) {
      registryBody.push(line(span('No registered experiments', 'secondary')));
    } else {
      for (const experiment of registered) {
        const id = typeof experiment.id === 'string' && experiment.id.trim()
          ? experiment.id.trim()
          : '—';
        const stage = typeof experiment.stage === 'string' && experiment.stage.trim()
          ? experiment.stage.trim()
          : '—';
        const metric = experiment.primary_metric;
        const label = metric && typeof metric.label === 'string' ? metric.label.trim() : '';
        const text = metric && typeof metric.text === 'string' ? metric.text.trim() : '';
        const metricText = [label, text].filter((item) => item.length > 0).join(' ') || '—';
        if (width < 52) {
          registryBody.push(trim(line(
            span(`${SYMBOLS.bullet} `, 'muted'),
            span(id, 'strong'),
            span(`  ${stage}`, 'secondary'),
          )));
          registryBody.push(trim(line(
            span('  ', 'muted'),
            span(metricText, metric ? 'foreground' : 'muted'),
          )));
        } else {
          const row = twoSided(
            [
              span(`${SYMBOLS.bullet} `, 'muted'),
              span(id, 'strong'),
              span(`  ${stage}`, 'secondary'),
            ],
            [span(metricText, metric ? 'foreground' : 'muted')],
            width,
          );
          registryBody.push(trim(row));
        }
      }
    }
    registryBody.push(trim(line(span('Ctrl+R Inspect', 'secondary'))));
    sections.push(section('EXPERIMENTS', registryBody, String(registered.length)));
  }

  // CONTEXT
  const tokens = totalTokens(turns, live);
  const compactionCount = turns.reduce((sum, turn) => sum + turn.compactions.length, 0)
    + (live?.compactions.length ?? 0);
  const contextBody: StyledLine[] = [];
  if (dense) {
    const tokenText = tokens
      ? `tokens ${formatCompactTokens(tokens.total)} · prompt ${formatCompactTokens(tokens.prompt)} / completion ${formatCompactTokens(tokens.completion)}`
      : 'tokens — · usage not reported';
    const spans: StyledSpan[] = [
      span(tokenText, tokens ? 'foreground' : 'secondary'),
      ...(compactionCount > 0 ? [span(` · ${compactionCount} compactions`, 'muted')] : []),
    ];
    contextBody.push(trim(line(...spans)));
  } else {
    if (tokens) {
      const tokenLine = line(
        span(`tokens ${formatCompactTokens(tokens.total)}`, 'strong'),
        span(` · prompt ${formatCompactTokens(tokens.prompt)} / completion ${formatCompactTokens(tokens.completion)}`, 'secondary'),
      );
      if (spansWidth(tokenLine.spans) <= width) {
        contextBody.push(trim(tokenLine));
      } else {
        contextBody.push(trim(line(
          span('tokens ', 'secondary'),
          span(formatCompactTokens(tokens.total), 'strong'),
        )));
        contextBody.push(trim(line(span(
          `prompt ${formatCompactTokens(tokens.prompt)} · completion ${formatCompactTokens(tokens.completion)}`,
          'secondary',
        ))));
      }
    } else {
      contextBody.push(trim(line(span('tokens — · usage not reported', 'secondary'))));
    }
    if (compactionCount > 0) {
      contextBody.push(trim(line(span(`compactions ${compactionCount}`, 'muted'))));
    }
  }
  sections.push(section('CONTEXT', contextBody));

  // ARTIFACTS
  const artifacts = evaluationArtifacts(show);
  const selectedArtifactIndex = artifacts.findIndex((item) => {
    const safe = Math.min(Math.max(0, selectedEval), Math.max(0, cards.length - 1));
    return cards[safe]?.evaluationId === item.card.evaluationId;
  });
  const artifactLines = buildArtifactListLines(
    artifacts.map((item) => item.artifact),
    {
      width,
      selectedIndex: selectedArtifactIndex >= 0 ? selectedArtifactIndex : null,
      active: focus === 'inspector' && artifacts.length > 0,
      compact: true,
      title: 'ARTIFACTS',
    },
  );
  sections.push(artifactLines.map(trim));

  // RUN
  const model = (show?.model ?? {}) as Record<string, unknown>;
  const branch = (show?.branch ?? {}) as Record<string, unknown>;
  const runBody: StyledLine[] = [];
  if (dense) {
    runBody.push(trim(line(
      span(String(model.name ?? '—'), 'strong'),
      span(` · ${String(branch.name ?? branch.id ?? 'main')} · session ${shortId(String(show?.id ?? '—'))}`, 'secondary'),
    )));
  } else {
    runBody.push(trim(line(
      span(String(model.name ?? '—'), 'strong'),
      span(' · ', 'muted'),
      span('Research', 'accent'),
    )));
    runBody.push(trim(line(span(`branch ${String(branch.name ?? branch.id ?? 'main')} · session ${shortId(String(show?.id ?? '—'))}`, 'secondary'))));
    if (store) {
      runBody.push(trim(line(span(`store ${truncateMiddle(store, Math.max(8, width - 6))}`, 'muted'))));
    }
  }
  sections.push(section('RUN', runBody));

  const build = (withBlanks: boolean): StyledLine[] => {
    const output: StyledLine[] = [];
    sections.forEach((part, index) => {
      output.push(...part);
      if (withBlanks && index < sections.length - 1) output.push({ spans: [] });
    });
    return output;
  };
  const spacious = build(true);
  const compact = build(false);
  const footerLine = line(span('Ctrl+B Back · ↑↓ Select · Enter Run / Retry / Details', 'secondary'));
  const bodyBudget = standalone ? Math.max(1, height - 1) : Math.max(1, height);
  const useSpacious = spacious.length <= bodyBudget;
  const body = (useSpacious ? spacious : compact).slice(0, bodyBudget);
  const sliced = standalone ? [...body, footerLine].slice(0, Math.max(1, height)) : body;
  if (standalone && sliced.length > 0 && sliced[sliced.length - 1] !== footerLine) {
    sliced[sliced.length - 1] = footerLine;
  }
  return pad ? padSurfacePanel(sliced, width, height) : sliced;
}

export interface HistoryOverlayOptions {
  width: number;
  show: ShowData | null;
  selectedIndex: number;
  expanded: boolean;
}

function cardOutcome(card: EvaluationCard): string {
  if (card.unavailable) return 'unavailable';
  if (card.status !== 'completed') return `${card.status} · attempts ${card.attempts}`;
  const horizon = card.horizons['1d'].pairedRows !== null ? '1d' : card.horizons['5d'].pairedRows !== null ? '5d' : null;
  if (!horizon) return 'completed · no paired sample';
  const delta = card.horizons[horizon].delta?.rank_ic;
  return `${horizon} Δ Rank IC ${formatNumber(delta, 4, true)}`;
}

function buildHistoryDiffLines(
  reference: EvaluationCard,
  current: EvaluationCard,
  width: number,
  expanded: boolean,
): StyledLine[] {
  const lines: StyledLine[] = [];
  lines.push(line(
    span('EVALUATION DIFF', 'heading', true),
    span(`  ${shortId(reference.evaluationId)} → ${shortId(current.evaluationId)}`, 'secondary'),
  ));
  interface Row {
    label: string;
    base: string;
    current: string;
    delta: string;
    changed: boolean;
    tone: ColorRole;
  }
  const rows: Row[] = [];
  const exprRow = (label: string, base: string, currentValue: string): Row => ({
    label,
    base,
    current: currentValue,
    delta: base === currentValue ? '—' : 'changed',
    changed: base !== currentValue,
    tone: 'muted',
  });
  rows.push(exprRow('Control', reference.control, current.control));
  rows.push(exprRow('Variant', reference.variant, current.variant));
  for (const horizon of ['1d', '5d'] as const) {
    const refHorizon = reference.horizons[horizon];
    const curHorizon = current.horizons[horizon];
    if (refHorizon.pairedRows === null || curHorizon.pairedRows === null) {
      rows.push({
        label: `${horizon} paired rows`,
        base: refHorizon.pairedRows === null ? '—' : String(refHorizon.pairedRows),
        current: curHorizon.pairedRows === null ? '—' : String(curHorizon.pairedRows),
        delta: refHorizon.pairedRows === null || curHorizon.pairedRows === null
          ? 'missing'
          : String(curHorizon.pairedRows - refHorizon.pairedRows),
        changed: refHorizon.pairedRows !== curHorizon.pairedRows,
        tone: 'warning',
      });
      continue;
    }
    const metricRows: Array<{ key: 'rank_ic' | 'rank_icir' | 'turnover'; label: string; digits: number }> = [
      { key: 'rank_ic', label: 'Δ Rank IC', digits: 4 },
      { key: 'rank_icir', label: 'Δ ICIR', digits: 2 },
      { key: 'turnover', label: 'Δ Turnover', digits: 1 },
    ];
    for (const metric of metricRows) {
      const baseValue = finite(refHorizon.delta?.[metric.key]);
      const currentValue = finite(curHorizon.delta?.[metric.key]);
      const format = (value: number | null) => {
        if (value === null) return '—';
        if (metric.key === 'turnover') return formatRatio(value, 1, true);
        return formatNumber(value, metric.digits, true);
      };
      const diff = baseValue !== null && currentValue !== null ? currentValue - baseValue : null;
      rows.push({
        label: `${horizon} ${metric.label}`,
        base: format(baseValue),
        current: format(currentValue),
        delta: diff === null ? '—' : metric.key === 'turnover' ? formatRatio(diff, 1, true) : formatNumber(diff, metric.digits, true),
        changed: baseValue !== currentValue,
        tone: diff === null
          ? 'muted'
          : deltaRole(metric.key, diff),
      });
    }
    rows.push({
      label: `${horizon} paired rows`,
      base: String(refHorizon.pairedRows),
      current: String(curHorizon.pairedRows),
      delta: String(curHorizon.pairedRows - refHorizon.pairedRows),
      changed: refHorizon.pairedRows !== curHorizon.pairedRows,
      tone: 'muted',
    });
  }

  if (width < 62) {
    for (const row of rows) {
      lines.push(line(span(row.label, row.changed ? 'accent' : 'secondary', row.changed)));
      lines.push(line(
        span('  Base  ', 'secondary'),
        span(truncateDisplay(row.base, Math.max(8, width - 14)), 'secondary'),
        span('  Now   ', 'secondary'),
        span(truncateDisplay(row.current, Math.max(8, width - 14)), 'foreground'),
      ));
      if (row.delta !== '—') lines.push(line(span('  Δ ', 'muted'), span(row.delta, row.tone)));
    }
    return lines;
  }
  const labelW = 14;
  const deltaW = 10;
  const columnW = Math.max(12, Math.floor((width - labelW - deltaW - 6) / 2));
  lines.push(line(
    span(alignCell('Field', labelW, 'left'), 'secondary', true),
    span(`  ${alignCell('Baseline', columnW, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Current', columnW, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Δ', deltaW, 'right')}`, 'secondary', true),
  ));
  for (const row of rows) {
    lines.push(clipStyledLine(line(
      span(alignCell(row.label, labelW, 'left'), row.changed ? 'accent' : 'secondary', row.changed),
      span(`  ${alignCell(truncateDisplay(row.base, columnW), columnW, 'left')}`, 'secondary'),
      span(`  ${alignCell(truncateDisplay(row.current, columnW), columnW, 'left')}`, row.changed ? 'strong' : 'foreground', row.changed),
      span(`  ${alignCell(row.delta, deltaW, 'right')}`, row.tone, row.changed),
    ), width));
  }
  if (expanded) {
    lines.push({ spans: [] });
    lines.push(line(span('Baseline variant ', 'secondary'), span(truncateDisplay(reference.variant, Math.max(8, width - 17)), 'secondary')));
    lines.push(line(span('Current variant  ', 'secondary'), span(truncateDisplay(current.variant, Math.max(8, width - 17)), 'foreground')));
  }
  return lines;
}

export function buildSessionHistoryLines(options: HistoryOverlayOptions): StyledLine[] {
  const { width, show, selectedIndex, expanded } = options;
  const cards = evaluationCards(show);
  const lines: StyledLine[] = [
    line(
      span('EXPERIMENT HISTORY', 'heading', true),
      span(`  ${cards.length} evaluation${cards.length === 1 ? '' : 's'}`, 'secondary'),
    ),
    { spans: [] },
  ];
  if (cards.length === 0) {
    lines.push(line(span('暂无配对评估实验。', 'secondary')));
    lines.push({ spans: [] });
    lines.push(line(span('Esc 关闭', 'secondary')));
    return lines;
  }
  const safeSelected = Math.min(Math.max(0, selectedIndex), cards.length - 1);
  cards.forEach((card, index) => {
    const selected = index === safeSelected;
    const statusRole: ColorRole = card.unavailable
      ? 'warning'
      : card.status === 'completed'
        ? 'success'
        : card.status === 'running'
          ? 'accent'
          : card.status === 'failed'
            ? 'error'
            : 'muted';
    const glyph = card.status === 'completed' && !card.unavailable
      ? SYMBOLS.completed
      : card.status === 'failed'
        ? SYMBOLS.failed
        : card.unavailable
          ? SYMBOLS.cancelled
          : card.status === 'running'
            ? SYMBOLS.running
            : SYMBOLS.pending;
    const row = clipStyledLine(twoSided(
      [
        span(selected ? `${SYMBOLS.selected} ` : '  ', selected ? 'accent' : 'muted', selected),
        span(`${glyph} `, statusRole),
        span(shortId(card.evaluationId), selected ? 'accent' : 'strong', selected),
        span(`  ${card.status}`, statusRole),
        span(` · attempts ${card.attempts}`, 'secondary'),
      ],
      [span(cardOutcome(card), 'secondary')],
      width,
    ), width);
    lines.push(selected ? fillLineBackground(row, width, 'border') : row);
  });
  lines.push({ spans: [] });
  const current = cards[safeSelected]!;
  const reference = cards
    .map((card, index) => ({ card, index }))
    .filter((item) => item.index !== safeSelected
      && item.card.status === 'completed'
      && !item.card.unavailable
      && (item.card.horizons['1d'].pairedRows !== null || item.card.horizons['5d'].pairedRows !== null))
    .at(-1)?.card ?? null;
  if (current.status === 'completed' && !current.unavailable && reference) {
    lines.push(...buildHistoryDiffLines(reference, current, width, expanded));
    lines.push({ spans: [] });
  } else if (current.status === 'completed' && !current.unavailable) {
    lines.push(line(span('需要至少两个已完成实验才能生成对比差异；以下为当前实验：', 'secondary')));
    lines.push(...buildEvaluationCardLines(current, { width, expanded, showTitle: false }));
    lines.push({ spans: [] });
  } else {
    lines.push(...buildEvaluationCardLines(current, { width, expanded }));
    lines.push({ spans: [] });
  }
  lines.push(line(span('↑↓ Select · Ctrl+O Expand · Enter Details · Esc Close', 'secondary')));
  return lines;
}

export function buildEvaluationDetailLines(card: EvaluationCard, width: number): StyledLine[] {
  const lines: StyledLine[] = [];
  lines.push(line(
    span('EVALUATION DETAIL', 'heading', true),
    span('  ', 'muted'),
    span(shortId(card.evaluationId), 'secondary'),
  ));
  lines.push({ spans: [] });
  lines.push(...buildEvaluationCardLines(card, { width, expanded: true, showTitle: false }));
  if (card.status === 'completed' && !card.unavailable) {
    lines.push({ spans: [] });
    const artifactPath = `evaluations/${card.evaluationId}/result.json`;
    lines.push(line(span(`Artifact ${truncateMiddle(artifactPath, Math.max(8, width - 9))}`, 'muted')));
  }
  lines.push({ spans: [] });
  lines.push(line(span('Esc / Enter Close', 'secondary')));
  return lines;
}

export function sessionSuggestions(
  draft: string,
  show: ShowData | null,
  overlayOpen: boolean,
): SessionSuggestion[] {
  if (overlayOpen) return [];
  const commands: SessionSuggestion[] = [
    { kind: 'command', value: '/sessions', label: '/sessions', description: '返回会话首页' },
    { kind: 'command', value: '/new', label: '/new', description: '新建研究会话' },
    { kind: 'command', value: '/branch', label: '/branch', description: '切换或创建研究分支' },
    { kind: 'command', value: '/evals', label: '/evals', description: '聚焦配对评估列表' },
    { kind: 'command', value: '/history', label: '/history', description: '查看实验历史与差异对比' },
    { kind: 'command', value: '/artifacts', label: '/artifacts', description: '查看评估产物' },
    { kind: 'command', value: '/refresh', label: '/refresh', description: '重新读取并恢复会话状态' },
    { kind: 'command', value: '/cancel', label: '/cancel', description: '取消当前研究轮次' },
    { kind: 'command', value: '/theme', label: '/theme', description: '切换 Quiet Quant 主题' },
    { kind: 'command', value: '/help', label: '/help', description: '快捷键与命令帮助' },
    { kind: 'command', value: '/quit', label: '/quit', description: '退出 TUI' },
  ];
  if (draft.startsWith('/') && !draft.includes(' ') && !draft.includes('\n')) {
    const needle = draft.toLowerCase();
    return commands.filter((item) => item.value.startsWith(needle));
  }
  const mention = /(?:^|\s)@([\w.-]*)$/.exec(draft);
  if (mention) {
    const needle = mention[1]!.toLowerCase();
    return evaluationArtifacts(show)
      .filter((item) => item.artifact.name.toLowerCase().includes(needle))
      .map((item) => ({
        kind: 'artifact' as const,
        value: `@${item.artifact.name}`,
        label: `${item.artifact.name}`,
        description: item.artifact.summary ?? 'evaluation artifact',
      }));
  }
  return [];
}

export function applySessionArtifactMention(draft: string, value: string): string {
  const replaced = draft.replace(/(?:^|\s)@([\w.-]*)$/, (match) => {
    const leading = match.startsWith(' ') ? ' ' : '';
    return `${leading}${value} `;
  });
  return replaced === draft ? `${draft}${value} ` : replaced;
}

export function buildSessionComposerLines(state: SessionComposerState): StyledLine[] {
  const {
    width, draft, focus, running, cancelling, suggestions, suggestionIndex, overlayOpen,
    message, lastError, scrollNotice, exitArmed, placeholder, idleHint,
  } = state;
  const focused = focus === 'composer';
  const ruleRole: ColorRole = focused && !overlayOpen ? 'accent' : 'border';
  const lines: StyledLine[] = [line(span(SYMBOLS.horizontalRule.repeat(Math.max(0, width)), ruleRole))];
  const maxVisible = 5;
  const safeIndex = suggestions.length > 0
    ? Math.min(Math.max(0, suggestionIndex), suggestions.length - 1)
    : 0;
  const windowStart = Math.max(0, Math.min(safeIndex - 2, Math.max(0, suggestions.length - maxVisible)));
  const visibleSuggestions = suggestions.slice(windowStart, windowStart + maxVisible);
  if (visibleSuggestions.length > 0 && !overlayOpen) {
    const maxLabel = Math.max(...visibleSuggestions.map((item) => displayWidth(item.label)));
    const labelWidth = Math.min(24, maxLabel);
    visibleSuggestions.forEach((item, index) => {
      const selected = windowStart + index === safeIndex;
      const label = alignCell(truncateDisplay(item.label, labelWidth), labelWidth, 'left');
      const desc = truncateDisplay(`  ${item.description}`, Math.max(4, width - labelWidth - 2));
      if (selected) {
        const contentWidth = 4 + labelWidth + displayWidth(desc);
        const padding = ' '.repeat(Math.max(0, width - contentWidth));
        lines.push(line(
          span('    ', 'secondary', false, 'surface'),
          span(`${SYMBOLS.selected} `, 'accent', true, 'surface'),
          span(label, 'accent', true, 'surface'),
          span(desc, 'secondary', false, 'surface'),
          span(padding, 'secondary', false, 'surface'),
        ));
      } else {
        lines.push(clipStyledLine(line(
          span('    ', 'muted'),
          span(label, 'foreground'),
          span(desc, 'secondary'),
        ), width));
      }
    });
  }
  const defaultPlaceholder = width >= 52
    ? '输入研究问题；Enter 发送，Shift+Enter / Ctrl+J 换行'
    : width >= 34
      ? '输入研究问题，Enter 发送'
      : '输入研究问题';
  const promptText = placeholder ?? defaultPlaceholder;
  const draftLines = draft.split('\n').slice(-6);
  const promptRole: ColorRole = focused ? 'accent' : 'muted';
  const band = (spans: StyledSpan[]): StyledLine => {
    const used = spansWidth(spans);
    const padding = ' '.repeat(Math.max(0, width - used));
    return line(...spans, span(padding, 'foreground', false, 'surface'));
  };
  draftLines.forEach((text, index) => {
    const first = index === 0 && draft.split('\n').length <= 6;
    const prefix = first ? ` ${SYMBOLS.prompt} ` : '   ';
    if (draft === '') {
      lines.push(band([
        span(prefix, promptRole, focused, 'surface'),
        span(truncateDisplay(promptText, Math.max(4, width - 3)), 'secondary', false, 'surface'),
      ]));
    } else {
      lines.push(band([
        span(prefix, promptRole, focused, 'surface'),
        span(truncateDisplay(text, Math.max(4, width - 3)), 'strong', false, 'surface'),
      ]));
    }
  });
  let hint: StyledSpan[];
  if (overlayOpen) {
    hint = [span('Esc 关闭浮层 · ↑↓ 选择 · Enter 确认', 'secondary')];
  } else if (lastError) {
    hint = [span(truncateDisplay(lastError, width - 2), 'error')];
  } else if (scrollNotice) {
    hint = [span(scrollNotice, 'accent')];
  } else if (message) {
    hint = [span(truncateDisplay(message, width - 2), 'accent')];
  } else if (running) {
    hint = [span(cancelling ? '正在取消当前研究轮次…' : '◉ 研究运行中 · Esc / Ctrl+C 取消 · Ctrl+O 详情', cancelling ? 'warning' : 'secondary')];
  } else if (suggestions.length > 0) {
    hint = [span('↑↓ 选择 · Tab 补全 · Enter 执行/确认 · Esc 关闭', 'secondary')];
  } else if (exitArmed) {
    hint = [span('再按一次 Ctrl+C 退出', 'warning')];
  } else if (focus === 'transcript') {
    hint = [span('↑↓ / PgUp / PgDn 滚动转录 · Tab 切换焦点 · Ctrl+O 工具详情', 'secondary')];
  } else if (focus === 'inspector') {
    hint = [span('↑↓ 选择实验 · Enter 启动/重试或查看详情 · Tab 切换焦点', 'secondary')];
  } else {
    const text = idleHint ?? (
      width >= 70
        ? '/ 命令 · @ 产物 · Tab 切换焦点 · Enter 发送 · Shift+Enter 换行 · ? 帮助'
        : width >= 46
          ? '/ 命令 · @ 产物 · Tab 焦点 · Enter 发送 · ? 帮助'
          : '/ 命令 · Tab 焦点 · ? 帮助'
    );
    hint = [span(truncateDisplay(text, width - 2), 'secondary')];
  }
  const hintLead = focused && !overlayOpen
    ? span(`${SYMBOLS.selected} `, 'accent', true)
    : span('  ', 'muted');
  lines.push(clipStyledLine(line(hintLead, ...hint), width));
  return lines;
}

export function buildSessionHeaderLines(options: {
  width: number;
  show: ShowData | null;
  store: string;
}): StyledLine[] {
  const { width, show, store } = options;
  const scope = (show?.scope ?? {}) as Record<string, unknown>;
  const universe = typeof scope.universe === 'string' ? scope.universe : '—';
  const asOf = typeof scope.as_of === 'string' ? scope.as_of : '—';
  return buildHeaderTextLines({
    width,
    mode: 'Research',
    workspace: store,
    scope: `${universe} · as_of ${asOf}`,
  });
}

export function buildSessionStatusLines(options: {
  width: number;
  show: ShowData | null;
  running: boolean;
  cancelling: boolean;
  live: LiveTurn | null;
}): StyledLine[] {
  const { width, show, running, cancelling } = options;
  const model = (show?.model ?? {}) as Record<string, unknown>;
  const modelName = typeof model.name === 'string' && model.name ? model.name : 'model';
  const stateLabel = running ? (cancelling ? 'Cancelling' : 'Running') : 'Idle';
  const left: StyledSpan[] = [
    span(modelName, 'strong'),
    span(' · ', 'muted'),
    span('Research', 'secondary'),
    span(' · ', 'muted'),
    span(stateLabel, running ? (cancelling ? 'warning' : 'accent') : 'secondary'),
  ];
  const shortcuts = width >= 100
    ? 'Ctrl+B Inspector · Ctrl+R Experiments · Ctrl+O Details · ? Help'
    : width >= 66
      ? 'Ctrl+B · Ctrl+R · Ctrl+O · ?'
      : '? 帮助';
  return [twoSided(left, [span(shortcuts, 'muted')], width)];
}

export function buildStandaloneInspectorOverlayOptions(
  width: number,
  height: number,
  options: Omit<InspectorBuildOptions, 'width' | 'height' | 'standalone'>,
): StyledLine[] {
  return buildSessionInspectorLines({
    ...options,
    width,
    height,
    standalone: true,
  });
}

export function sessionLineWidth(lineValue: StyledLine): number {
  return spansWidth(lineValue.spans);
}
