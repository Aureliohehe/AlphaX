import React from 'react';
import { Box } from 'ink';
import { buildBrailleChart, type ChartCell, type ChartRole } from '../../charts.js';
import { displayWidth, truncateDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import { LinesView, clipStyledLine, line, span, type StyledLine } from './lines.js';

export interface EquityCurveData {
  strategy: number[];
  benchmark?: number[];
  simulated?: boolean;
}

export interface EquityCurveOptions {
  width: number;
  height?: number;
  simulated?: boolean;
}

function statsFor(values: number[]): { current: string; min: string; max: string } | null {
  if (values.length < 2 || values.some((value) => !Number.isFinite(value))) {
    return null;
  }
  const first = values[0]!;
  const last = values[values.length - 1]!;
  const change = first === 0 ? NaN : (last / first - 1) * 100;
  const sign = change > 0 ? '+' : '';
  return {
    current: Number.isFinite(change) ? `${sign}${change.toFixed(1)}%` : '—',
    min: Math.min(...values).toFixed(1),
    max: Math.max(...values).toFixed(1),
  };
}

export function buildEquityCurveLines(
  data: EquityCurveData,
  options: EquityCurveOptions,
): StyledLine[] {
  const width = Math.max(16, options.width);
  const height = Math.max(3, options.height ?? 6);
  const simulated = options.simulated ?? data.simulated ?? false;
  const lines: StyledLine[] = [];
  const title = line(span('EQUITY CURVE', 'muted', true));
  if (simulated) {
    title.spans.push(span(' · ', 'muted'), span('SIMULATED', 'warning'));
  }
  lines.push(title);

  const validStrategy = data.strategy.length >= 2
    && data.strategy.every((value) => Number.isFinite(value));
  const validBenchmark = data.benchmark !== undefined
    && data.benchmark.length >= 2
    && data.benchmark.every((value) => Number.isFinite(value));

  if (!validStrategy) {
    const count = data.strategy.length;
    lines.push(line(span(`样本不足（${count} 点），暂不绘制收益曲线`, 'muted')));
    return lines;
  }

  const chart = buildBrailleChart(
    [
      { values: data.strategy, role: 'primary' },
      ...(validBenchmark ? [{ values: data.benchmark!, role: 'secondary' as ChartRole }] : []),
    ],
    width,
    height,
  );
  if (!chart) {
    lines.push(line(span('样本不足，暂不绘制收益曲线', 'muted')));
    return lines;
  }

  const strategyStats = statsFor(data.strategy);
  const benchmarkStats = validBenchmark ? statsFor(data.benchmark!) : null;
  const legendSpans = [span('⣿ ', 'accent'), span('策略 ', 'accent')];
  if (validBenchmark) {
    legendSpans.push(span(' ⣿ ', 'muted'), span('基准', 'muted'));
  }
  const legendPlainWidth = 2 + 5 + (validBenchmark ? 7 : 0);
  const legend = line(...legendSpans);
  const statParts: string[] = [];
  if (strategyStats) statParts.push(`策略 ${strategyStats.current}`);
  if (benchmarkStats) statParts.push(`基准 ${benchmarkStats.current}`);
  const statText = statParts.join(' · ');
  if (legendPlainWidth + displayWidth(statText) + 1 <= width) {
    legend.spans.push(span(' '.repeat(width - legendPlainWidth - displayWidth(statText)), 'muted'));
    legend.spans.push(span(statText, 'muted'));
  } else if (legendPlainWidth <= width) {
    legend.spans.push(span(' '.repeat(width - legendPlainWidth), 'muted'));
  }
  lines.push(legend);

  const roleColor = (role: ChartCell['role']) => (role === 'primary' ? 'accent' : role === 'secondary' ? 'muted' : undefined);
  for (const row of chart.rows) {
    const rowLine: StyledLine = { spans: [] };
    let currentRole: ChartCell['role'] = row[0]?.role ?? 'blank';
    let buffer = '';
    const flush = () => {
      if (buffer.length === 0) return;
      const color = roleColor(currentRole);
      rowLine.spans.push(color ? span(buffer, color) : span(buffer));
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
    lines.push(rowLine);
  }

  const rangeLine = line(span(`区间 ${strategyStats?.min ?? '—'} – ${strategyStats?.max ?? '—'}`, 'muted'));
  if (simulated) {
    rangeLine.spans.push(span(' · ', 'muted'), span('演示数据，非真实回测', 'warning'));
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
}: {
  data: EquityCurveData;
  theme: Theme;
  width: number;
  height?: number;
  simulated?: boolean;
}) {
  const lines = buildEquityCurveLines(data, { width, height, ...(simulated !== undefined ? { simulated } : {}) });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
