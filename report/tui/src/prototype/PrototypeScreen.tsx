import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Box, Text, useApp, useInput, useWindowSize } from 'ink';
import {
  DEFAULT_RATIO,
  canSplit as canSplitColumns,
  resolveInspectorSplit,
  TOO_SMALL_COLUMNS,
} from '../layout.js';
import { SYMBOLS } from '../symbols.js';
import type { Theme } from '../theme.js';
import {
  LinesView,
  type StyledLine,
} from '../components/quant/lines.js';
import {
  FACTOR_SORTS,
  FACTOR_SORT_LABELS,
  sortFactors,
} from '../components/quant/FactorTable.js';
import type { FactorSortKey } from '../components/quant/types.js';
import {
  DEMO_ARTIFACTS,
  DEMO_CURRENT_EXPERIMENT,
  DEMO_EXPERIMENTS,
  DEMO_FACTORS,
  DEMO_PROMPT,
  DEMO_SCOPE,
  DEMO_WORKSPACE,
  DEMO_STEPS,
  DEMO_TICK_MS,
  FAILURE_STEPS,
  type DemoScenario,
  type ModeName,
  type RunStatus,
} from './demoData.js';
import {
  applyArtifactMention,
  buildArtifactOverlayLines,
  buildComposerLines,
  buildHeaderTextLines,
  buildHelpOverlayLines,
  buildHistoryOverlayLines,
  buildInspectorLines,
  buildPermissionOverlayLines,
  buildStatusBarLines,
  buildTranscriptLines,
  padSurfacePanel,
  suggestionsFor,
  type Suggestion,
} from './builders.js';

export interface PrototypeScreenProps {
  columns?: number;
  rows?: number;
  theme: Theme;
}

type FocusPane = 'composer' | 'transcript' | 'inspector';
type OverlayKind = 'help' | 'history' | 'artifact' | 'permission' | null;

function fitOverlayLines(lines: StyledLine[], max: number | null): StyledLine[] {
  if (max === null || lines.length <= max) return lines;
  if (max <= 1) return lines.slice(0, Math.max(1, max));
  return [...lines.slice(0, max - 1), lines[lines.length - 1]!];
}

