import React from 'react';
import { Box } from 'ink';
import { alignCell, truncateDisplay, wrapDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import { SYMBOLS } from '../../symbols.js';
import { LinesView, clipStyledLine, line, span, type ColorRole, type StyledLine } from './lines.js';
import type { BacktestBlock, BacktestSummaryData } from './types.js';

export type BacktestField = 'cumulative' | 'annualized' | 'sharpe' | 'maxDrawdown' | 'turnover' | 'costBps';

interface FieldDefinition {
  key: BacktestField;
  label: string;
  format: (value: number | null | undefined) => string;
}

export function formatSignedPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${(value * 100).toFixed(digits)}%`;
}

export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatSharpe(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toFixed(2);
}

export function formatCost(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value.toFixed(1)} bps`;
}

export function formatMetricForRole(value: number | null | undefined, key: BacktestField): string {
  if (key === 'sharpe') return formatSharpe(value);
  if (key === 'costBps') return formatCost(value);
  if (key === 'turnover') return formatPercent(value);
  return formatSignedPercent(value);
}

export function metricRole(key: BacktestField, value: number | null | undefined): ColorRole {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'muted';
  if (key === 'cumulative' || key === 'annualized') {
    return value < 0 ? 'error' : 'foreground';
  }
  if (key === 'sharpe') {
    if (value < 0) return 'error';
    return value < 0.5 ? 'warning' : 'foreground';
  }
  if (key === 'maxDrawdown') {
    return value <= -0.15 ? 'error' : 'warning';
  }
  if (key === 'costBps') {
    return value >= 20 ? 'warning' : 'foreground';
  }
  return 'foreground';
}

const FIELD_DEFINITIONS: FieldDefinition[] = [
  { key: 'cumulative', label: '累计收益', format: (value) => formatSignedPercent(value) },
  { key: 'annualized', label: '年化收益', format: (value) => formatSignedPercent(value) },
  { key: 'sharpe', label: 'Sharpe', format: (value) => formatSharpe(value) },
  { key: 'maxDrawdown', label: '最大回撤', format: (value) => formatSignedPercent(value) },
  { key: 'turnover', label: '年换手率', format: (value) => formatPercent(value) },
  { key: 'costBps', label: '交易成本', format: (value) => formatCost(value) },
];

