import { displayWidth, truncateDisplay, truncateMiddle } from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import { span, twoSided, type ColorRole, type StyledLine, type StyledSpan } from './quant/lines.js';

export interface HeaderOptions {
  width: number;
  mode: string;
  workspace: string;
  scope: string;
  modeRole?: ColorRole;
}

export function buildHeaderTextLines(options: HeaderOptions): StyledLine[] {
  const { width, mode, workspace, scope, modeRole = 'accent' } = options;
  const compact = width < 68;
  const left1: StyledSpan[] = [
    span(SYMBOLS.brand, 'accent', true),
    span(' AlphaX', 'strong', true),
  ];
  if (!compact) {
    left1.push(span('  quantitative research', 'secondary'));
  }
  const right1 = [span(`${SYMBOLS.dot} `, modeRole, true), span(mode, modeRole)];
  const line1 = twoSided(left1, right1, width);
  const compactScope = scope.split('·')[0]!.trim();
  const scopeText = width < 64
    ? truncateDisplay(compactScope, Math.max(8, width - 8))
    : truncateDisplay(scope, Math.max(8, Math.floor(width * 0.55)));
  const right2 = [span(scopeText, 'secondary')];
  const maxLeft = Math.max(8, width - displayWidth(scopeText) - 1);
  let workspaceText = workspace;
  if (displayWidth(workspace) > maxLeft) {
    const base = workspace.split(/[\\/]/).filter(Boolean).at(-1) ?? workspace;
    workspaceText = truncateMiddle(`…/${base}`, maxLeft);
  }
  const line2 = twoSided([span(workspaceText, 'muted')], right2, width);
  return [line1, line2];
}
