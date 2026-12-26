import React from 'react';
import { Box } from 'ink';
import { buildBrailleChart, type ChartCell } from '../../charts.js';
import { alignCell, displayWidth, truncateDisplay } from '../../layout.js';
import { SYMBOLS } from '../../symbols.js';
import type { Theme } from '../../theme.js';
import {
  LinesView,
  clipStyledLine,
  line,
  span,
  spansWidth,
  type StyledLine,
} from './lines.js';

export interface EquityCurveData {
  strategy: number[];
  benchmark?: number[];
  simulated?: boolean;
}

export interface EquityCurveOptions {
  width: number;
  height?: number;
  simulated?: boolean;
  xLabels?: [string, string];
}

function returnSeries(values: number[]): number[] | null {
  if (values.length < 2 || values.some((value) => !Number.isFinite(value))) return null;
  const base = values[0]!;
  if (base === 0) return null;
  return values.map((value) => (value / base - 1) * 100);
}

function formatAxisReturn(value: number): string {
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(1)}%`;
}

function formatRangeReturn(value: number): string {
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(1)}%`;
}

function endReturn(values: number[]): number | null {
  const normalized = returnSeries(values);
  return normalized ? normalized[normalized.length - 1]! : null;
}

export function buildEquityCurveLines(
  data: EquityCurveData,
  options: EquityCurveOptions,
): StyledLine[] {
  const width = Math.max(16, options.width);
  const height = Math.max(3, options.height ?? 6);
  const simulated = options.simulated ?? data.simulated ?? false;
  const lines: StyledLine[] = [];
  const title = line(
    span(SYMBOLS.result, 'accent', true),
    span(' EQUITY CURVE', 'heading', true),
  );
  if (simulated) {
    title.spans.push(span('  SIMULATED', 'warning'));
  }
  lines.push(clipStyledLine(title, width));

  const strategyReturns = returnSeries(data.strategy);
  if (!strategyReturns) {
    lines.push(line(span(`样本不足（${data.strategy.length} 点），暂不绘制收益曲线`, 'secondary')));
    return lines;
  }
  const benchmarkReturns = data.benchmark ? returnSeries(data.benchmark) : null;
  const allReturns = [...strategyReturns, ...(benchmarkReturns ?? [])];
  const minReturn = Math.min(...allReturns);
  const maxReturn = Math.max(...allReturns);
  const gutterWidth = Math.min(8, Math.max(6, Math.max(
    displayWidth(formatAxisReturn(maxReturn)),
    displayWidth(formatAxisReturn(minReturn)),
  ) + 1));
  const chartWidth = Math.max(8, width - gutterWidth - 1);
  const chart = buildBrailleChart(
    [
      { values: strategyReturns, role: 'primary' },
      ...(benchmarkReturns ? [{ values: benchmarkReturns, role: 'secondary' as const }] : []),
    ],
    chartWidth,
    height,
  );
  if (!chart) {
    lines.push(line(span('样本不足，暂不绘制收益曲线', 'secondary')));
    return lines;
  }

  const strategyEnd = strategyReturns[strategyReturns.length - 1]!;
  const benchmarkEnd = benchmarkReturns ? benchmarkReturns[benchmarkReturns.length - 1]! : null;
  const legendLeft = line(
    span('⣿ ', 'accent'),
    span('策略 ', 'accent', true),
    span(formatAxisReturn(strategyEnd), 'strong', true),
  );
  if (benchmarkEnd !== null) {
    legendLeft.spans.push(
      span('   ⣿ ', 'muted'),
      span('基准 ', 'secondary'),
      span(formatAxisReturn(benchmarkEnd), 'foreground'),
    );
  }
  lines.push(clipStyledLine(legendLeft, width));

  const cellColor = (role: ChartCell['role']) => (
    role === 'primary' ? 'accent' : role === 'secondary' ? 'muted' : undefined
  );
  chart.rows.forEach((row, rowIndex) => {
    const rowLine: StyledLine = { spans: [] };
    let label = '';
    let axis = '│';
    if (rowIndex === 0) {
      label = formatAxisReturn(maxReturn);
      axis = '┤';
    } else if (rowIndex === chart.rows.length - 1) {
      label = formatAxisReturn(minReturn);
      axis = '└';
    }
    rowLine.spans.push(
      span(alignCell(label, gutterWidth - 1, 'right'), 'secondary'),
      span(axis, 'border'),
    );
    let currentRole: ChartCell['role'] = row[0]?.role ?? 'blank';
    let buffer = '';
    const flush = () => {
      if (!buffer) return;
      const color = cellColor(currentRole);
      rowLine.spans.push(color ? span(buffer, color) : span(buffer, 'foreground'));
      buffer = '';
    };
    for (const cell of row) {
      if (cell.role !== currentRole) {
        flush();
        currentRole = cell.role;
      }
      buffer += cell.char;
    }
    flush();
    lines.push(clipStyledLine(rowLine, width));
  });

  if (options.xLabels) {
    const [startLabel, endLabel] = options.xLabels;
    const padding = Math.max(1, chartWidth - displayWidth(startLabel) - displayWidth(endLabel));
    lines.push(clipStyledLine(line(
      span(' '.repeat(gutterWidth), 'muted'),
      span(startLabel, 'muted'),
      span(' '.repeat(padding), 'muted'),
      span(endLabel, 'muted'),
    ), width));
  }

  const rangeLine = line(
    span(`区间 ${formatRangeReturn(minReturn)} – ${formatRangeReturn(maxReturn)}`, 'secondary'),
  );
  if (simulated) {
    rangeLine.spans.push(span('  ·  ', 'muted'), span('演示数据，非真实回测', 'warning'));
  }
  lines.push(clipStyledLine(rangeLine, width));
  return lines;
}

export function EquityCurve({
  data,
  theme,
  width,
  height,
  simulated,
  xLabels,
}: {
  data: EquityCurveData;
  theme: Theme;
  width: number;
  height?: number;
  simulated?: boolean;
  xLabels?: [string, string];
}) {
  const lines = buildEquityCurveLines(data, {
    width,
    height,
    simulated,
    xLabels,
  });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}

export function equityLineWidth(value: StyledLine): number {
  return spansWidth(value.spans);
}

export function equityTruncate(value: string, width: number): string {
  return truncateDisplay(value, width);
}
