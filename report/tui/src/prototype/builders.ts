import { progressBar } from '../charts.js';
import {
  buildAgentPipelineLines,
  agentStatusGlyph,
  agentStatusRole,
} from '../components/quant/AgentPipeline.js';
import { buildBacktestSummaryLines } from '../components/quant/BacktestSummary.js';
import { buildEquityCurveLines } from '../components/quant/EquityCurve.js';
import { buildExperimentDiffLines } from '../components/quant/ExperimentDiff.js';
import {
  artifactTypeLabel,
  buildArtifactListLines,
  buildArtifactPreviewLines,
} from '../components/quant/ResearchArtifact.js';
import {
  buildFactorTableLines,
  type FactorTableOptions,
} from '../components/quant/FactorTable.js';
import {
  clipStyledLine,
  line,
  span,
  type ColorRole,
  type StyledLine,
  type StyledSpan,
} from '../components/quant/lines.js';
import type {
  BacktestSummaryData,
  ExperimentRecord,
  FactorSortKey,
  PipelineAgent,
  ResearchArtifactData,
} from '../components/quant/types.js';
import {
  alignCell,
  displayWidth,
  fitTwoSides,
  truncateDisplay,
  truncateMiddle,
  wrapDisplay,
} from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import {
  DEMO_ARTIFACTS,
  DEMO_BACKTEST,
  DEMO_CURRENT_EXPERIMENT,
  DEMO_EQUITY,
  DEMO_FAILURE_REASON,
  DEMO_FACTORS,
  DEMO_MODEL,
  DEMO_PROMPT,
  type DemoScenario,
  type ModeName,
  type RunStatus,
  buildDemoAgents,
  buildDemoPlan,
  buildDemoTools,
  demoElapsedLabel,
  demoProgress,
  demoRunText,
  demoTokenUsage,
  type PlanTask,
  type ToolCallView,
} from './demoData.js';

export interface Suggestion {
  kind: 'command' | 'artifact';
  value: string;
  label: string;
  description: string;
}

export function spansWidth(spans: StyledSpan[]): number {
  return spans.reduce((total, item) => total + displayWidth(item.text), 0);
}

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

/** Wrap styled runs to a fixed width, preserving styles per run. */
export function wrapStyledRuns(runs: StyledSpan[], width: number): StyledLine[] {
  if (width <= 0) return [{ spans: [] }];
  const lines: StyledLine[] = [];
  let current: StyledSpan[] = [];
  let used = 0;
  const pushCurrent = () => {
    lines.push({ spans: current });
    current = [];
    used = 0;
  };
  for (const run of runs) {
    let buffer = '';
    const flush = () => {
      if (buffer) {
        current.push({ ...run, text: buffer });
        buffer = '';
      }
    };
    for (const char of run.text) {
      if (char === '\n') {
        flush();
        pushCurrent();
        continue;
      }
      const charWidth = displayWidth(char);
      if (used + charWidth > width && (current.length > 0 || buffer)) {
        flush();
        pushCurrent();
      }
      buffer += char;
      used += charWidth;
    }
    flush();
  }
  if (current.length > 0 || lines.length === 0) {
    lines.push({ spans: current });
  }
  return lines;
}

function parseInlineMarkdown(text: string): StyledSpan[] {
  const result: StyledSpan[] = [];
  const pattern = /\*\*(.+?)\*\*|`(.+?)`/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      result.push(span(text.slice(last, match.index), 'foreground'));
    }
    if (match[1] !== undefined) {
      result.push(span(match[1], 'foreground', true));
    } else if (match[2] !== undefined) {
      result.push(span(match[2], 'accent'));
    }
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    result.push(span(text.slice(last), 'foreground'));
  }
  return result.length > 0 ? result : [span(text, 'foreground')];
}