export function PrototypeScreen({ columns: columnsProp, rows: rowsProp, theme }: PrototypeScreenProps) {
  const app = useApp();
  const windowSize = useWindowSize();
  const columns = columnsProp ?? windowSize.columns ?? 100;
  const terminalRows = rowsProp ?? windowSize.rows ?? null;

  const [input, setInput] = useState('');
  const [prompt, setPrompt] = useState(DEMO_PROMPT);
  const [scenario, setScenario] = useState<DemoScenario>('normal');
  const [runStatus, setRunStatus] = useState<RunStatus>('idle');
  const [step, setStep] = useState(0);
  const [hasRun, setHasRun] = useState(false);
  const [mode, setMode] = useState<ModeName>('Research');
  const [focus, setFocus] = useState<FocusPane>('composer');
  const [inspectorOpen, setInspectorOpen] = useState(true);
  const [narrowInspector, setNarrowInspector] = useState(false);
  const [expandedDetails, setExpandedDetails] = useState(false);
  const [selectedFactor, setSelectedFactor] = useState(0);
  const [sortBy, setSortBy] = useState<FactorSortKey>('rankIc');
  const [expandedFactor, setExpandedFactor] = useState<string | null>(null);
  const [selectedArtifact, setSelectedArtifact] = useState(0);
  const [suggestionIndex, setSuggestionIndex] = useState(0);
  const [dismissedSuggestions, setDismissedSuggestions] = useState(false);
  const [history, setHistory] = useState<string[]>([]);
  const [historyCursor, setHistoryCursor] = useState<number | null>(null);
  const [overlay, setOverlay] = useState<OverlayKind>(null);
  const [historySelected, setHistorySelected] = useState(0);
  const [artifactOverlayIndex, setArtifactOverlayIndex] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [exitArmed, setExitArmed] = useState(false);
  const spinnerFrame = runStatus === 'running' ? step : 0;
  const [scrollOffset, setScrollOffset] = useState(0);
  const [followTail, setFollowTail] = useState(true);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const resultRevealedRef = useRef(false);

  useEffect(() => {
    return () => {
      if (noticeTimer.current) clearTimeout(noticeTimer.current);
    };
  }, []);

  const flash = (message: string) => {
    setNotice(message);
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => setNotice(null), 1900);
  };

  // Timed simulation; cancellation stops the interval and keeps completed work.
  useEffect(() => {
    if (runStatus !== 'running') return undefined;
    const limit = scenario === 'failure' ? FAILURE_STEPS : DEMO_STEPS;
    const timer = setInterval(() => {
      setStep((current) => Math.min(limit, current + 1));
    }, DEMO_TICK_MS);
    return () => clearInterval(timer);
  }, [runStatus, scenario]);

  useEffect(() => {
    if (runStatus !== 'running') return;
    const limit = scenario === 'failure' ? FAILURE_STEPS : DEMO_STEPS;
    if (step >= limit) {
      setRunStatus(scenario === 'failure' ? 'failed' : 'completed');
    }
  }, [step, runStatus, scenario]);

  useEffect(() => {
    if (scenario !== 'normal' || !hasRun) return;
    if (step >= 15 && !resultRevealedRef.current) {
      resultRevealedRef.current = true;
      flash('◇ 研究结果已生成 · 查看风险与收益');
    }
  }, [step, scenario, hasRun]);

  const startRun = (nextScenario: DemoScenario, rawPrompt?: string) => {
    if (runStatus === 'running') {
      flash('正在运行；按 Ctrl+C 取消当前轮次');
      return;
    }
    const text = (rawPrompt ?? '').trim() || DEMO_PROMPT;
    setPrompt(text);
    setHistory((current) => {
      if (current[current.length - 1] === text) return current;
      return [...current, text];
    });
    setHistoryCursor(null);
    setScenario(nextScenario);
    resultRevealedRef.current = false;
    setStep(0);
    setHasRun(true);
    setRunStatus('running');
    setInput('');
    setDismissedSuggestions(false);
    setSuggestionIndex(0);
    setSelectedFactor(0);
    setExpandedFactor(null);
    setSelectedArtifact(0);
    setScrollOffset(0);
    setFollowTail(true);
    setFocus('composer');
    setExitArmed(false);
  };

  const cancelRun = () => {
    if (runStatus !== 'running') return;
    setRunStatus('cancelled');
    flash('已取消当前轮次，保留已完成结果');
  };

  const clearDemo = () => {
    setRunStatus('idle');
    resultRevealedRef.current = false;
    setStep(0);
    setHasRun(false);
    setInput('');
    setDismissedSuggestions(false);
    setSelectedFactor(0);
    setExpandedFactor(null);
    setSelectedArtifact(0);
    setNarrowInspector(false);
    setOverlay(null);
    setFollowTail(true);
    setScrollOffset(0);
    setFocus('composer');
    flash('已清空演示会话');
  };

  const toggleMode = () => {
    const next: ModeName = mode === 'Research' ? 'Review' : 'Research';
    setMode(next);
    flash(`研究模式：${next}`);
  };

  const updateInput = (next: string) => {
    setInput(next);
    setSuggestionIndex(0);
    setDismissedSuggestions(false);
    setHistoryCursor(null);
    setExitArmed(false);
  };

  const openHistory = () => {
    setHistorySelected(0);
    setOverlay('history');
  };

  const canSplit = canSplitColumns(columns);
  const split = canSplit && inspectorOpen ? resolveInspectorSplit(columns, DEFAULT_RATIO) : null;
  const wideInspectorVisible = Boolean(split);
  const narrowInspectorVisible = !canSplit && narrowInspector;
  const inspectorVisible = wideInspectorVisible || narrowInspectorVisible;
  const transcriptPaneWidth = split ? split.chat : columns;
  const transcriptInnerWidth = Math.max(8, transcriptPaneWidth - 2);
  const inspectorPaneWidth = narrowInspectorVisible ? columns : (split ? split.panel : 0);
  const inspectorInnerWidth = Math.max(8, inspectorPaneWidth - 2);
  const artifacts = scenario === 'normal' && step >= 16 ? DEMO_ARTIFACTS : [];
  const overlayOpen = overlay !== null;
  const rawSuggestions = useMemo(
    () => suggestionsFor(input, artifacts.length > 0, artifacts, overlayOpen),
    [input, artifacts.length, overlayOpen],
  );
  const suggestions: Suggestion[] = dismissedSuggestions ? [] : rawSuggestions;
  const safeSuggestionIndex = suggestions.length > 0
    ? Math.min(suggestionIndex, suggestions.length - 1)
    : 0;
  const sortedFactors = useMemo(() => sortFactors(DEMO_FACTORS, sortBy), [sortBy]);

  useEffect(() => {
    if (!inspectorVisible && focus === 'inspector') {
      setFocus('composer');
    }
  }, [inspectorVisible, focus]);

  const completeSuggestion = (suggestion: Suggestion) => {
    if (suggestion.kind === 'command') {
      updateInput(`${suggestion.value} `);
      return;
    }
    const artifact = DEMO_ARTIFACTS.find((item) => `@${item.name}` === suggestion.value);
    if (artifact) {
      const next = applyArtifactMention(input, artifact);
      updateInput(next);
    }
  };

  const executeCommand = (raw: string): boolean => {
    const command = raw.trim();
    if (!command.startsWith('/')) return false;
    if (command === '/run') {
      startRun('normal', DEMO_PROMPT);
      return true;
    }
    if (command === '/fail') {
      startRun('failure', DEMO_PROMPT);
      return true;
    }
    if (command === '/cancel') {
      setInput('');
      if (runStatus === 'running') cancelRun();
      else flash('当前没有运行中的任务');
      return true;
    }
    if (command === '/history') {
      setInput('');
      openHistory();
      return true;
    }
    if (command === '/artifacts') {
      setInput('');
      if (artifacts.length === 0) {
        flash('尚未生成研究产物');
        return true;
      }
      if (canSplit) {
        setInspectorOpen(true);
        setFocus('inspector');
      } else {
        setNarrowInspector(true);
        setFocus('inspector');
      }
      flash('已打开研究产物');
      return true;
    }
    if (command === '/mode') {
      setInput('');
      toggleMode();
      return true;
    }
    if (command === '/clear') {
      setInput('');
      clearDemo();
      return true;
    }
    if (command === '/help') {
      setInput('');
      setOverlay('help');
      return true;
    }
    if (command === '/permission') {
      setInput('');
      setOverlay('permission');
      return true;
    }
    if (command === '/quit') {
      setInput('');
      if (runStatus === 'running') {
        flash('正在运行；按 Ctrl+C 取消后再退出');
        return true;
      }
      app.exit();
      return true;
    }
    flash(`未知命令：${command}`);
    return true;
  };

  const cycleFocus = (reverse: boolean) => {
    const order: FocusPane[] = narrowInspectorVisible
      ? ['inspector', 'composer']
      : wideInspectorVisible
        ? ['composer', 'transcript', 'inspector']
        : ['composer', 'transcript'];
    const index = Math.max(0, order.indexOf(focus));
    const next = order[(index + (reverse ? -1 + order.length : 1)) % order.length]!;
    setFocus(next);
  };

  const scrollTranscript = (delta: number) => {
    if (visibleTranscriptLineCount === null) return;
    const maximum = Math.max(0, transcriptLineCount - visibleTranscriptLineCount);
    const current = followTail ? maximum : Math.min(scrollOffset, maximum);
    const next = Math.min(maximum, Math.max(0, current + delta));
    setScrollOffset(next);
    setFollowTail(next >= maximum);
  };

  // Derived line counts for scroll math are declared before use in handlers.
  let visibleTranscriptLineCount: number | null = null;
  let transcriptLineCount = 0;

  useInput((value, key) => {
    if (overlay) {
      if ((key.ctrl && value === 'c') || value === '\u0003') {
        setOverlay(null);
        return;
      }
      if (key.ctrl && value === 'o') {
        setExpandedDetails((current) => !current);
        flash(expandedDetails ? '已折叠执行详情' : '已展开执行详情');
        return;
      }
      if (key.escape) {
        setOverlay(null);
        return;
      }
      if (overlay === 'help') {
        if (value === '?' || key.return) setOverlay(null);
        return;
      }
      if (overlay === 'permission') {
        const lower = value.toLowerCase();
        if (lower === 'y') {
          setOverlay(null);
          flash('已允许写入工作区（演示）');
        } else if (lower === 'n') {
          setOverlay(null);
          flash('已拒绝写入（演示）');
        }
        return;
      }
      if (overlay === 'history') {
        if (key.upArrow || key.downArrow) {
          const count = DEMO_EXPERIMENTS.length;
          setHistorySelected((current) => (current + (key.downArrow ? 1 : -1) + count) % count);
          return;
        }
        if (key.return) {
          setExpandedDetails((current) => !current);
          flash(expandedDetails ? '已折叠 diff 字段' : '已展开 diff 字段');
        }
        return;
      }
      if (overlay === 'artifact') {
        if (key.upArrow || key.downArrow) {
          const count = DEMO_ARTIFACTS.length;
          setArtifactOverlayIndex((current) => (current + (key.downArrow ? 1 : -1) + count) % count);
          return;
        }
        if (key.return) setOverlay(null);
        return;
      }
      return;
    }

    if ((key.ctrl && value === 'c') || value === '\u0003') {
      if (runStatus === 'running') {
        cancelRun();
        return;
      }
      if (input.trim()) {
        updateInput('');
        flash('已清空草稿');
        return;
      }
      if (exitArmed) {
        app.exit();
        return;
      }
      setExitArmed(true);
      flash('再按一次 Ctrl+C 退出');
      return;
    }

    if (key.ctrl && value === 't') {
      toggleMode();
      return;
    }
    if (key.ctrl && value === 'b') {
      if (canSplit) {
        const next = !inspectorOpen;
        setInspectorOpen(next);
        if (!next && focus === 'inspector') setFocus('composer');
        flash(next ? 'Inspector 已展开' : 'Inspector 已折叠');
      } else {
        const next = !narrowInspector;
        setNarrowInspector(next);
        if (next) setFocus('inspector');
        else {
          if (focus === 'inspector') setFocus('composer');
          flash('Inspector 已关闭');
        }
      }
      return;
    }
    if (key.ctrl && value === 'r') {
      openHistory();
      return;
    }
    if (key.ctrl && value === 'o') {
      setExpandedDetails((current) => {
        const next = !current;
        flash(next ? '已展开执行详情' : '已折叠执行详情');
        return next;
      });
      return;
    }
    if (key.pageUp || key.pageDown) {
      const page = visibleTranscriptLineCount ? Math.max(4, Math.floor(visibleTranscriptLineCount / 2)) : 8;
      scrollTranscript(key.pageDown ? page : -page);
      return;
    }
    if (value === '?' && (focus !== 'composer' || input === '')) {
      setOverlay('help');
      return;
    }
    if (key.tab) {
      if (focus === 'composer' && suggestions.length > 0) {
        completeSuggestion(suggestions[safeSuggestionIndex]!);
        return;
      }
      cycleFocus(Boolean(key.shift));
      return;
    }

    if (focus === 'transcript') {
      if (key.escape) {
        setFocus('composer');
        return;
      }
      if (key.upArrow || key.downArrow) {
        if (sortedFactors.length > 0) {
          setSelectedFactor((current) => (current + (key.downArrow ? 1 : -1) + sortedFactors.length) % sortedFactors.length);
          setExpandedFactor(null);
        }
        return;
      }
      if (value === 's') {
        const index = FACTOR_SORTS.indexOf(sortBy);
        const next = FACTOR_SORTS[(index + 1) % FACTOR_SORTS.length]!;
        setSortBy(next);
        setSelectedFactor(0);
        setExpandedFactor(null);
        flash(`因子排序：${FACTOR_SORT_LABELS[next]}`);
        return;
      }
      if (key.return || value === ' ') {
        const row = sortedFactors[Math.min(selectedFactor, Math.max(0, sortedFactors.length - 1))];
        if (row) {
          setExpandedFactor((current) => {
            const next = current === row.id ? null : row.id;
            flash(next ? `已展开 ${row.name}` : '已折叠因子详情');
            return next;
          });
        }
        return;
      }
      return;
    }

    if (focus === 'inspector') {
      if (key.escape) {
        setFocus('composer');
        return;
      }
      if (key.upArrow || key.downArrow) {
        if (artifacts.length > 0) {
          setSelectedArtifact((current) => (current + (key.downArrow ? 1 : -1) + artifacts.length) % artifacts.length);
        }
        return;
      }
      if (key.return) {
        if (artifacts.length === 0) {
          flash('尚未生成研究产物');
          return;
        }
        setArtifactOverlayIndex(selectedArtifact);
        setOverlay('artifact');
        return;
      }
      return;
    }

    // Composer focus.
    if (suggestions.length > 0) {
      if (key.upArrow || key.downArrow) {
        setSuggestionIndex((current) => (current + (key.downArrow ? 1 : -1) + suggestions.length) % suggestions.length);
        return;
      }
      if (key.escape) {
        setDismissedSuggestions(true);
        return;
      }
      if (key.return && !key.shift) {
        const suggestion = suggestions[safeSuggestionIndex]!;
        if (suggestion.kind === 'command') {
          executeCommand(suggestion.value);
          return;
        }
        if (input.trim() !== suggestion.value) {
          completeSuggestion(suggestion);
          return;
        }
      }
    }

    if (key.escape) {
      if (input !== '') {
        updateInput('');
        return;
      }
      if (runStatus === 'running') {
        cancelRun();
        return;
      }
      return;
    }

    if (value === '\n' || (key.return && key.shift) || (key.ctrl && value === 'j')) {
      updateInput(`${input}\n`);
      return;
    }

    if (key.return) {
      if (runStatus === 'running') {
        flash('正在运行；按 Ctrl+C 取消当前轮次');
        return;
      }
      if (input.trim() === '') {
        if (!hasRun) startRun('normal', DEMO_PROMPT);
        else flash('输入研究问题，或 /run 重新运行演示');
        return;
      }
      if (input.startsWith('/')) {
        executeCommand(input);
        return;
      }
      startRun('normal', input);
      return;
    }

    if (key.backspace) {
      updateInput(input.slice(0, -1));
      return;
    }

    if (key.upArrow && (input === '' || historyCursor !== null) && history.length > 0) {
      const next = historyCursor === null ? history.length - 1 : Math.max(0, historyCursor - 1);
      setHistoryCursor(next);
      setInput(history[next] ?? '');
      setSuggestionIndex(0);
      setDismissedSuggestions(false);
      return;
    }
    if (key.downArrow && historyCursor !== null) {
      const next = historyCursor + 1;
      if (next >= history.length) {
        setHistoryCursor(null);
        setInput('');
      } else {
        setHistoryCursor(next);
        setInput(history[next] ?? '');
      }
      return;
    }

    if (!key.ctrl && !key.meta && value && value !== '\r' && value !== '\n') {
      updateInput(input + value);
    }
  });

  if (columns < TOO_SMALL_COLUMNS) {
    return (
      <Box width={columns} paddingX={1} flexDirection="column">
        <Text color={theme.colors.warning}>终端过小（至少 32 列）</Text>
      </Box>
    );
  }

  const noticeForComposer = notice;
  const composerBaseLines = buildComposerLines({
    width: Math.max(8, columns - 2),
    input,
    focus,
    runStatus,
    scenario,
    suggestions,
    suggestionIndex: safeSuggestionIndex,
    overlayOpen,
    notice: noticeForComposer,
    exitArmed,
  });
  const bodyHeight = terminalRows !== null && terminalRows > 0
    ? Math.max(3, terminalRows - 3 - composerBaseLines.length - 1)
    : null;

  const transcriptLines = buildTranscriptLines({
    width: transcriptInnerWidth,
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
    spinnerFrame,
  });
  transcriptLineCount = transcriptLines.length;
  visibleTranscriptLineCount = bodyHeight;
  const maxScroll = bodyHeight !== null ? Math.max(0, transcriptLines.length - bodyHeight) : 0;
  const effectiveScroll = bodyHeight !== null
    ? Math.min(followTail ? maxScroll : scrollOffset, maxScroll)
    : 0;
  const visibleTranscriptLines = bodyHeight !== null
    ? transcriptLines.slice(effectiveScroll, effectiveScroll + bodyHeight)
    : transcriptLines;
  const hiddenBelow = bodyHeight !== null
    ? Math.max(0, transcriptLines.length - effectiveScroll - visibleTranscriptLines.length)
    : 0;
  const scrollNotice = !followTail && hiddenBelow > 0
    ? `↓ 下方还有 ${hiddenBelow} 行 · PgDn 查看`
    : null;
  const composerNotice = notice ?? scrollNotice;
  const composerLines = composerNotice === noticeForComposer
    ? composerBaseLines
    : buildComposerLines({
      width: Math.max(8, columns - 2),
      input,
      focus,
      runStatus,
      scenario,
      suggestions,
      suggestionIndex: safeSuggestionIndex,
      overlayOpen,
      notice: composerNotice,
      exitArmed,
    });

  const inspectorLines = inspectorVisible
    ? padSurfacePanel(
      buildInspectorLines({
        width: inspectorInnerWidth,
        height: bodyHeight ?? 40,
        runStatus,
        scenario,
        step,
        mode,
        focus,
        selectedArtifact,
        standalone: narrowInspectorVisible,
        spinnerFrame,
      }),
      inspectorInnerWidth,
      bodyHeight,
    )
    : [];

  const headerLines = buildHeaderTextLines({
    width: Math.max(8, columns - 2),
    mode,
    workspace: DEMO_WORKSPACE,
    scope: DEMO_SCOPE,
  });
  const statusLines = buildStatusBarLines({
    width: Math.max(8, columns - 2),
    mode,
    runStatus,
  });

  // Ink Box width includes the 1-cell border on both sides and paddingX=2.
  const overlayBoxWidth = Math.min(Math.max(36, columns - 4), 92);
  const overlayInnerWidth = Math.max(20, overlayBoxWidth - 6);
  let overlayLines: StyledLine[] = [];
  if (overlay === 'help') {
    overlayLines = buildHelpOverlayLines(overlayInnerWidth);
  } else if (overlay === 'history') {
    overlayLines = buildHistoryOverlayLines({
      width: overlayInnerWidth,
      selectedIndex: historySelected,
      experiments: DEMO_EXPERIMENTS,
      current: DEMO_CURRENT_EXPERIMENT,
      expanded: expandedDetails,
    });
  } else if (overlay === 'artifact') {
    overlayLines = buildArtifactOverlayLines(DEMO_ARTIFACTS, artifactOverlayIndex, overlayInnerWidth);
  } else if (overlay === 'permission') {
    overlayLines = buildPermissionOverlayLines(overlayInnerWidth);
  }
  const visibleOverlayLines = fitOverlayLines(overlayLines, bodyHeight !== null ? bodyHeight - 2 : null);

  return (
    <Box
      flexDirection="column"
      width={columns}
      height={terminalRows !== null ? terminalRows : undefined}
      backgroundColor={theme.colors.background}
    >
      <Box flexDirection="column" width={columns}>
        <Box flexDirection="column" paddingX={1} width={columns}>
          <LinesView lines={headerLines} theme={theme} />
        </Box>
        <Text color={theme.colors.border}>{SYMBOLS.horizontalRule.repeat(columns)}</Text>
      </Box>

      {overlay ? (
        <Box
          width={columns}
          height={bodyHeight !== null ? bodyHeight : undefined}
          justifyContent="center"
          alignItems="center"
        >
          <Box
            flexDirection="column"
            width={overlayBoxWidth}
            borderStyle="single"
            borderColor={theme.colors.border}
            backgroundColor={theme.colors.surface}
            paddingX={2}
          >
            <LinesView lines={visibleOverlayLines} theme={theme} />
          </Box>
        </Box>
      ) : narrowInspectorVisible ? (
        <Box
          flexDirection="column"
          width={columns}
          height={bodyHeight !== null ? bodyHeight : undefined}
          paddingX={1}
          backgroundColor={theme.colors.surface}
        >
          <LinesView lines={inspectorLines} theme={theme} />
        </Box>
      ) : (
        <Box flexDirection="row" width={columns} height={bodyHeight !== null ? bodyHeight : undefined}>
          <Box
            flexDirection="column"
            width={transcriptPaneWidth}
            height={bodyHeight !== null ? bodyHeight : undefined}
            paddingX={1}
          >
            <LinesView lines={visibleTranscriptLines} theme={theme} />
          </Box>
          {split ? (
            <>
              <Box width={1} flexShrink={0} />
              <Box
                flexDirection="column"
                width={split.panel}
                height={bodyHeight !== null ? bodyHeight : undefined}
                paddingX={1}
                backgroundColor={theme.colors.surface}
              >
                <LinesView lines={inspectorLines} theme={theme} />
              </Box>
            </>
          ) : null}
        </Box>
      )}

      <Box flexDirection="column" width={columns} paddingX={1}>
        <LinesView lines={composerLines} theme={theme} />
      </Box>
      <Box flexDirection="column" width={columns} paddingX={1}>
        <LinesView lines={statusLines} theme={theme} />
      </Box>
    </Box>
  );
}
