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
      label: 'Factors',
      base: String(base.factors.length),
      current: String(current.factors.length),
      delta: factorDeltaText,
      changed: factorDelta !== 0,
      tone: 'muted',
    },
    {
      label: 'Factor set',
      base: base.factors.join(', '),
      current: current.factors.join(', '),
      delta: factorChangeText,
      changed: factorsChanged,
      tone: 'muted',
    },
    {
      label: 'Data scope',
      base: base.scope,
      current: current.scope,
      delta: scopeChanged ? 'changed' : '—',
      changed: scopeChanged,
      tone: scopeChanged ? 'warning' : 'muted',
    },
    {
      label: 'Horizon',
      base: base.horizon,
      current: current.horizon,
      delta: horizonChanged ? `${base.horizon} → ${current.horizon}` : '—',
      changed: horizonChanged,
      tone: 'muted',
    },
    {
      label: 'Neutralization',
      base: base.neutralize,
      current: current.neutralize,
      delta: neutralizeChanged ? 'changed' : '—',
      changed: neutralizeChanged,
      tone: 'muted',
    },
    {
      label: 'Cost',
      base: formatCost(base.costBps),
      current: formatCost(current.costBps),
      delta: costDiff === null ? '—' : `${costDiff > 0 ? '+' : ''}${costDiff.toFixed(1)} bps`,
      changed: costDiff !== null && Math.abs(costDiff) > 1e-9,
      tone: costDiff === null ? 'muted' : costDiff > 0 ? 'warning' : costDiff < 0 ? 'success' : 'muted',
    },
    {
      label: 'IS annualized',
      base: formatSignedPercent(base.metrics.inSampleAnnualized),
      current: formatSignedPercent(current.metrics.inSampleAnnualized),
      delta: inSampleDelta.text,
      changed: base.metrics.inSampleAnnualized !== current.metrics.inSampleAnnualized,
      tone: inSampleDelta.tone,
    },
    {
      label: 'OOS annualized',
      base: formatSignedPercent(base.metrics.outOfSampleAnnualized),
      current: formatSignedPercent(current.metrics.outOfSampleAnnualized),
      delta: outSampleDelta.text,
      changed: base.metrics.outOfSampleAnnualized !== current.metrics.outOfSampleAnnualized,
      tone: outSampleDelta.tone,
    },
    {
      label: 'OOS Sharpe',
      base: formatSharpe(base.metrics.outOfSampleSharpe),
      current: formatSharpe(current.metrics.outOfSampleSharpe),
      delta: sharpeDelta.text,
      changed: base.metrics.outOfSampleSharpe !== current.metrics.outOfSampleSharpe,
      tone: sharpeDelta.tone,
    },
    {
      label: 'OOS max DD',
      base: formatSignedPercent(base.metrics.outOfSampleMaxDrawdown),
      current: formatSignedPercent(current.metrics.outOfSampleMaxDrawdown),
      delta: drawdownDelta.text,
      changed: base.metrics.outOfSampleMaxDrawdown !== current.metrics.outOfSampleMaxDrawdown,
      tone: drawdownDelta.tone,
    },
    {
      label: 'OOS turnover',
      base: formatPercent(base.metrics.outOfSampleTurnover),
      current: formatPercent(current.metrics.outOfSampleTurnover),
      delta: percentDelta(base.metrics.outOfSampleTurnover ?? null, current.metrics.outOfSampleTurnover ?? null).text,
      changed: base.metrics.outOfSampleTurnover !== current.metrics.outOfSampleTurnover,
      tone: 'muted',
    },
    {
      label: 'Params',
      base: base.params,
      current: current.params,
      delta: paramsChanged ? 'changed' : '—',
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
  const title = line(span('EXPERIMENT DIFF', 'heading', true));
  if (simulated) {
    title.spans.push(span('  ', 'secondary'), span('SIMULATED', 'warning'));
  }
  lines.push(title);
  lines.push(line(
    span(`${base.id}`, 'secondary'),
    span(' → ', 'muted'),
    span(`${current.id}`, 'accent', true),
    span(base.label ? ` · ${base.label}` : '', 'secondary'),
  ));

  const rows = buildExperimentDiffRows(base, current);
  if (width < 62) {
    for (const row of rows) {
      lines.push(line(span(row.label, row.changed ? 'accent' : 'secondary', row.changed)));
      lines.push(line(
        span('  Base  ', 'secondary'),
        span(truncateDisplay(row.base, Math.max(8, width - 12)), 'muted'),
        span('  Now   ', 'secondary'),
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
    span(alignCell('Field', labelW, 'left'), 'secondary', true),
    span(`  ${alignCell('Baseline', columnW, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Current', columnW, 'left')}`, 'secondary', true),
    span(`  ${alignCell('Δ', deltaW, 'right')}`, 'secondary', true),
  ));
  for (const row of rows) {
    const changedTone = row.changed ? 'accent' : 'secondary';
    lines.push(line(
      span(alignCell(row.label, labelW, 'left'), changedTone, row.changed),
      span(`  ${alignCell(truncateDisplay(row.base, columnW), columnW, 'left')}`, 'secondary'),
      span(`  ${alignCell(truncateDisplay(row.current, columnW), columnW, 'left')}`, row.changed ? 'strong' : 'foreground', row.changed),
      span(`  ${alignCell(row.delta, deltaW, 'right')}`, row.tone, row.changed),
    ));
  }
  if (expanded) {
    lines.push({ spans: [] });
    lines.push(line(
      span('Base factors ', 'secondary'),
      span(truncateDisplay(base.factors.join(', '), Math.max(8, width - 10)), 'muted'),
    ));
    lines.push(line(
      span('Current factors ', 'secondary'),
      span(truncateDisplay(current.factors.join(', '), Math.max(8, width - 10)), 'foreground'),
    ));
  } else {
    const added = current.factors.filter((item) => !base.factors.includes(item));
    const removed = base.factors.filter((item) => !current.factors.includes(item));
    const changes: string[] = [];
    if (added.length > 0) changes.push(`+ ${added.join(', ')}`);
    if (removed.length > 0) changes.push(`- ${removed.join(', ')}`);
    if (changes.length > 0) {
      for (const wrapped of wrapDisplay(`Factor changes: ${changes.join(' · ')}`, width)) {
        lines.push(line(span(wrapped, 'muted')));
      }
    }
  }
  lines.push(line(span('Ctrl+O · Expand full configuration', 'secondary')));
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
