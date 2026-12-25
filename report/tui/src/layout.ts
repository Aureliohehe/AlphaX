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
