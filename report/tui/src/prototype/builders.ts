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
  padSurfacePanel,
  span,
  spansWidth,
  twoSided,
  type ColorRole,
  type StyledLine,
  type StyledSpan,
} from '../components/quant/lines.js';
import { buildHeaderTextLines, type HeaderOptions } from '../components/header-lines.js';
import { renderMarkdownLines, wrapStyledRuns } from '../markdown.js';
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

export { buildHeaderTextLines, type HeaderOptions };
export { padSurfacePanel };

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
    line(span('TOOLS', 'heading', true), span('  Ctrl+O expand', 'secondary')),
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
      span(alignCell(tool.name, nameWidth, 'left'), tool.status === 'pending' ? 'muted' : 'strong', tool.status === 'running'),
      span(`  ${meta}`, tool.status === 'failed' ? 'error' : 'secondary'),
    ), width));
    if (expanded) {
      const argLines = wrapDisplay(`args  ${tool.arguments}`, Math.max(8, width - 4));
      for (const argLine of argLines) {
        lines.push(clipStyledLine(line(span(`    ${argLine}`, 'secondary')), width));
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
  lines.push(line(span('YOU', 'secondary', true), span(' · 14:32', 'muted')));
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
        : 'secondary';
  lines.push(clipStyledLine(line(
    span(SYMBOLS.agent, 'accent', true),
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
    lines.push(line(span('  可调整范围后重试；按 /run 重新运行演示。', 'secondary')));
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
      const backtestLines = buildBacktestSummaryLines(DEMO_BACKTEST, leftWidth, { expanded: expandedDetails });
      const equityLines = buildEquityCurveLines(DEMO_EQUITY, {
        width: rightWidth,
        height: 6,
        simulated: true,
        xLabels: ['2019-01', '2025-06'],
      });
      lines.push(...buildSideBySideColumns(backtestLines, equityLines, leftWidth, rightWidth, gap));
    } else {
      lines.push(...buildBacktestSummaryLines(DEMO_BACKTEST, width, { expanded: expandedDetails }));
      lines.push({ spans: [] });
      lines.push(...buildEquityCurveLines(DEMO_EQUITY, {
        width,
        height: 6,
        simulated: true,
        xLabels: ['2019-01', '2025-06'],
      }));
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

function sectionHeading(title: string, extra?: string): StyledLine {
  const spans = [span(title, 'heading', true)];
  if (extra) spans.push(span(`  ${extra}`, 'secondary'));
  return line(...spans);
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

  const titleLeft: StyledSpan[] = [span('INSPECTOR', 'heading', true)];
  if (standalone) titleLeft.push(span('  Standalone', 'secondary'));
  else if (focus === 'inspector') titleLeft.push(span('  Focus', 'accent'));
  sections.push([trim(twoSided(
    titleLeft,
    [span('Ctrl+B', 'muted')],
    width,
  ))]);

  const agents = buildDemoAgents(step, scenario, runStatus);
  const agentBody: StyledLine[] = [];
  if (agents.length === 0) {
    agentBody.push(line(span('等待研究任务', 'secondary')));
  } else {
    const nameWidth = Math.max(...agents.map((agent) => displayWidth(agent.name)), 8);
    for (const agent of agents) {
      const statusRole = agentStatusRole(agent.status);
      const meta = agent.status === 'pending'
        ? '等待调度'
        : `${agent.summary ?? ''}${agent.elapsedLabel ? ` · ${agent.elapsedLabel}` : ''}`;
      agentBody.push(trim(line(
        span(`${agentStatusGlyph(agent.status)} `, statusRole, agent.status === 'running'),
        span(alignCell(agent.name, nameWidth, 'left'), agent.status === 'pending' ? 'muted' : 'strong', agent.status === 'running'),
        span(` ${truncateDisplay(meta, Math.max(4, width - nameWidth - 3))}`, 'secondary'),
      )));
    }
  }
  const completedAgents = agents.filter((agent) => agent.status === 'completed').length;
  sections.push([sectionHeading('AGENTS', `${completedAgents}/${Math.max(agents.length, 1)}`), ...agentBody.map(trim)]);

  const plan: PlanTask[] = buildDemoPlan(step, scenario, runStatus);
  const pct = Math.round(demoProgress(step, scenario, runStatus) * 100);
  const statusLabel = runStatus === 'running'
    ? 'Running'
    : runStatus === 'completed'
      ? 'Done'
      : runStatus === 'failed'
        ? 'Stopped'
        : runStatus === 'cancelled'
          ? 'Cancelled'
          : 'Idle';
  const activeTask = plan.find((task) => task.status === 'running' || task.status === 'failed' || task.status === 'cancelled')
    ?? [...plan].reverse().find((task) => task.status === 'completed');
  const filled = Math.round((pct / 100) * 10);
  const progressBody: StyledLine[] = [
    trim(line(
      span('█'.repeat(filled), 'accent'),
      span('░'.repeat(Math.max(0, 10 - filled)), 'border'),
      span(`  ${pct}%`, 'strong', true),
      span(` · ${statusLabel}`, 'secondary'),
    )),
  ];
  if (scenario === 'normal' || plan.length > 0) {
    const stageText = activeTask ? activeTask.label : '等待开始';
    progressBody.push(trim(line(
      span('Stage ', 'secondary'),
      span(truncateDisplay(stageText, Math.max(4, width - 7)), 'foreground'),
    )));
  }
  sections.push([sectionHeading('PROGRESS', DEMO_CURRENT_EXPERIMENT.id), ...progressBody]);

  const tokens = demoTokenUsage(step);
  const usedLabel = `${(tokens.used / 1000).toFixed(1)}k / ${tokens.limit / 1000}k`;
  const tokenPct = Math.round(tokens.fraction * 100);
  const tokenFilled = Math.round(tokens.fraction * 10);
  const ctxLine = line(
    span(usedLabel, 'strong'),
    span('  ', 'muted'),
    span('█'.repeat(tokenFilled), 'accent'),
    span('░'.repeat(Math.max(0, 10 - tokenFilled)), 'border'),
    span(`  ${tokenPct}%`, 'secondary'),
  );
  sections.push([sectionHeading('CONTEXT'), trim(ctxLine)]);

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
  const runBody: StyledLine[] = [
    trim(line(span(`${DEMO_MODEL}`, 'strong'), span(' · ', 'muted'), span(mode, 'accent'))),
    trim(line(span(`branch main · ${elapsed}`, 'secondary'))),
    trim(line(span('SIMULATED · 演示数据', 'warning'))),
  ];
  sections.push([sectionHeading('RUN'), ...runBody]);

  const result: StyledLine[] = [];
  const joinWithBlanks = (withBlanks: boolean): StyledLine[] => {
    const output: StyledLine[] = [];
    sections.forEach((section, index) => {
      output.push(...section);
      if (withBlanks && index < sections.length - 1) output.push({ spans: [] });
    });
    return output;
  };
  const spacious = joinWithBlanks(true);
  const compact = joinWithBlanks(false);
  const footer: StyledLine = line(span(
    standalone
      ? 'Ctrl+B Back · ↑↓ Select · Enter Preview'
      : '↑↓ Select · Enter Preview',
    'secondary',
  ));
  const bodyBudget = standalone ? Math.max(1, height - 1) : Math.max(1, height);
  const body = (spacious.length <= bodyBudget ? spacious : compact).slice(0, bodyBudget);
  result.push(...body);
  if (standalone) result.push(footer);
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
  const focused = focus === 'composer';
  const lines: StyledLine[] = [
    line(span(SYMBOLS.horizontalRule.repeat(Math.max(0, width)), focused && !overlayOpen ? 'accent' : 'border')),
  ];

  const maxVisible = 5;
  const safeIndex = suggestions.length > 0
    ? Math.min(Math.max(0, suggestionIndex), suggestions.length - 1)
    : 0;
  const windowStart = Math.max(0, Math.min(safeIndex - 2, Math.max(0, suggestions.length - maxVisible)));
  const visibleSuggestions = suggestions.slice(windowStart, windowStart + maxVisible);
  if (visibleSuggestions.length > 0 && !overlayOpen) {
    const labelWidth = Math.min(22, Math.max(...visibleSuggestions.map((item) => displayWidth(item.label))));
    visibleSuggestions.forEach((item, index) => {
      const selected = windowStart + index === safeIndex;
      const label = alignCell(item.label, labelWidth, 'left');
      const desc = truncateDisplay(`  ${item.description}`, Math.max(4, width - labelWidth - 2));
      if (selected) {
        const contentWidth = 4 + labelWidth + displayWidth(desc);
        const padding = ' '.repeat(Math.max(0, width - contentWidth));
        lines.push(clipStyledLine(line(
          span('    ', 'secondary', false, 'surface'),
          span(`${SYMBOLS.selected} `, 'accent', true, 'surface'),
          span(label, 'accent', true, 'surface'),
          span(desc, 'secondary', false, 'surface'),
          span(padding, 'secondary', false, 'surface'),
        ), width));
      } else {
        lines.push(clipStyledLine(line(
          span('    ', 'muted'),
          span(label, 'foreground'),
          span(desc, 'secondary'),
        ), width));
      }
    });
  }

  const draftLines = input.split('\n').slice(-6);
  const promptRole: ColorRole = focused ? 'accent' : 'muted';
  const band = (spans: StyledSpan[]): StyledLine => {
    const used = spansWidth(spans);
    return line(
      ...spans,
      span(' '.repeat(Math.max(0, width - used)), 'foreground', false, 'surface'),
    );
  };
  draftLines.forEach((text, index) => {
    const first = index === 0 && input.split('\n').length <= 6;
    const prefix = first ? ` ${SYMBOLS.prompt} ` : '   ';
    if (input === '') {
      const placeholder = width >= 52
        ? '描述研究问题，或按 Enter 运行演示研究…'
        : width >= 34
          ? '输入研究问题，Enter 演示'
          : '输入研究问题';
      lines.push(band([
        span(prefix, promptRole, focused, 'surface'),
        span(truncateDisplay(placeholder, Math.max(4, width - 3)), 'secondary', false, 'surface'),
      ]));
    } else {
      lines.push(band([
        span(prefix, promptRole, focused, 'surface'),
        span(truncateDisplay(text, Math.max(4, width - 3)), 'strong', false, 'surface'),
      ]));
    }
  });

  let hint: StyledSpan[];
  if (notice) {
    hint = [span(truncateDisplay(notice, width - 2), 'accent')];
  } else if (overlayOpen) {
    hint = [span('Esc 关闭浮层 · ↑↓ 选择', 'secondary')];
  } else if (runStatus === 'running') {
    hint = [span(`${SYMBOLS.running} 模拟研究运行中 · Ctrl+C 取消 · Ctrl+O 详情 · Ctrl+B Inspector`, 'secondary')];
  } else if (suggestions.length > 0) {
    hint = [span('↑↓ 选择 · Tab 补全 · Enter 执行/确认 · Esc 关闭', 'secondary')];
  } else if (exitArmed) {
    hint = [span('再按一次 Ctrl+C 退出', 'warning')];
  } else if (scenario === 'failure' && runStatus === 'failed') {
    hint = [span('研究中断：/run 重试 · /history 对比实验 · ? 帮助', 'secondary')];
  } else if (focus === 'transcript') {
    hint = [span('↑↓ 选择因子 · s 切换排序 · Enter 展开 · PgUp/PgDn 滚动 · Tab 切换焦点', 'secondary')];
  } else if (focus === 'inspector') {
    hint = [span('↑↓ 选择产物 · Enter 预览 · Tab 切换焦点', 'secondary')];
  } else if (runStatus === 'completed') {
    hint = [span('/ 命令 · @ 产物 · Ctrl+R 历史 · Ctrl+B Inspector · ? 帮助', 'secondary')];
  } else {
    const text = width >= 70
      ? '/ 命令 · @ 产物 · Tab 切换焦点 · Enter 发送 · Shift+Enter 换行 · ? 帮助'
      : width >= 46
        ? '/ 命令 · @ 产物 · Tab 焦点 · Enter 发送 · ? 帮助'
        : '/ 命令 · Tab 焦点 · ? 帮助';
    hint = [span(text, 'secondary')];
  }
  lines.push(clipStyledLine(line(span(' ', 'muted'), ...hint), width));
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
    span(DEMO_MODEL, 'strong'),
    span(' · ', 'muted'),
    span(mode, 'secondary'),
    span(' · ', 'muted'),
    span(stateLabel, runStatus === 'failed' ? 'error' : runStatus === 'running' ? 'accent' : 'secondary'),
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
      span('EXPERIMENT HISTORY', 'heading', true),
      span('  ', 'muted'),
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
  lines.push(line(span('↑↓ Select · Ctrl+O Expand · Enter Details · Esc Close', 'secondary')));
  return lines;
}

export function buildHelpOverlayLines(width: number): StyledLine[] {
  const lines: StyledLine[] = [
    line(span('KEYBOARD & COMMANDS', 'heading', true), span('  Quiet Quant', 'secondary')),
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
    line(span('WRITE APPROVAL', 'heading', true), span('  SIMULATED', 'warning')),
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
