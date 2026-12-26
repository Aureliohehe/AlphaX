/**
 * Pure layout geometry for the AlphaX research TUI.
 * Constants and the split/zoom model are adapted from dsh-TUI
 * (https://github.com/ccch1mneyyy/dsh-TUI, MIT License).
 */
export const CHAT_MIN_COLUMNS = 64;
export const PANEL_MIN_COLUMNS = 28;
export const DIVIDER_COLUMNS = 1;
export const DEFAULT_RATIO = 0.68;
export const ZOOM_TARGET_RATIO = 0.20;
export const RESIZE_STEP_COLUMNS = 4;
export const TOO_SMALL_COLUMNS = 32;
export const WIDE_MIN_COLUMNS = CHAT_MIN_COLUMNS + PANEL_MIN_COLUMNS + DIVIDER_COLUMNS;
export const COMPACT_MAX_COLUMNS = 79;
export const NARROW_MIN_COLUMNS = 40;
export const HEADER_ROWS = 3;
export const STATUS_ROWS = 1;
export const COMPOSER_MIN_ROWS = 2;
export const COMPOSER_MAX_ROWS = 8;
export const INSPECTOR_MIN_COLUMNS = PANEL_MIN_COLUMNS;
export const INSPECTOR_MAX_COLUMNS = 44;

export interface Split {
  chat: number;
  panel: number;
}

export type LayoutMode = 'too_small' | 'narrow' | 'wide';

export interface LayoutInfo {
  columns: number;
  mode: LayoutMode;
  compact: boolean;
  showSecondary: boolean;
  canSplit: boolean;
  tooSmall: boolean;
  split: Split | null;
}

export function canSplit(columns: number): boolean {
  return columns >= CHAT_MIN_COLUMNS + PANEL_MIN_COLUMNS + DIVIDER_COLUMNS;
}

export function ratioRange(columns: number): [number, number] {
  if (columns <= 0) {
    return [0, 1];
  }
  return [
    Math.min(1, CHAT_MIN_COLUMNS / columns),
    Math.max(0, (columns - PANEL_MIN_COLUMNS - DIVIDER_COLUMNS) / columns),
  ];
}

export function clampRatio(columns: number, ratio: number): number {
  const [low, high] = ratioRange(columns);
  return Math.min(Math.max(ratio, Math.min(low, high)), high);
}

export function resolveSplit(columns: number, ratio: number): Split {
  if (!canSplit(columns)) {
    throw new Error('Terminal is too narrow to split');
  }
  const chat = Math.min(
    Math.max(Math.floor(columns * ratio), CHAT_MIN_COLUMNS),
    columns - PANEL_MIN_COLUMNS - DIVIDER_COLUMNS,
  );
  return { chat, panel: columns - chat - DIVIDER_COLUMNS };
}

export function resolveInspectorSplit(columns: number, ratio: number = DEFAULT_RATIO): Split {
  const split = resolveSplit(columns, ratio);
  if (split.panel <= INSPECTOR_MAX_COLUMNS) {
    return split;
  }
  const panel = INSPECTOR_MAX_COLUMNS;
  return { chat: columns - panel - DIVIDER_COLUMNS, panel };
}

export function resolveZoom(columns: number): Split {
  return resolveSplit(columns, ZOOM_TARGET_RATIO);
}

export function resolveGeometry(
  columns: number,
  options: { panelOpen: boolean; zoom: boolean; ratio: number },
): Split | null {
  if (!options.panelOpen || !canSplit(columns)) {
    return null;
  }
  return options.zoom ? resolveZoom(columns) : resolveSplit(columns, options.ratio);
}

export function nudgeRatio(columns: number, ratio: number, deltaColumns: number): number {
  if (columns <= 0) {
    return ratio;
  }
  return clampRatio(columns, ratio + deltaColumns / columns);
}

export function modeFor(columns: number): LayoutMode {
  if (columns < TOO_SMALL_COLUMNS) {
    return 'too_small';
  }
  return canSplit(columns) ? 'wide' : 'narrow';
}

export function layoutInfo(
  columns: number,
  options: { panelOpen?: boolean; zoom?: boolean; ratio?: number } = {},
): LayoutInfo {
  const mode = modeFor(columns);
  return {
    columns,
    mode,
    compact: columns < 80,
    showSecondary: columns >= 56,
    canSplit: canSplit(columns),
    tooSmall: mode === 'too_small',
    split: resolveGeometry(columns, {
      panelOpen: options.panelOpen ?? false,
      zoom: options.zoom ?? false,
      ratio: options.ratio ?? DEFAULT_RATIO,
    }),
  };
}

const WIDE_PATTERN = /[\u1100-\u115F\u2E80-\u303E\u3041-\u33FF\u3400-\u4DBF\u4E00-\uA4CF\uAC00-\uD7A3\uF900-\uFAFF\uFE10-\uFE19\uFE30-\uFE6F\uFF00-\uFF60\uFFE0-\uFFE6\u{1F300}-\u{1FAFF}\u{20000}-\u{3FFFD}]/u;
const ZERO_WIDTH_PATTERN = /[\p{M}\p{Cf}]/u;
const CONTROL_PATTERN = /[\p{Cc}]/u;

