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