export function renderMarkdownLines(text: string, width: number): StyledLine[] {
  const lines: StyledLine[] = [];
  for (const rawLine of text.split('\n')) {
    if (rawLine.trim() === '') {
      lines.push({ spans: [] });
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(rawLine);
    if (heading) {
      const headingText = heading[2]!;
      const headingRuns = parseInlineMarkdown(headingText).map((item) => ({ ...item, bold: true }));
      lines.push(...wrapStyledRuns(headingRuns, width));
      continue;
    }
    if (rawLine.startsWith('- ')) {
      const body = rawLine.slice(2);
      const wrapped = wrapStyledRuns(parseInlineMarkdown(body), Math.max(4, width - 2));
      wrapped.forEach((item, index) => {
        lines.push({
          spans: [span(index === 0 ? `${SYMBOLS.bullet} ` : '  ', 'muted'), ...item.spans],
        });
      });
      continue;
    }
    lines.push(...wrapStyledRuns(parseInlineMarkdown(rawLine), width));
  }
  return lines;
}


/** Fill an inspector/panel column with surface background and fixed height. */
export function padSurfacePanel(
  lines: StyledLine[],
  width: number,
  height: number | null,
): StyledLine[] {
  const safeWidth = Math.max(1, width);
  const target = height !== null ? Math.max(1, height) : lines.length;
  const result: StyledLine[] = [];
  for (let index = 0; index < Math.min(lines.length, target); index += 1) {
    const value = lines[index]!;
    const used = spansWidth(value.spans);
    if (used >= safeWidth) {
      result.push(clipStyledLine(value, safeWidth));
      continue;
    }
    const padding = span(' '.repeat(safeWidth - used), undefined, false, 'surface');
    result.push({ spans: [...value.spans, padding] });
  }
  while (result.length < target) {
    result.push(line(span(' '.repeat(safeWidth), undefined, false, 'surface')));
  }
  return result;
}

export interface HeaderOptions {
  width: number;
  mode: ModeName;
  workspace: string;
  scope: string;
}

export function buildHeaderTextLines(options: HeaderOptions): StyledLine[] {
  const { width, mode, workspace, scope } = options;
  const compact = width < 62;
  const left1: StyledSpan[] = [
    span(SYMBOLS.brand, 'accent', true),
    span(' AlphaX', 'foreground', true),
  ];
  if (!compact) {
    left1.push(span('  quant research', 'muted'));
  }
  const right1 = [span(`${SYMBOLS.dot} `, 'accent'), span(mode, 'accent')];
  const line1 = twoSided(left1, right1, width);
  const scopeText = width < 52 ? 'CSI 300' : scope;
  const right2 = [span(scopeText, 'muted')];
  const maxLeft = Math.max(8, width - displayWidth(scopeText) - 1);
  const workspaceText = truncateMiddle(workspace, maxLeft);
  const line2 = twoSided([span(workspaceText, 'muted')], right2, width);
  return [line1, line2];
}

export interface TranscriptState {
  width: number;
  scenario: DemoScenario;
  runStatus: RunStatus;
  step: number;
  prompt: string;
  mode: ModeName;
  expandedDetails: boolean;
  focus: 'composer' | 'transcript' | 'inspector';
  selectedFactor: number;
  sortBy: FactorSortKey;
  expandedFactor: string | null;
  selectedArtifact: number;
  hasRun: boolean;
}

function buildToolLines(tools: ToolCallView[], width: number, expanded: boolean): StyledLine[] {
  if (tools.length === 0) return [];
  const lines: StyledLine[] = [
    line(span('TOOLS', 'muted', true), span(' · Ctrl+O 展开详情', 'muted')),
  ];
  const nameWidth = Math.max(...tools.map((tool) => displayWidth(tool.name)), 12);
  for (const tool of tools) {
    const role = agentStatusRole(tool.status);
    const meta = tool.status === 'failed'
      ? tool.summary
      : tool.elapsedLabel
        ? `${tool.summary} · ${tool.elapsedLabel}`
        : tool.summary;
    lines.push(clipStyledLine(line(
      span(`${agentStatusGlyph(tool.status)} `, role, tool.status === 'running'),
      span(alignCell(tool.name, nameWidth, 'left'), tool.status === 'pending' ? 'muted' : 'foreground', tool.status === 'running'),
      span(`  ${meta}`, tool.status === 'failed' ? 'error' : 'muted'),
    ), width));
    if (expanded) {
      const argLines = wrapDisplay(`args  ${tool.arguments}`, Math.max(8, width - 4));
      for (const argLine of argLines) {
        lines.push(clipStyledLine(line(span(`    ${argLine}`, 'muted')), width));
      }
      const outLines = wrapDisplay(`out   ${tool.output}`, Math.max(8, width - 4));
      for (const outLine of outLines) {
        lines.push(clipStyledLine(line(span(`    ${outLine}`, 'foreground')), width));
      }
    }
  }
  return lines;
}

export function buildSideBySideColumns(
  left: StyledLine[],
  right: StyledLine[],
  leftWidth: number,
  rightWidth: number,
  gap = 3,
): StyledLine[] {
  const rows = Math.max(left.length, right.length);
  const lines: StyledLine[] = [];
  for (let index = 0; index < rows; index += 1) {
    const leftLine = left[index] ?? { spans: [] };
    const rightLine = right[index] ?? { spans: [] };
    const leftClipped = clipStyledLine(leftLine, leftWidth);
    const leftUsed = spansWidth(leftClipped.spans);
    const padding = Math.max(0, leftWidth - leftUsed) + gap;
    lines.push(clipStyledLine(
      line(...leftClipped.spans, span(' '.repeat(padding), 'muted'), ...rightLine.spans),
      leftWidth + gap + rightWidth,
    ));
  }
  return lines;
}

export function buildTranscriptLines(state: TranscriptState): StyledLine[] {
  const {
    width,
    scenario,
    runStatus,
    step,
    prompt,
    mode,
    expandedDetails,
    focus,
    selectedFactor,
    sortBy,
    expandedFactor,
    selectedArtifact,
    hasRun,
  } = state;
  const lines: StyledLine[] = [];
  const idle = !hasRun && runStatus === 'idle';
  if (idle) {
    lines.push(line(
      span(SYMBOLS.brand, 'accent', true),
      span('  RESEARCH WORKSPACE', 'muted', true),
    ));
    lines.push({ spans: [] });
    lines.push(line(span('在下方输入研究问题，或直接按 Enter 运行模拟研究流程。', 'foreground')));
    for (const text of wrapDisplay(
      '演示流程覆盖多 Agent 协作、因子筛选、样本内外回测、收益曲线、研究产物与 Inspector。',
      width,
    )) {
      lines.push(line(span(text, 'muted')));
    }
    lines.push({ spans: [] });
    lines.push(line(
      span('SIMULATED ', 'warning', true),
      span('原型仅使用演示数据，不代表真实回测或投资结论。', 'muted'),
    ));
    lines.push({ spans: [] });
    lines.push(line(span('示例问题  ', 'muted'), span(DEMO_PROMPT, 'foreground')));
    lines.push({ spans: [] });
    lines.push(line(span('/ 命令 · @ 产物 · Ctrl+R 历史 · Ctrl+B Inspector · ? 帮助', 'muted')));
    return lines;
  }

  // User message
  lines.push(line(span('YOU', 'muted', true), span(' · 14:32', 'muted')));
  for (const text of wrapDisplay(prompt, width)) {
    lines.push(line(span(text, 'foreground')));
  }
  lines.push({ spans: [] });

  // Agent response (streaming, stable line wrapping)
  const agentStatus = runStatus === 'running'
    ? 'Researching'
    : runStatus === 'cancelled'
      ? 'Cancelled'
      : runStatus === 'failed'
        ? 'Stopped'
        : 'Research summary';
  const agentStatusRole: ColorRole = runStatus === 'running'
    ? 'accent'
    : runStatus === 'cancelled'
      ? 'warning'
      : runStatus === 'failed'
        ? 'error'
        : 'muted';
  lines.push(clipStyledLine(line(
    span(SYMBOLS.brand, 'accent', true),
    span(' Agent', 'accent', true),
    span(' · ', 'muted'),
    span(agentStatus, agentStatusRole),
  ), width));
  const streamed = demoRunText(step, scenario);
  lines.push(...renderMarkdownLines(streamed, width));
  if (scenario === 'failure' && step >= 6) {
    lines.push({ spans: [] });
    lines.push(line(span(`${SYMBOLS.failed} 研究中断`, 'error', true)));
    for (const text of wrapDisplay(DEMO_FAILURE_REASON, width - 2)) {
      lines.push(line(span(`  ${text}`, 'error')));
    }
    lines.push(line(span('  可调整范围后重试；按 /run 重新运行演示。', 'muted')));
  }
  if (runStatus === 'cancelled') {
    lines.push({ spans: [] });
    lines.push(line(span(`${SYMBOLS.cancelled} 当前轮次已取消，已完成的部分结果保留。`, 'warning')));
  }
  lines.push({ spans: [] });

  const agents: PipelineAgent[] = buildDemoAgents(step, scenario, runStatus);
  if (agents.length > 0) {
    lines.push(...buildAgentPipelineLines(agents, { width, expanded: expandedDetails }));
    lines.push({ spans: [] });
  }

  const tools = buildDemoTools(step, scenario, runStatus);
  if (tools.length > 0) {
    lines.push(...buildToolLines(tools, width, expandedDetails));
    lines.push({ spans: [] });
  }

  if (scenario === 'normal' && step >= 9) {
    const options: FactorTableOptions = {
      width,
      selectedIndex: selectedFactor,
      sortBy,
      expandedId: expandedFactor,
      ...(focus === 'transcript'
        ? { hint: '↑↓ 选择 · s 切换排序 · Enter 展开/折叠 · PgUp/PgDn 滚动' }
        : {}),
    };
    lines.push(...buildFactorTableLines(DEMO_FACTORS, options));
    lines.push({ spans: [] });
  }

  if (scenario === 'normal' && step >= 15) {
    const sideBySide = width >= 88;
    if (sideBySide) {
      const gap = 3;
      const leftWidth = Math.floor((width - gap) * 0.47);
      const rightWidth = width - leftWidth - gap;
      const backtestLines = buildBacktestSummaryLines(DEMO_BACKTEST, leftWidth);
      const equityLines = buildEquityCurveLines(DEMO_EQUITY, {
        width: rightWidth,
        height: 6,
        simulated: true,
      });
      lines.push(...buildSideBySideColumns(backtestLines, equityLines, leftWidth, rightWidth, gap));
    } else {
      lines.push(...buildBacktestSummaryLines(DEMO_BACKTEST, width));
      lines.push({ spans: [] });
      lines.push(...buildEquityCurveLines(DEMO_EQUITY, { width, height: 6, simulated: true }));
    }
    lines.push({ spans: [] });
  }

  if (scenario === 'normal' && step >= 16) {
    lines.push(...buildArtifactListLines(DEMO_ARTIFACTS, {
      width,
      selectedIndex: null,
      active: false,
      compact: width < 58,
      title: 'ARTIFACTS',
    }));
  }

  return lines;
}

export interface InspectorOptions {
  width: number;
  height: number;
  runStatus: RunStatus;
  scenario: DemoScenario;
  step: number;
  mode: ModeName;
  focus: 'composer' | 'transcript' | 'inspector';
  selectedArtifact: number;
  standalone?: boolean;
}

function sectionLines(title: string, body: StyledLine[][], width: number): StyledLine[] {
  const result: StyledLine[] = [line(span(title, 'muted', true))];
  body.forEach((part) => result.push(...part));
  return result;
}

export function buildInspectorLines(options: InspectorOptions): StyledLine[] {
  const {
    width,
    height,
    runStatus,
    scenario,
    step,
    mode,
    focus,
    selectedArtifact,
    standalone = false,
  } = options;
  const trim = (value: StyledLine): StyledLine => clipStyledLine(value, width);
  const sections: StyledLine[][] = [];
  const titleLine = line(
    span('INSPECTOR', 'muted', true),
    span(standalone ? ' · 独立视图' : '', 'muted'),
  );
  sections.push([titleLine]);

  const agents = buildDemoAgents(step, scenario, runStatus);
  const agentBody: StyledLine[][] = [];
  if (agents.length === 0) {
    agentBody.push([line(span('等待研究任务', 'muted'))]);
  } else {
    const nameWidth = Math.max(...agents.map((agent) => displayWidth(agent.name)), 8);
    for (const agent of agents) {
      const statusRole = agentStatusRole(agent.status);
      const meta = agent.status === 'pending'
        ? '等待调度'
        : `${agent.summary ?? ''}${agent.elapsedLabel ? ` · ${agent.elapsedLabel}` : ''}`;
      const lineWidth = 2 + Math.max(nameWidth, 8) + 1;
      agentBody.push([trim(line(
        span(`${agentStatusGlyph(agent.status)} `, statusRole, agent.status === 'running'),
        span(alignCell(agent.name, Math.max(nameWidth, 8), 'left'), agent.status === 'pending' ? 'muted' : 'foreground', agent.status === 'running'),
        span(` ${truncateDisplay(meta, Math.max(4, width - lineWidth))}`, 'muted'),
      ))]);
    }
  }
  sections.push(sectionLines('AGENTS', agentBody, width));

  const plan: PlanTask[] = buildDemoPlan(step, scenario, runStatus);
  const planBody: StyledLine[][] = [];
  if (plan.length === 0) {
    planBody.push([line(span('等待开始', 'muted'))]);
  } else {
    for (const task of plan) {
      const role = agentStatusRole(task.status);
      planBody.push([trim(line(
        span(`${agentStatusGlyph(task.status)} `, role, task.status === 'running'),
        span(truncateDisplay(task.label, Math.max(4, width - 2)), task.status === 'pending' ? 'muted' : 'foreground'),
      ))]);
    }
  }
  sections.push(sectionLines('PLAN', planBody, width));

  const pct = Math.round(demoProgress(step, scenario, runStatus) * 100);
  const expBody: StyledLine[][] = [
    [trim(twoSided(
      [span(`${DEMO_CURRENT_EXPERIMENT.id} `, focus === 'inspector' ? 'foreground' : 'foreground'), span('· 演示', 'muted')],
      [span(`${pct}%`, 'muted')],
      width,
    ))],
    [line(
      span(progressBar(pct / 100, 10), 'accent'),
      span(` ${runStatus === 'running' ? '运行中' : runStatus === 'completed' ? '已完成' : runStatus === 'failed' ? '已中断' : runStatus === 'cancelled' ? '已取消' : '待开始'}`, 'muted'),
    )],
  ];
  sections.push(sectionLines('EXPERIMENT', expBody, width));

  const tokens = demoTokenUsage(step);
  const usedLabel = `${(tokens.used / 1000).toFixed(1)}k / ${tokens.limit / 1000}k`;
  const tokenPct = Math.round(tokens.fraction * 100);
  const ctxLine = line(
    span(usedLabel, 'foreground'),
    span('  ', 'muted'),
    span(progressBar(tokens.fraction, 8), 'accent'),
    span(`  ${tokenPct}%`, 'muted'),
  );
  sections.push(sectionLines('CONTEXT', [[trim(ctxLine)]], width));

  const artifacts: ResearchArtifactData[] = scenario === 'normal' && step >= 16 ? DEMO_ARTIFACTS : [];
  const artifactLines = buildArtifactListLines(artifacts, {
    width,
    selectedIndex: selectedArtifact,
    active: focus === 'inspector' && artifacts.length > 0,
    compact: true,
    title: 'ARTIFACTS',
  });
  sections.push(artifactLines.map(trim));

  const elapsed = demoElapsedLabel(step, runStatus);
  const runBody: StyledLine[][] = [
    [trim(line(span(`${DEMO_MODEL}`, 'foreground'), span(' · ', 'muted'), span(mode, 'accent')))],
    [trim(line(span(`branch main · ${elapsed}`, 'muted')))],
    [trim(line(span('SIMULATED · 演示数据', 'warning')))],
  ];
  sections.push(sectionLines('RUN', runBody, width));

  const result: StyledLine[] = [];
  const joinWithBlanks = (withBlanks: boolean): StyledLine[] => {
    const output: StyledLine[] = [];
    sections.forEach((section, index) => {
      output.push(...section);
      if (withBlanks && index < sections.length - 1) {
        output.push({ spans: [] });
      }
    });
    return output;
  };
  const spacious = joinWithBlanks(true);
  const compact = joinWithBlanks(false);
  const footer: StyledLine = line(span(
    standalone
      ? `Ctrl+B 返回研究记录 · ↑↓ 选择产物 · Enter 预览`
      : `↑↓ 选择产物 · Enter 预览`,
    'muted',
  ));
  result.push(...(spacious.length + 1 <= height ? spacious : compact));
  if (standalone) {
    result.push(footer);
  }
  return result.slice(0, Math.max(1, height));
}

export interface ComposerState {
  width: number;
  input: string;
  focus: 'composer' | 'transcript' | 'inspector';
  runStatus: RunStatus;
  scenario: DemoScenario;
  suggestions: Suggestion[];
  suggestionIndex: number;
  overlayOpen: boolean;
  notice: string | null;
  exitArmed: boolean;
}

export function buildComposerLines(state: ComposerState): StyledLine[] {
  const {
    width,
    input,
    focus,
    runStatus,
    scenario,
    suggestions,
    suggestionIndex,
    overlayOpen,
    notice,
    exitArmed,
  } = state;
  const lines: StyledLine[] = [line(span(SYMBOLS.horizontalRule.repeat(Math.max(0, width)), 'border'))];

  const visibleSuggestions = suggestions.slice(0, 5);
  if (visibleSuggestions.length > 0 && !overlayOpen) {
    const labelWidth = Math.min(22, Math.max(...visibleSuggestions.map((item) => displayWidth(item.label))));
    visibleSuggestions.forEach((item, index) => {
      const selected = index === Math.min(suggestionIndex, visibleSuggestions.length - 1);
      const label = alignCell(item.label, labelWidth, 'left');
      lines.push(clipStyledLine(line(
        span(selected ? `${SYMBOLS.selected} ` : '  ', selected ? 'accent' : 'muted', selected),
        span(label, selected ? 'accent' : 'foreground', selected),
        span(`  ${item.description}`, 'muted'),
      ), width));
    });
  }

  const inputLines = input.split('\n');
  const displayedInput = inputLines.slice(-6);
  const promptColor: ColorRole = focus === 'composer' ? 'accent' : 'muted';
  displayedInput.forEach((text, index) => {
    const isFirst = index === 0 && inputLines.length <= 6;
    const prefix = isFirst ? `${SYMBOLS.prompt} ` : '  ';
    if (index === 0 && input === '') {
      lines.push(clipStyledLine(line(
        span(prefix, promptColor, focus === 'composer'),
        span('描述研究问题，或按 Enter 运行演示研究…', 'muted'),
      ), width));
    } else {
      lines.push(clipStyledLine(line(
        span(prefix, promptColor, focus === 'composer'),
        span(text, 'foreground'),
      ), width));
    }
  });

  let hint: StyledSpan[];
  let hintRole: ColorRole = 'muted';
  if (notice) {
    hint = [span(notice, 'accent')];
    hintRole = 'accent';
  } else if (overlayOpen) {
    hint = [span('Esc 关闭浮层 · ↑↓ 选择', 'muted')];
  } else if (runStatus === 'running') {
    hint = [span(`${SYMBOLS.running} 模拟研究运行中 · Ctrl+C 取消 · Ctrl+O 详情 · Ctrl+B Inspector`, 'muted')];
  } else if (suggestions.length > 0) {
    hint = [span('↑↓ 选择 · Tab 补全 · Enter 执行/确认 · Esc 关闭', 'muted')];
  } else if (exitArmed) {
    hint = [span('再按一次 Ctrl+C 退出', 'warning')];
    hintRole = 'warning';
  } else if (scenario === 'failure' && runStatus === 'failed') {
    hint = [span('研究中断：/run 重试 · /history 对比实验 · ? 帮助', 'muted')];
  } else if (focus === 'transcript') {
    hint = [span('↑↓ 选择因子 · s 切换排序 · Enter 展开 · PgUp/PgDn 滚动 · Tab 切换焦点', 'muted')];
  } else if (focus === 'inspector') {
    hint = [span('↑↓ 选择产物 · Enter 预览 · Tab 切换焦点', 'muted')];
  } else if (runStatus === 'completed') {
    hint = [span('/ 命令 · @ 产物 · Ctrl+R 历史 · Ctrl+B Inspector · ? 帮助', 'muted')];
  } else {
    hint = [span('/ 命令 · @ 产物 · Tab 切换焦点 · Enter 发送 · Shift+Enter 换行 · ? 帮助', 'muted')];
  }
  lines.push(clipStyledLine({ spans: hint }, width));
  void hintRole;
  return lines;
}

export interface StatusBarOptions {
  width: number;
  mode: ModeName;
  runStatus: RunStatus;
}

export function buildStatusBarLines(options: StatusBarOptions): StyledLine[] {
  const { width, mode, runStatus } = options;
  const stateLabel = runStatus === 'running'
    ? 'Running'
    : runStatus === 'cancelled'
      ? 'Cancelled'
      : runStatus === 'failed'
        ? 'Failed'
        : runStatus === 'completed'
          ? 'Done'
          : 'Idle';
  const left: StyledSpan[] = [
    span(DEMO_MODEL, 'foreground'),
    span(' · ', 'muted'),
    span(mode, 'muted'),
    span(' · ', 'muted'),
    span(stateLabel, runStatus === 'failed' ? 'error' : runStatus === 'running' ? 'accent' : 'muted'),
    span(' · ', 'muted'),
    span('SIMULATED', 'warning', true),
  ];
  const shortcuts = width >= 100
    ? 'Ctrl+B Inspector · Ctrl+R History · Ctrl+O Details · ? Help'
    : width >= 66
      ? 'Ctrl+B · Ctrl+R · Ctrl+O · ?'
      : '? 帮助';
  return [twoSided(left, [span(shortcuts, 'muted')], width)];
}

export interface HistoryOverlayOptions {
  width: number;
  selectedIndex: number;
  experiments: ExperimentRecord[];
  current: ExperimentRecord;
  expanded: boolean;
}

export function buildHistoryOverlayLines(options: HistoryOverlayOptions): StyledLine[] {
  const { width, selectedIndex, experiments, current, expanded } = options;
  const lines: StyledLine[] = [
    line(
      span('EXPERIMENT HISTORY', 'accent', true),
      span(' · ', 'muted'),
      span('SIMULATED', 'warning'),
    ),
    { spans: [] },
  ];
  const safe = Math.min(Math.max(0, selectedIndex), Math.max(0, experiments.length - 1));
  experiments.forEach((experiment, index) => {
    const selected = index === safe;
    const out = experiment.metrics.outOfSampleAnnualized;
    const sharpe = experiment.metrics.outOfSampleSharpe;
    const meta = `OOS ${out === null ? '—' : `${out > 0 ? '+' : ''}${(out * 100).toFixed(1)}%`} · Sharpe ${sharpe === null ? '—' : sharpe.toFixed(2)}`;
    lines.push(clipStyledLine(twoSided(
      [
        span(selected ? `${SYMBOLS.selected} ` : '  ', selected ? 'accent' : 'muted', selected),
        span(experiment.id, selected ? 'accent' : 'foreground', selected),
        span(`  ${experiment.label ?? ''}`, selected ? 'foreground' : 'muted'),
      ],
      [span(meta, 'muted')],
      width,
    ), width));
  });
  lines.push({ spans: [] });
  const base = experiments[safe] ?? current;
  lines.push(...buildExperimentDiffLines(base, current, { width, expanded, simulated: true }));
  lines.push({ spans: [] });
  lines.push(line(span('↑↓ 选择实验 · Ctrl+O 展开/收起字段 · Esc 关闭', 'muted')));
  return lines;
}

export function buildHelpOverlayLines(width: number): StyledLine[] {
  const lines: StyledLine[] = [
    line(span('KEYBOARD & COMMANDS', 'accent', true), span(' · Quiet Quant', 'muted')),
    { spans: [] },
  ];
  const rows: Array<[string, string]> = [
    ['Ctrl+B', '展开/折叠 Inspector（窄屏切换独立视图）'],
    ['Ctrl+R', '研究实验历史与 ExperimentDiff'],
    ['Ctrl+O', '展开/折叠执行详情（工具、Agent、diff）'],
    ['Ctrl+C', '取消运行 / 清空草稿 / 空输入双按退出'],
    ['Ctrl+T', '切换研究模式（Research / Review）'],
    ['Tab', '切换焦点：Composer → Transcript → Inspector'],
    ['↑ ↓', '选择因子、产物、补全项或历史输入'],
    ['Enter', '发送 / 确认 / 展开因子或产物预览'],
    ['Shift+Enter', 'Composer 内换行（Ctrl+J 同样可用）'],
    ['PgUp/PgDn', '滚动 Transcript，不强制跟随到底部'],
    ['s', 'Transcript 聚焦时切换因子排序'],
    ['/', '命令面板：/run /fail /cancel /history /artifacts /mode /clear /help /quit'],
    ['@', '引用研究产物（生成后可用）'],
    ['?', '打开/关闭帮助'],
    ['Esc', '关闭浮层 / 取消运行 / 返回 Composer'],
  ];
  const keyWidth = 13;
  for (const [key, description] of rows) {
    const wrapped = wrapDisplay(description, Math.max(10, width - keyWidth - 2));
    wrapped.forEach((part, index) => {
      lines.push(clipStyledLine(line(
        span(index === 0 ? alignCell(key, keyWidth, 'left') : ' '.repeat(keyWidth), 'accent', index === 0),
        span('  ', 'muted'),
        span(part, 'foreground'),
      ), width));
    });
  }
  lines.push({ spans: [] });
  lines.push(line(span('原型演示：所有研究数据均为 SIMULATED，不代表真实回测。', 'warning')));
  lines.push(line(span('Esc / ? / Enter 关闭', 'muted')));
  return lines;
}

export function buildArtifactOverlayLines(
  artifacts: ResearchArtifactData[],
  index: number,
  width: number,
): StyledLine[] {
  const safe = Math.min(Math.max(0, index), Math.max(0, artifacts.length - 1));
  const artifact = artifacts[safe];
  if (!artifact) {
    return [
      line(span('ARTIFACT PREVIEW', 'accent', true)),
      line(span('暂无研究产物', 'muted')),
      line(span('Esc 关闭', 'muted')),
    ];
  }
  const lines = buildArtifactPreviewLines(artifact, { width, simulated: true });
  lines.push({ spans: [] });
  lines.push(line(span(`↑↓ 切换产物 (${safe + 1}/${artifacts.length}) · Esc 关闭 · 只读预览`, 'muted')));
  return lines;
}

export function buildPermissionOverlayLines(width: number): StyledLine[] {
  const lines: StyledLine[] = [
    line(span('WRITE APPROVAL', 'warning', true), span(' · SIMULATED', 'warning')),
    { spans: [] },
    line(span('Agent 请求写入工作区产物：', 'foreground')),
    line(span('  artifacts/research_report.md', 'accent')),
    { spans: [] },
    line(span(truncateDisplay('该审批仅用于原型交互演示，不会写入真实文件。', width), 'muted')),
    { spans: [] },
    line(span('y', 'accent', true), span(' 允许写入    ', 'foreground'), span('n', 'accent', true), span(' 拒绝    ', 'foreground'), span('Esc', 'accent', true), span(' 取消', 'foreground')),
  ];
  return lines;
}

export function suggestionsFor(
  input: string,
  artifactsVisible: boolean,
  artifacts: ResearchArtifactData[],
  overlayOpen: boolean,
): Suggestion[] {
  if (overlayOpen) return [];
  const commands: Suggestion[] = [
    { kind: 'command', value: '/run', label: '/run', description: '启动模拟研究流程' },
    { kind: 'command', value: '/history', label: '/history', description: '查看研究实验历史与差异' },
    { kind: 'command', value: '/artifacts', label: '/artifacts', description: '聚焦研究产物列表' },
    { kind: 'command', value: '/mode', label: '/mode', description: '切换 Research / Review 模式' },
    { kind: 'command', value: '/fail', label: '/fail', description: '演示失败与重试状态' },
    { kind: 'command', value: '/cancel', label: '/cancel', description: '取消当前研究轮次' },
    { kind: 'command', value: '/clear', label: '/clear', description: '清空演示会话' },
    { kind: 'command', value: '/help', label: '/help', description: '快捷键与命令帮助' },
    { kind: 'command', value: '/permission', label: '/permission', description: '演示写入审批浮层' },
    { kind: 'command', value: '/quit', label: '/quit', description: '退出原型' },
  ];
  if (input.startsWith('/') && !input.includes(' ') && !input.includes('\n')) {
    const needle = input.toLowerCase();
    return commands.filter((item) => item.value.toLowerCase().startsWith(needle));
  }
  const mention = /(?:^|\s)@([\w.-]*)$/.exec(input);
  if (mention && artifactsVisible) {
    const needle = mention[1]!.toLowerCase();
    return artifacts
      .filter((artifact) => artifact.name.toLowerCase().includes(needle))
      .map((artifact) => ({
        kind: 'artifact' as const,
        value: `@${artifact.name}`,
        label: `${artifactTypeLabel(artifact.type)} ${artifact.name}`,
        description: artifact.summary ?? '研究产物',
      }));
  }
  return [];
}

export function applyArtifactMention(input: string, artifact: ResearchArtifactData): string {
  const replaced = input.replace(/(?:^|\s)@([\w.-]*)$/, (match) => {
    const leading = match.startsWith(' ') ? ' ' : '';
    return `${leading}@${artifact.name} `;
  });
  return replaced === input ? `${input}@${artifact.name} ` : replaced;
}

export function describeHistorySelection(experiment: ExperimentRecord): string {
  return `${experiment.id} · ${experiment.label ?? ''}`;
}
