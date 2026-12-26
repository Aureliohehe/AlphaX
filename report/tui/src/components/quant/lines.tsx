/**
 * Small styled-line kernel shared by quant components and the prototype
 * transcript. All colors are semantic ThemeColors roles, never raw hex values.
 */
import React from 'react';
import { Box, Text } from 'ink';
import { displayWidth, truncateDisplay, wrapDisplay } from '../../layout.js';
import { SYMBOLS } from '../../symbols.js';
import type { Theme, ThemeColors } from '../../theme.js';

export type ColorRole = keyof ThemeColors;

export interface StyledSpan {
  text: string;
  color?: ColorRole;
  bold?: boolean;
  background?: ColorRole;
}

export interface StyledLine {
  spans: StyledSpan[];
}

export function span(
  text: string,
  color?: ColorRole,
  bold = false,
  background?: ColorRole,
): StyledSpan {
  return { text, color, bold, background };
}

export function blankLine(): StyledLine {
  return { spans: [] };
}

export function line(...spans: StyledSpan[]): StyledLine {
  return { spans };
}

export function renderLineContent(lineValue: StyledLine, theme: Theme): React.ReactNode {
  return lineValue.spans.map((item, index) => (
    <Text
      key={index}
      color={item.color ? theme.colors[item.color] : undefined}
      backgroundColor={item.background ? theme.colors[item.background] : undefined}
      bold={item.bold ?? false}
    >
      {item.text}
    </Text>
  ));
}

export function StyledLineView({
  value,
  theme,
}: {
  value: StyledLine;
  theme: Theme;
}) {
  return <Text>{value.spans.length === 0 ? ' ' : renderLineContent(value, theme)}</Text>;
}

export function LinesView({
  lines,
  theme,
}: {
  lines: StyledLine[];
  theme: Theme;
}) {
  return (
    <Box flexDirection="column">
      {lines.map((value, index) => (
        <Text key={index}>{value.spans.length === 0 ? ' ' : renderLineContent(value, theme)}</Text>
      ))}
    </Box>
  );
}

/** Join styled spans and pad/truncate a plain line wrapper around a column. */
export function lineText(value: StyledLine): string {
  return value.spans.map((item) => item.text).join('');
}

/** Render a StyledLine to a plain string (used for tests/debugging only). */
export function plainLines(lines: StyledLine[]): string {
  return lines.map(lineText).join('\n');
}

/** Clip a styled line to an exact terminal-cell width with an ellipsis. */
export function clipStyledLine(value: StyledLine, width: number): StyledLine {
  if (width <= 0) {
    return { spans: [] };
  }
  const spans: StyledSpan[] = [];
  let used = 0;
  for (const item of value.spans) {
    const itemWidth = displayWidth(item.text);
    if (used + itemWidth <= width) {
      spans.push(item);
      used += itemWidth;
      continue;
    }
    const remaining = width - used;
    if (remaining > 0) {
      spans.push({ ...item, text: truncateDisplay(item.text, remaining) });
    }
    break;
  }
  return { spans };
}

/** Wrap plain text into padded cell lines using a role. */
export function wrapStyledText(
  text: string,
  width: number,
  color?: ColorRole,
  bold = false,
): StyledLine[] {
  return wrapDisplay(text, width).map((item) => line(span(item, color, bold)));
}


export function spansWidth(spans: StyledSpan[]): number {
  return spans.reduce((total, item) => total + displayWidth(item.text), 0);
}

/** Join left/right styled spans to an exact terminal-cell width. */
export function twoSided(left: StyledSpan[], right: StyledSpan[], width: number): StyledLine {
  if (width <= 0) return { spans: [] };
  const leftWidth = spansWidth(left);
  const rightWidth = spansWidth(right);
  if (leftWidth + rightWidth + 1 <= width) {
    const gap = width - leftWidth - rightWidth;
    return line(...left, span(' '.repeat(gap), 'muted'), ...right);
  }
  if (width - rightWidth - 1 >= 6) {
    const clipped = clipStyledLine(line(...left), width - rightWidth - 1);
    const used = spansWidth(clipped.spans);
    const gap = Math.max(1, width - used - rightWidth);
    return clipStyledLine(line(...clipped.spans, span(' '.repeat(gap), 'muted'), ...right), width);
  }
  return clipStyledLine(line(...left, ...right), width);
}

/** Fill a styled line to an exact cell width with a semantic background. */
export function fillLineBackground(
  value: StyledLine,
  width: number,
  background: ColorRole,
): StyledLine {
  const safeWidth = Math.max(1, width);
  const clipped = clipStyledLine(value, safeWidth);
  const spans = clipped.spans.map((item) => (
    item.background ? item : { ...item, background }
  ));
  const used = spansWidth(spans);
  if (used < safeWidth) {
    spans.push(span(' '.repeat(safeWidth - used), 'foreground', false, background));
  }
  return { spans };
}

/** Prefix a light timeline rail while preserving content width and styling. */
export function prefixTimelineRail(
  value: StyledLine,
  width: number,
  options: {
    railColor?: ColorRole;
    contentBackground?: ColorRole;
    railBackground?: ColorRole;
  } = {},
): StyledLine {
  const safeWidth = Math.max(1, width);
  if (safeWidth === 1) {
    return {
      spans: [span(SYMBOLS.verticalRule, options.railColor ?? 'border', false, options.railBackground)],
    };
  }
  const railColor = options.railColor ?? 'border';
  const contentBackground = options.contentBackground;
  const contentWidth = safeWidth - 2;
  const content = clipStyledLine(value, contentWidth);
  const spans: StyledSpan[] = [
    span(SYMBOLS.verticalRule, railColor, false, options.railBackground),
    span(' ', railColor, false, contentBackground ?? options.railBackground),
  ];
  for (const item of content.spans) {
    spans.push(contentBackground && !item.background ? { ...item, background: contentBackground } : item);
  }
  const used = spansWidth(spans);
  if (used < safeWidth) {
    spans.push(span(
      ' '.repeat(safeWidth - used),
      'foreground',
      false,
      contentBackground ?? options.railBackground,
    ));
  }
  return { spans };
}

/** Fill a panel column with surface background and fixed height. */
export function padSurfacePanel(
  lines: StyledLine[],
  width: number,
  height: number | null,
): StyledLine[] {
  const safeWidth = Math.max(1, width);
  const target = height !== null ? Math.max(1, height) : lines.length;
  const onSurface = (item: StyledSpan): StyledSpan => (
    item.background ? item : { ...item, background: 'surface' }
  );
  const result: StyledLine[] = [];
  for (let index = 0; index < Math.min(lines.length, target); index += 1) {
    const value = lines[index]!;
    const clipped = clipStyledLine(value, safeWidth);
    const spans = clipped.spans.map(onSurface);
    const used = spansWidth(spans);
    if (used < safeWidth) {
      spans.push(span(' '.repeat(safeWidth - used), 'foreground', false, 'surface'));
    }
    result.push({ spans });
  }
  while (result.length < target) {
    result.push(line(span(' '.repeat(safeWidth), 'foreground', false, 'surface')));
  }
  return result;
}

export function indentLine(value: StyledLine, columns: number): StyledLine {
  return { spans: [span(' '.repeat(Math.max(0, columns))), ...value.spans] };
}

export function sidebarTitle(label: string, extra?: string): StyledLine {
  const spans: StyledSpan[] = [span(label, 'muted', true)];
  if (extra) {
    spans.push(span(` · ${extra}`, 'muted'));
  }
  return { spans };
}
