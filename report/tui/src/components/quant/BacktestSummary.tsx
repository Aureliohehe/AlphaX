import React from 'react';
import { Box } from 'ink';
import { alignCell, truncateDisplay, wrapDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import { LinesView, line, span, type ColorRole, type StyledLine } from './lines.js';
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
): StyledLine[] {
  const lines: StyledLine[] = [];
  const titleSpans = [span('BACKTEST', 'muted', true)];
  if (data.simulated) {
    titleSpans.push(span(' · ', 'muted'), span('SIMULATED 演示数据', 'warning'));
  }
  lines.push(line(...titleSpans));

  const twoColumn = width >= 44;
  const shortPeriod = (value: string): string => {
    const years = value.match(/\d{4}/g);
    if (years && years.length >= 2) {
      return `${years[0]!.slice(2)}–${years[1]!.slice(2)}`;
    }
    return value;
  };

  if (twoColumn) {
    const labelW = 10;
    const valueW = Math.max(10, Math.floor((width - labelW - 4) / 2));
    const header = line(
      span(alignCell('指标', labelW, 'left'), 'muted'),
      span(`  ${alignCell(`样本内 ${shortPeriod(data.periods.inSample)}`, valueW, 'right')}`, 'muted'),
      span(`  ${alignCell(`样本外 ${shortPeriod(data.periods.outOfSample)}`, valueW, 'right')}`, 'muted'),
    );
    lines.push(header);
    for (const field of FIELD_DEFINITIONS) {
      const inValue = data.inSample[field.key];
      const outValue = data.outOfSample[field.key];
      const row = line(
        span(alignCell(field.label, labelW, 'left'), 'muted'),
        span(`  ${alignCell(field.format(inValue), valueW, 'right')}`, metricRole(field.key, inValue)),
        span(`  ${alignCell(field.format(outValue), valueW, 'right')}`, metricRole(field.key, outValue)),
      );
      lines.push(row);
    }
  } else {
    lines.push(line(span('指标', 'muted')));
    const blocks: Array<{ label: string; block: BacktestBlock }> = [
      { label: `样本内 ${data.periods.inSample}`, block: data.inSample },
      { label: `样本外 ${data.periods.outOfSample}`, block: data.outOfSample },
    ];
    const labelW = 10;
    const valueW = Math.max(8, Math.min(14, width - labelW - 1));
    blocks.forEach(({ label, block }, blockIndex) => {
      if (blockIndex > 0) lines.push({ spans: [] });
      lines.push(line(span(truncateDisplay(label, width), 'foreground', true)));
      for (const field of FIELD_DEFINITIONS) {
        const value = block[field.key];
        lines.push(line(
          span(alignCell(field.label, labelW, 'left'), 'muted'),
          span(` ${alignCell(field.format(value), valueW, 'right')}`, metricRole(field.key, value)),
        ));
      }
    });
  }

  if (data.benchmark) {
    const parts: string[] = [];
    if (data.benchmark.inSample?.annualized !== undefined) {
      parts.push(`样本内 ${formatSignedPercent(data.benchmark.inSample.annualized)}`);
    }
    if (data.benchmark.outOfSample?.annualized !== undefined) {
      parts.push(`样本外 ${formatSignedPercent(data.benchmark.outOfSample.annualized)}`);
    }
    if (parts.length > 0) {
      lines.push(line(span(truncateDisplay(`基准年化 · ${parts.join(' / ')}`, width), 'muted')));
    }
  }
  for (const note of data.notes ?? []) {
    for (const wrapped of wrapDisplay(note, width)) {
      lines.push(line(span(wrapped, data.simulated ? 'warning' : 'muted')));
    }
  }
  for (const wrapped of wrapDisplay(`区间：${data.periods.inSample} / ${data.periods.outOfSample}`, width)) {
    lines.push(line(span(wrapped, 'muted')));
  }
  return lines;
}

export function BacktestSummary({
  data,
  theme,
  width,
}: {
  data: BacktestSummaryData;
  theme: Theme;
  width: number;
}) {
  const lines = buildBacktestSummaryLines(data, width);
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
