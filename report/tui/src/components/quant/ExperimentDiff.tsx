import React from 'react';
import { Box } from 'ink';
import { alignCell, truncateDisplay, wrapDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import {
  LinesView,
  line,
  span,
  type ColorRole,
  type StyledLine,
} from './lines.js';
import {
  formatCost,
  formatPercent,
  formatSharpe,
  formatSignedPercent,
} from './BacktestSummary.js';
import type { ExperimentRecord } from './types.js';

interface DiffRow {
  label: string;
  base: string;
  current: string;
  delta: string;
  changed: boolean;
  tone: ColorRole;
  better?: 'higher' | 'lower' | 'neutral';
}

function percentDelta(base: number | null, current: number | null): { text: string; tone: ColorRole } {
  if (base === null || current === null || !Number.isFinite(base) || !Number.isFinite(current)) {
    return { text: '—', tone: 'muted' };
  }
  const diff = (current - base) * 100;
  const sign = diff > 0 ? '+' : '';
  return {
    text: `${sign}${diff.toFixed(1)}pp`,
    tone: diff > 0.05 ? 'success' : diff < -0.05 ? 'warning' : 'muted',
  };
}

function numberDelta(base: number | null, current: number | null, digits = 2): { text: string; tone: ColorRole } {
  if (base === null || current === null || !Number.isFinite(base) || !Number.isFinite(current)) {
    return { text: '—', tone: 'muted' };
  }
  const diff = current - base;
  const sign = diff > 0 ? '+' : '';
  return {
    text: `${sign}${diff.toFixed(digits)}`,
    tone: diff > 0.0001 ? 'success' : diff < -0.0001 ? 'warning' : 'muted',
  };
}

export function buildExperimentDiffRows(base: ExperimentRecord, current: ExperimentRecord): DiffRow[] {
  const addedFactors = current.factors.filter((item) => !base.factors.includes(item));
  const removedFactors = base.factors.filter((item) => !current.factors.includes(item));
  const factorDelta = current.factors.length - base.factors.length;
  const factorDeltaText = factorDelta === 0 ? '—' : `${factorDelta > 0 ? '+' : ''}${factorDelta}`;
  const factorChangeText = addedFactors.length > 0
    ? `+${addedFactors.length}`
    : removedFactors.length > 0
      ? `-${removedFactors.length}`
      : '—';
  const costDiff = base.costBps !== null && current.costBps !== null
    ? current.costBps - base.costBps
    : null;
  const inSampleDelta = percentDelta(base.metrics.inSampleAnnualized, current.metrics.inSampleAnnualized);
  const outSampleDelta = percentDelta(base.metrics.outOfSampleAnnualized, current.metrics.outOfSampleAnnualized);
  const sharpeDelta = numberDelta(base.metrics.outOfSampleSharpe, current.metrics.outOfSampleSharpe);
  const drawdownDelta = percentDelta(base.metrics.outOfSampleMaxDrawdown, current.metrics.outOfSampleMaxDrawdown);
  const horizonChanged = base.horizon !== current.horizon;
  const neutralizeChanged = base.neutralize !== current.neutralize;
  const scopeChanged = base.scope !== current.scope;
  const factorsChanged = base.factors.join('|') !== current.factors.join('|');
  const paramsChanged = horizonChanged || neutralizeChanged;
  return [
    {
      label: '因子数',
      base: String(base.factors.length),
      current: String(current.factors.length),
      delta: factorDeltaText,
      changed: factorDelta !== 0,
      tone: 'muted',
    },
    {
      label: '因子配置',
      base: base.factors.join(', '),
      current: current.factors.join(', '),
      delta: factorChangeText,
      changed: factorsChanged,
      tone: 'muted',
    },
    {
      label: '数据范围',
      base: base.scope,
      current: current.scope,
      delta: scopeChanged ? '已变更' : '—',
      changed: scopeChanged,
      tone: scopeChanged ? 'warning' : 'muted',
    },
    {
      label: '预测周期',
      base: base.horizon,
      current: current.horizon,
      delta: horizonChanged ? `${base.horizon} → ${current.horizon}` : '—',
      changed: horizonChanged,
      tone: 'muted',
    },
    {
      label: '行业中性',
      base: base.neutralize,
      current: current.neutralize,
      delta: neutralizeChanged ? '已变更' : '—',
      changed: neutralizeChanged,
      tone: 'muted',
    },
    {
      label: '交易成本',
      base: formatCost(base.costBps),
      current: formatCost(current.costBps),
      delta: costDiff === null ? '—' : `${costDiff > 0 ? '+' : ''}${costDiff.toFixed(1)} bps`,
      changed: costDiff !== null && Math.abs(costDiff) > 1e-9,
      tone: costDiff === null ? 'muted' : costDiff > 0 ? 'warning' : costDiff < 0 ? 'success' : 'muted',
    },
    {
      label: '样本内年化',
      base: formatSignedPercent(base.metrics.inSampleAnnualized),
      current: formatSignedPercent(current.metrics.inSampleAnnualized),
      delta: inSampleDelta.text,
      changed: base.metrics.inSampleAnnualized !== current.metrics.inSampleAnnualized,
      tone: inSampleDelta.tone,
    },
    {
      label: '样本外年化',
      base: formatSignedPercent(base.metrics.outOfSampleAnnualized),
      current: formatSignedPercent(current.metrics.outOfSampleAnnualized),
      delta: outSampleDelta.text,
      changed: base.metrics.outOfSampleAnnualized !== current.metrics.outOfSampleAnnualized,
      tone: outSampleDelta.tone,
    },
    {
      label: '样本外 Sharpe',
      base: formatSharpe(base.metrics.outOfSampleSharpe),
      current: formatSharpe(current.metrics.outOfSampleSharpe),
      delta: sharpeDelta.text,
      changed: base.metrics.outOfSampleSharpe !== current.metrics.outOfSampleSharpe,
      tone: sharpeDelta.tone,
    },
    {
      label: '样本外回撤',
      base: formatSignedPercent(base.metrics.outOfSampleMaxDrawdown),
      current: formatSignedPercent(current.metrics.outOfSampleMaxDrawdown),
      delta: drawdownDelta.text,
      changed: base.metrics.outOfSampleMaxDrawdown !== current.metrics.outOfSampleMaxDrawdown,
      tone: drawdownDelta.tone,
    },
    {
      label: '样本外换手',
      base: formatPercent(base.metrics.outOfSampleTurnover),
      current: formatPercent(current.metrics.outOfSampleTurnover),
      delta: percentDelta(base.metrics.outOfSampleTurnover ?? null, current.metrics.outOfSampleTurnover ?? null).text,
      changed: base.metrics.outOfSampleTurnover !== current.metrics.outOfSampleTurnover,
      tone: 'muted',
    },
    {
      label: '参数摘要',
      base: base.params,
      current: current.params,
      delta: paramsChanged ? '已变更' : '—',
      changed: paramsChanged,
      tone: 'muted',
    },
  ];
}

export interface ExperimentDiffOptions {
  width: number;
  expanded?: boolean;
  simulated?: boolean;
}

export function buildExperimentDiffLines(
  base: ExperimentRecord,
  current: ExperimentRecord,
  options: ExperimentDiffOptions,
): StyledLine[] {
  const { width, expanded = false, simulated = true } = options;
  const lines: StyledLine[] = [];
  const title = line(span('EXPERIMENT DIFF', 'muted', true));
  if (simulated) {
    title.spans.push(span(' · ', 'muted'), span('SIMULATED', 'warning'));
  }
  lines.push(title);
  lines.push(line(
    span(`${base.id}`, 'muted'),
    span(' → ', 'muted'),
    span(`${current.id}`, 'accent', true),
    span(base.label ? ` · ${base.label}` : '', 'muted'),
  ));

  const rows = buildExperimentDiffRows(base, current);
  if (width < 62) {
    for (const row of rows) {
      lines.push(line(span(row.label, row.changed ? 'accent' : 'muted', row.changed)));
      lines.push(line(
        span('  基线 ', 'muted'),
        span(truncateDisplay(row.base, Math.max(8, width - 12)), 'muted'),
        span('  当前 ', 'muted'),
        span(truncateDisplay(row.current, Math.max(8, width - 12)), 'foreground'),
      ));
      if (row.delta !== '—') {
        lines.push(line(span('  Δ ', 'muted'), span(row.delta, row.tone)));
      }
    }
    return lines;
  }

  const labelW = 14;
  const deltaW = 10;
  const columnW = Math.max(12, Math.floor((width - labelW - deltaW - 6) / 2));
  lines.push(line(
    span(alignCell('字段', labelW, 'left'), 'muted'),
    span(`  ${alignCell('基线', columnW, 'left')}`, 'muted'),
    span(`  ${alignCell('当前', columnW, 'left')}`, 'muted'),
    span(`  ${alignCell('Δ', deltaW, 'right')}`, 'muted'),
  ));
  for (const row of rows) {
    lines.push(line(
      span(alignCell(row.label, labelW, 'left'), row.changed ? 'accent' : 'muted', row.changed),
      span(`  ${alignCell(truncateDisplay(row.base, columnW), columnW, 'left')}`, 'muted'),
      span(`  ${alignCell(truncateDisplay(row.current, columnW), columnW, 'left')}`, 'foreground'),
      span(`  ${alignCell(row.delta, deltaW, 'right')}`, row.tone),
    ));
  }
  if (expanded) {
    lines.push({ spans: [] });
    lines.push(line(
      span('基线因子 ', 'muted'),
      span(truncateDisplay(base.factors.join(', '), Math.max(8, width - 10)), 'muted'),
    ));
    lines.push(line(
      span('当前因子 ', 'muted'),
      span(truncateDisplay(current.factors.join(', '), Math.max(8, width - 10)), 'foreground'),
    ));
  } else {
    const added = current.factors.filter((item) => !base.factors.includes(item));
    const removed = base.factors.filter((item) => !current.factors.includes(item));
    const changes: string[] = [];
    if (added.length > 0) changes.push(`+ ${added.join(', ')}`);
    if (removed.length > 0) changes.push(`- ${removed.join(', ')}`);
    if (changes.length > 0) {
      for (const wrapped of wrapDisplay(`因子变化：${changes.join(' · ')}`, width)) {
        lines.push(line(span(wrapped, 'muted')));
      }
    }
  }
  lines.push(line(span('Ctrl+O 展开全部配置字段', 'muted')));
  return lines;
}

export function ExperimentDiff({
  base,
  current,
  theme,
  width,
  expanded = false,
  simulated = true,
}: {
  base: ExperimentRecord;
  current: ExperimentRecord;
  theme: Theme;
  width: number;
  expanded?: boolean;
  simulated?: boolean;
}) {
  const lines = buildExperimentDiffLines(base, current, { width, expanded, simulated });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