export function buildBacktestSummaryLines(
  data: BacktestSummaryData,
  width: number,
  options: { expanded?: boolean } = {},
): StyledLine[] {
  const { expanded = false } = options;
  const lines: StyledLine[] = [];
  const titleSpans = [
    span(SYMBOLS.result, 'accent', true),
    span(' RESEARCH RESULT', 'heading', true),
  ];
  if (data.simulated) {
    titleSpans.push(span('  SIMULATED 演示数据', 'warning'));
  }
  lines.push(clipStyledLine(line(...titleSpans), width));
  const subtitleParts = [data.experimentId, data.subtitle].filter(Boolean);
  if (subtitleParts.length > 0) {
    lines.push(line(span(truncateDisplay(subtitleParts.join(' · '), width), 'secondary')));
  }
  const compactPeriod = (value: string): string => value.replace(/\s*–\s*/g, '–');
  const periodText = `IS ${compactPeriod(data.periods.inSample)}  ·  OOS ${compactPeriod(data.periods.outOfSample)}`;
  for (const text of wrapDisplay(periodText, width)) {
    lines.push(line(span(text, 'muted')));
  }
  lines.push({ spans: [] });

  const oos = data.outOfSample;
  const tiles: Array<{ label: string; value: string; color: ColorRole }> = [
    { label: 'OOS annualized', value: formatSignedPercent(oos.annualized), color: oos.annualized !== null && oos.annualized < 0 ? 'error' : 'strong' },
    { label: 'OOS Sharpe', value: formatSharpe(oos.sharpe), color: metricRole('sharpe', oos.sharpe) === 'foreground' ? 'strong' : metricRole('sharpe', oos.sharpe) },
    { label: 'OOS max DD', value: formatSignedPercent(oos.maxDrawdown), color: metricRole('maxDrawdown', oos.maxDrawdown) },
  ];
  if (width >= 46) {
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
    const labelWidth = Math.min(
      Math.max(width - 10, 8),
      Math.max(...tiles.map((tile) => tile.label.length), 10),
    );
    for (const tile of tiles) {
      lines.push(clipStyledLine(line(
        span(alignCell(tile.label, labelWidth, 'left'), 'secondary'),
        span(' ', 'muted'),
        span(tile.value, tile.color, true),
      ), width));
    }
  }

  const riskNotes = data.notes ?? [];
  if (riskNotes.length > 0) {
    lines.push({ spans: [] });
    for (const note of riskNotes) {
      for (const text of wrapDisplay(note, width)) {
        lines.push(line(span(text, 'warning')));
      }
    }
  }
  lines.push({ spans: [] });

  const coreFields: FieldDefinition[] = [FIELD_DEFINITIONS[1]!, FIELD_DEFINITIONS[2]!, FIELD_DEFINITIONS[3]!];
  const detailFields: FieldDefinition[] = [...coreFields, FIELD_DEFINITIONS[0]!, FIELD_DEFINITIONS[4]!, FIELD_DEFINITIONS[5]!];
  const fields = expanded ? detailFields : coreFields;
  const label = (field: FieldDefinition): string => {
    if (field.key === 'maxDrawdown') return 'Max DD';
    return field.label;
  };
  const metricLabel = (field: FieldDefinition): string => {
    const english: Record<BacktestField, string> = {
      cumulative: 'Cumulative',
      annualized: 'Annualized',
      sharpe: 'Sharpe',
      maxDrawdown: 'Max DD',
      turnover: 'Turnover',
      costBps: 'Cost',
    };
    return english[field.key];
  };
  const metricW = Math.min(13, Math.max(9, Math.floor(width * 0.28)));
  const colW = Math.max(9, Math.floor((width - metricW - 4) / 2));
  lines.push(clipStyledLine(line(
    span(alignCell('Metric', metricW, 'left'), 'secondary', true),
    span(`  ${alignCell('In-sample', colW, 'right')}`, 'secondary', true),
    span(`  ${alignCell('Out-of-sample', colW, 'right')}`, 'secondary', true),
  ), width));
  for (const field of fields) {
    const inValue = data.inSample[field.key];
    const outValue = data.outOfSample[field.key];
    lines.push(clipStyledLine(line(
      span(alignCell(metricLabel(field), metricW, 'left'), 'secondary'),
      span(`  ${alignCell(field.format(inValue), colW, 'right')}`, 'foreground'),
      span(`  ${alignCell(field.format(outValue), colW, 'right')}`, metricRole(field.key, outValue), metricRole(field.key, outValue) !== 'foreground'),
    ), width));
  }
  if (expanded) {
    lines.push({ spans: [] });
    const parts: string[] = [];
    if (data.benchmark?.inSample?.annualized !== undefined) {
      parts.push(`样本内 ${formatSignedPercent(data.benchmark.inSample.annualized)}`);
    }
    if (data.benchmark?.outOfSample?.annualized !== undefined) {
      parts.push(`样本外 ${formatSignedPercent(data.benchmark.outOfSample.annualized)}`);
    }
    if (parts.length > 0) {
      lines.push(line(span(truncateDisplay(`基准年化 · ${parts.join(' / ')}`, width), 'secondary')));
    }
  }
  lines.push({ spans: [] });
  lines.push(line(span(
    expanded
      ? 'Ctrl+O · Collapse details   Ctrl+R · Compare experiments'
      : 'Ctrl+O · Details   Ctrl+R · Compare experiments',
    'secondary',
  )));
  void label;
  return lines.map((value) => clipStyledLine(value, width));
}

export function BacktestSummary({
  data,
  theme,
  width,
  expanded = false,
}: {
  data: BacktestSummaryData;
  theme: Theme;
  width: number;
  expanded?: boolean;
}) {
  const lines = buildBacktestSummaryLines(data, width, { expanded });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