export function displayWidth(text: string): number {
  let width = 0;
  for (const char of text) {
    if (CONTROL_PATTERN.test(char)) {
      continue;
    }
    if (ZERO_WIDTH_PATTERN.test(char)) {
      continue;
    }
    width += WIDE_PATTERN.test(char) ? 2 : 1;
  }
  return width;
}

export function truncateDisplay(text: string, width: number): string {
  if (width <= 0) {
    return '';
  }
  if (displayWidth(text) <= width) {
    return text;
  }
  const budget = Math.max(0, width - 1);
  let result = '';
  let used = 0;
  for (const char of text) {
    const charWidth = displayWidth(char);
    if (used + charWidth > budget) {
      break;
    }
    result += char;
    used += charWidth;
  }
  return `${result}…`;
}

/** Keep both ends of long paths/hashes while preserving one-cell ellipsis. */
export function truncateMiddle(text: string, width: number): string {
  if (width <= 0) {
    return '';
  }
  const total = displayWidth(text);
  if (total <= width) {
    return text;
  }
  if (width === 1) {
    return '…';
  }
  const budget = width - 1;
  const headBudget = Math.ceil(budget / 2);
  const tailBudget = budget - headBudget;
  let head = '';
  let used = 0;
  for (const char of text) {
    const charWidth = displayWidth(char);
    if (used + charWidth > headBudget) {
      break;
    }
    head += char;
    used += charWidth;
  }
  const chars = Array.from(text);
  let tail = '';
  used = 0;
  for (let index = chars.length - 1; index >= 0; index -= 1) {
    const char = chars[index]!;
    const charWidth = displayWidth(char);
    if (used + charWidth > tailBudget) {
      break;
    }
    tail = char + tail;
    used += charWidth;
  }
  return `${head}…${tail}`;
}

export type TextAlign = 'left' | 'right' | 'center';

/** Truncate if needed, then pad to an exact terminal-cell width. */
export function alignCell(text: string, width: number, align: TextAlign = 'left'): string {
  if (width <= 0) {
    return '';
  }
  const clipped = displayWidth(text) > width ? truncateDisplay(text, width) : text;
  const pad = Math.max(0, width - displayWidth(clipped));
  if (align === 'right') {
    return `${' '.repeat(pad)}${clipped}`;
  }
  if (align === 'center') {
    const left = Math.floor(pad / 2);
    return `${' '.repeat(left)}${clipped}${' '.repeat(pad - left)}`;
  }
  return `${clipped}${' '.repeat(pad)}`;
}

/**
 * Soft-wrap text to a terminal-cell width. Existing newlines are preserved and
 * CJK wide characters break cleanly. Used for transcript body copy.
 */
export function wrapDisplay(text: string, width: number): string[] {
  if (width <= 0) {
    return [''];
  }
  const closing = /^[，。、；：？！）】》」』”’%]+$/u;
  const lines: string[] = [];
  const avoidLeadingPunctuation = (paragraphLines: string[]): string[] => {
    for (let index = 1; index < paragraphLines.length; index += 1) {
      while (
        paragraphLines[index] !== undefined
        && paragraphLines[index - 1] !== undefined
        && closing.test(Array.from(paragraphLines[index]!)[0] ?? '')
        && Array.from(paragraphLines[index - 1]!).length > 1
      ) {
        const previousChars = Array.from(paragraphLines[index - 1]!);
        const moved = previousChars.pop()!;
        paragraphLines[index - 1] = previousChars.join('');
        paragraphLines[index] = moved + paragraphLines[index]!;
      }
    }
    return paragraphLines;
  };
  for (const paragraph of text.split('\n')) {
    if (paragraph === '') {
      lines.push('');
      continue;
    }
    // Keep Latin words/paths intact; CJK characters may break anywhere.
    const tokens = paragraph.match(/[A-Za-z0-9_./:%+\-]+|\s+|[\s\S]/gu) ?? [paragraph];
    const paragraphLines: string[] = [];
    let current = '';
    let used = 0;
    const push = () => {
      paragraphLines.push(current.replace(/\s+$/u, ''));
      current = '';
      used = 0;
    };
    const appendHard = (token: string) => {
      for (const char of token) {
        const charWidth = displayWidth(char);
        if (used + charWidth > width && current !== '') {
          push();
        }
        current += char;
        used += charWidth;
      }
    };
    for (const token of tokens) {
      const tokenWidth = displayWidth(token);
      if (tokenWidth <= width) {
        if (used + tokenWidth > width && current !== '') {
          push();
        }
        if (current === '' && /^\s+$/u.test(token)) {
          continue;
        }
        current += token;
        used += tokenWidth;
      } else {
        if (current !== '') push();
        appendHard(token);
      }
    }
    if (current !== '' || paragraph === '') {
      paragraphLines.push(current.replace(/\s+$/u, ''));
    }
    lines.push(...avoidLeadingPunctuation(paragraphLines));
  }
  return lines;
}

/** Join left/right chrome text to an exact terminal line width. */
export function fitTwoSides(left: string, right: string, width: number): string {
  if (width <= 0) {
    return '';
  }
  const rightWidth = displayWidth(right);
  if (rightWidth >= width) {
    return truncateDisplay(right, width);
  }
  const leftWidth = width - rightWidth - 1;
  if (leftWidth <= 0) {
    return `${' '.repeat(Math.max(0, width - rightWidth))}${right}`;
  }
  const leftCell = alignCell(left, leftWidth, 'left');
  return `${leftCell} ${right}`;
}
