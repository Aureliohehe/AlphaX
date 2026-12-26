/**
 * AlphaX Quiet Quant symbol vocabulary.
 *
 * Rules: no emoji, no ASCII art, no decorative boxes. Symbols carry status or
 * affordance meaning only and must be paired with a text label when the meaning
 * is not obvious. Every glyph here is width-1 in a monospace terminal.
 */
export const SYMBOLS = {
  brand: '◈',
  brandDetail: '◆',
  agent: 'α',
  result: '◇',
  prompt: '❯',
  separator: '·',
  selected: '›',
  bullet: '•',
  completed: '✓',
  running: '◉',
  pending: '○',
  failed: '✕',
  cancelled: '⊘',
  collapsed: '▸',
  expanded: '▾',
  arrow: '→',
  verticalRule: '│',
  horizontalRule: '─',
  ellipsis: '…',
  barFull: '█',
  barEmpty: '░',
  barPartial: '▒',
  brailleEmpty: '⣀',
  sparkline: '▁▂▃▄▅▆▇█',
  dot: '●',
  smallDot: '·',
} as const;

export type SymbolName = keyof typeof SYMBOLS;

/** Original AlphaX terminal emblem: a chamfered discovery aperture. */
export const BRAND_LOGO_LINES = [
  '   ▄███▄   ',
  ' ▄█▀   ▀█▄ ',
  '██   ◈   ██',
  ' ▀█▄   ▄█▀ ',
  '   ▀███▀   ',
] as const;

/** Narrow-terminal compact emblem using the same geometric silhouette. */
export const BRAND_LOGO_COMPACT_LINES = [
  ' ▄███▄ ',
  '██ ◈ ██',
  ' ▀███▀ ',
] as const;

export const BRAND_TAGLINE = 'A workspace for quantitative discovery.';

/** Width-1, low-distraction pulse frames for active Agent indicators. */
export const RUNNING_FRAMES = ['◉', '◎', '●', '◎'] as const;
