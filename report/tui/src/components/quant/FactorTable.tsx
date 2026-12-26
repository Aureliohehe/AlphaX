import React from 'react';
import { Box } from 'ink';
import { SYMBOLS } from '../../symbols.js';
import { alignCell, truncateDisplay } from '../../layout.js';
import type { Theme } from '../../theme.js';
import { LinesView, line, span, spansWidth, type StyledLine } from './lines.js';
import type { FactorRow, FactorSortKey } from './types.js';

export const FACTOR_SORTS: FactorSortKey[] = ['rankIc', 'icir', 'coverage', 'name'];

export const FACTOR_SORT_LABELS: Record<FactorSortKey, string> = {
  rankIc: 'Rank IC ↓',
  icir: 'ICIR ↓',
  coverage: 'Coverage ↓',
  name: 'Name A→Z',
};

function factorValue(row: FactorRow, key: FactorSortKey): number | string {
  if (key === 'name') return row.name.toLowerCase();
  const value = row[key];
  return value === null || value === undefined || !Number.isFinite(value) ? Number.NEGATIVE_INFINITY : value;
}

export function sortFactors(rows: FactorRow[], sortBy: FactorSortKey): FactorRow[] {
  return [...rows].sort((left, right) => {
    const a = factorValue(left, sortBy);
    const b = factorValue(right, sortBy);
    if (typeof a === 'string' && typeof b === 'string') {
      return a.localeCompare(b);
    }
    return Number(b) - Number(a);
  });
}

function formatMetric(value: number | null | undefined, digits: number): string {
  return value === null || value === undefined || !Number.isFinite(value) ? SYMBOLS.ellipsis : value.toFixed(digits);
}

function formatCoverage(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? SYMBOLS.ellipsis
    : `${(value * 100).toFixed(1)}%`;
}

function formatTurnover(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value)
    ? SYMBOLS.ellipsis
    : `${(value * 100).toFixed(1)}%`;
}

export interface FactorTableOptions {
  width: number;
  selectedIndex?: number;
  sortBy?: FactorSortKey;
  expandedId?: string | null;
  title?: string;
  hint?: string;
  focused?: boolean;
}

export function buildFactorTableLines(
  rows: FactorRow[],
  options: FactorTableOptions,
): StyledLine[] {
  const {
    width, selectedIndex = 0, sortBy = 'rankIc', expandedId = null,
    title = 'FACTOR EVALUATION', hint, focused = false,
  } = options;
  const lines: StyledLine[] = [
    line(
      span(title, 'heading', true),
      span(`  ${FACTOR_SORT_LABELS[sortBy]}`, 'secondary'),
    ),
  ];
  if (rows.length === 0) {
    lines.push(line(span('暂无因子评价结果', 'secondary')));
    return lines;
  }
  const showTurnover = width >= 74;
  const showCoverage = width >= 46;
  const showIcir = width >= 34;
  const markerWidth = 2;
  const nameFixed = 2 + 7 + (showIcir ? 2 + 5 : 0) + (showCoverage ? 2 + 8 : 0) + (showTurnover ? 2 + 8 : 0);
  const nameWidth = Math.max(8, Math.min(28, width - markerWidth - nameFixed));
  const header = line(
    span(' '.repeat(markerWidth), 'secondary'),
    span(alignCell('Factor', nameWidth, 'left'), 'secondary', true),
    span(`  ${alignCell('Rank IC', 7, 'right')}`, 'secondary', true),
  );
  if (showIcir) {
    header.spans.push(span(`  ${alignCell('ICIR', 5, 'right')}`, 'secondary', true));
  }
  if (showCoverage) {
    header.spans.push(span(`  ${alignCell('Coverage', 8, 'right')}`, 'secondary', true));
  }
  if (showTurnover) {
    header.spans.push(span(`  ${alignCell('Turnover', 8, 'right')}`, 'secondary', true));
  }
  lines.push(header);

  const sorted = sortFactors(rows, sortBy);
  const safeSelected = sorted.length === 0 ? 0 : Math.min(Math.max(0, selectedIndex), sorted.length - 1);
  sorted.forEach((row, index) => {
    const selected = index === safeSelected;
    const missing = row.rankIc === null && row.icir === null;
    const bg = selected ? (focused ? 'border' : 'surface') : undefined;
    const rowLine = line(
      span(selected ? `${SYMBOLS.selected} ` : '  ', selected ? 'accent' : 'muted', selected, bg),
      span(alignCell(row.name, nameWidth, 'left'), selected ? 'accent' : missing ? 'muted' : 'foreground', selected, bg),
      span(`  ${alignCell(formatMetric(row.rankIc, 3), 7, 'right')}`, selected ? 'strong' : 'foreground', selected, bg),
    );
    if (showIcir) {
      rowLine.spans.push(span(`  ${alignCell(formatMetric(row.icir, 2), 5, 'right')}`, selected ? 'strong' : 'foreground', false, bg));
    }
    if (showCoverage) {
      rowLine.spans.push(span(`  ${alignCell(formatCoverage(row.coverage), 8, 'right')}`, selected ? 'strong' : 'foreground', false, bg));
    }
    if (showTurnover) {
      rowLine.spans.push(span(`  ${alignCell(formatTurnover(row.turnover), 8, 'right')}`, 'secondary', false, bg));
    }
    if (selected) {
      const used = spansWidth(rowLine.spans);
      rowLine.spans.push(span(' '.repeat(Math.max(0, width - used)), 'foreground', false, focused ? 'border' : 'surface'));
    }
    lines.push(rowLine);
    if (expandedId === row.id) {
      if (row.description) {
        lines.push(line(span(`    ${truncateDisplay(row.description, Math.max(8, width - 4))}`, 'foreground')));
      }
      if (row.expression) {
        lines.push(line(span('    表达式 ', 'muted'), span(truncateDisplay(row.expression, Math.max(8, width - 12)), 'accent')));
      }
      if (row.sample) {
        lines.push(line(span('    样本   ', 'muted'), span(truncateDisplay(row.sample, Math.max(8, width - 12)), 'muted')));
      }
    }
  });
  if (hint) {
    lines.push(line(span(hint, 'muted')));
  }
  return lines;
}

export function FactorTable({
  rows,
  theme,
  width,
  selectedIndex = 0,
  sortBy = 'rankIc',
  expandedId = null,
  title,
  hint,
  focused = false,
}: {
  rows: FactorRow[];
  theme: Theme;
  width: number;
} & Omit<FactorTableOptions, 'width'>) {
  const lines = buildFactorTableLines(rows, {
    width,
    selectedIndex,
    sortBy,
    expandedId,
    focused,
    ...(title ? { title } : {}),
    ...(hint ? { hint } : {}),
  });
  return (
    <Box flexDirection="column" width={width}>
      <LinesView lines={lines} theme={theme} />
    </Box>
  );
}
