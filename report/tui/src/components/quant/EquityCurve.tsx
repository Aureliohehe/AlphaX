import React from 'react';
import { Box } from 'ink';
import { buildBrailleChart, type ChartCell } from '../../charts.js';
import { alignCell, displayWidth, truncateDisplay, wrapDisplay } from '../../layout.js';
import { SYMBOLS } from '../../symbols.js';
import type { Theme } from '../../theme.js';
import {
  LinesView,
  clipStyledLine,
  line,
  span,
  spansWidth,
  type ColorRole,
  type StyledLine,
  type StyledSpan,
} from './lines.js';

export interface EquityCurveData {
  strategy: number[];
  benchmark?: number[];
  simulated?: boolean;
}

export interface EquityCurveSplit {
  /** Fraction of the plotted time window covered by the in-sample segment. */
  ratio: number;
  /** Human-readable segment captions, e.g. In-sample 2019-01 – 2022-12. */
  inSample: string;
  outOfSample: string;
}

export interface EquityCurveOptions {
  width: number;
  height?: number;
  simulated?: boolean;
  xLabels?: [string, string];
  split?: EquityCurveSplit;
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

function chartColor(role: ChartCell['role']): ColorRole | undefined {
  if (role === 'primary') return 'accent';
  if (role === 'secondary') return 'secondary';
  return undefined;
}

export function buildEquityCurveLines(
  data: EquityCurveData,
  options: EquityCurveOptions,
): StyledLine[] {
  const width = Math.max(16, options.width);
  const height = Math.max(3, options.height ?? 6);
  const simulated = options.simulated ?? data.simulated ?? false;
  const split = options.split;
  const lines: StyledLine[] = [];
  const title = line(
    span(SYMBOLS.result, 'accent', true),
    span(' EQUITY CURVE', 'heading', true),
  );
  if (simulated) {
    title.spans.push(span('  SIMULATED', 'warning'));
  }
  lines.push(clipStyledLine(title, width));

  if (split) {
    const segmentText = `${split.inSample} ${SYMBOLS.verticalRule} ${split.outOfSample}`;
    if (displayWidth(segmentText) <= width) {
      lines.push(line(span(segmentText, 'secondary')));
    } else {
      for (const text of wrapDisplay(split.inSample, width)) {
        lines.push(line(span(text, 'secondary')));
      }
      for (const text of wrapDisplay(split.outOfSample, width)) {
        lines.push(line(span(text, 'secondary')));
      }
    }
  }

  const strategyReturns = returnSeries(data.strategy);
  if (!strategyReturns) {
    lines.push(line(span(`样本不足（${data.strategy.length} 点），暂不绘制收益曲线`, 'secondary')));
    return lines;
  }
  const benchmarkReturns = data.benchmark ? returnSeries(data.benchmark) : null;
  const allReturns = [...strategyReturns, ...(benchmarkReturns ?? [])];
  const minReturn = Math.min(...allReturns);
  const maxReturn = Math.max(...allReturns);
  const midReturn = (maxReturn + minReturn) / 2;
  const gutterWidth = Math.min(9, Math.max(6, Math.max(
    displayWidth(formatAxisReturn(maxReturn)),
    displayWidth(formatAxisReturn(midReturn)),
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
    span('Strategy ', 'accent', true),
    span(formatAxisReturn(strategyEnd), 'strong', true),
  );
  if (benchmarkEnd !== null) {
    legendLeft.spans.push(
      span('   ⠶ ', 'secondary'),
      span('Benchmark ', 'secondary'),
      span(formatAxisReturn(benchmarkEnd), 'foreground'),
    );
  }
  lines.push(clipStyledLine(legendLeft, width));

  const splitColumn = split
    ? Math.min(
      Math.max(1, chartWidth - 2),
      Math.max(0, Math.round(Math.min(1, Math.max(0, split.ratio)) * (chartWidth - 1))),
    )
    : null;
  const midRow = Math.floor((chart.rows.length - 1) / 2);

  chart.rows.forEach((row, rowIndex) => {
    const rowSpans: StyledSpan[] = [];
    let label = '';
    let axis = '│';
    if (rowIndex === 0) {
      label = formatAxisReturn(maxReturn);
      axis = '┤';
    } else if (rowIndex === chart.rows.length - 1) {
      label = formatAxisReturn(minReturn);
      axis = '└';
    } else if (rowIndex === midRow) {
      label = formatAxisReturn(midReturn);
      axis = '┤';
    }
    rowSpans.push(
      span(alignCell(label, gutterWidth - 1, 'right'), 'secondary'),
      span(axis, 'border'),
    );

    let runRole: ChartCell['role'] | null = null;
    let runText = '';
    const flush = () => {
      if (!runText) return;
      const color = chartColor(runRole ?? 'blank');
      rowSpans.push(color ? span(runText, color) : span(runText, 'foreground'));
      runText = '';
      runRole = null;
    };
    row.forEach((cell, columnIndex) => {
      if (columnIndex === splitColumn) {
        flush();
        rowSpans.push(span('┊', 'warning', true));
      }
      if (runRole === null) {
        runRole = cell.role;
        runText = cell.char;
      } else if (cell.role === runRole) {
        runText += cell.char;
      } else {
        flush();
        runRole = cell.role;
        runText = cell.char;
      }
    });
    flush();
    lines.push(clipStyledLine({ spans: rowSpans }, width));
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
  if (split) {
    rangeLine.spans.push(span('  ', 'muted'), span('┊ split', 'warning'));
  }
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
  split,
}: {
  data: EquityCurveData;
  theme: Theme;
  width: number;
  height?: number;
  simulated?: boolean;
  xLabels?: [string, string];
  split?: EquityCurveSplit;
}) {
  const lines = buildEquityCurveLines(data, {
    width,
    height,
    simulated,
    xLabels,
    split,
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
