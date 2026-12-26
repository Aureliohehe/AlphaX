import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Box, Text, useApp, useInput, useWindowSize } from 'ink';
import type { TuiController } from './controller.js';
import type {
  ExperimentComparison,
  ExperimentDetail,
  ExperimentSummary,
  ResearchPlan,
} from './bridge/protocol.js';
import { Header, Overlay } from './components/Chrome.js';
import {
  LinesView,
  clipStyledLine,
  line,
  span,
  type StyledLine,
} from './components/quant/lines.js';
import { HomeScreen } from './screens/HomeScreen.js';
import { WelcomeScreen } from './screens/WelcomeScreen.js';
import { SessionScreen } from './screens/SessionScreen.js';
import { NEW_SESSION_FIELDS, NewSessionScreen, type NewSessionMode } from './screens/NewSessionScreen.js';
import { HelpScreen } from './screens/HelpScreen.js';
import { PrototypeScreen } from './prototype/PrototypeScreen.js';
import { canSplit, truncateDisplay, truncateMiddle } from './layout.js';
import { loadPrefs, updatePref } from './prefs.js';
import { resolveTheme, type Theme } from './theme.js';
import { SYMBOLS } from './symbols.js';
import {
  branchLabel,
  evaluationCards,
  parseSlashCommand,
  projectTurns,
  sessionRows,
  type EvaluationCard,
  type SessionRow,
} from './view.js';
import { detectDefaultPreset, type SessionPreset } from './session/presets.js';
import { RESEARCH_SUGGESTIONS } from './welcome.js';
import {
  applySessionArtifactMention,
  buildEvaluationDetailLines,
  buildSessionHistoryLines,
  buildSessionInspectorLines,
  evaluationArtifacts,
  sessionSuggestions,
  type SessionFocus,
  type SessionSuggestion,
} from './session/builders.js';
import {
  PLAN_EDIT_FIELDS,
  buildExperimentCompareLines,
  buildExperimentDetailLines,
  buildExperimentRegistryLines,
  buildPlanEditorLines,
  buildResearchPlanLines,
  planEditPatch,
} from './session/experiment-builders.js';

export type OverlayKind =
  | null
  | 'help'
  | 'new'
  | 'theme'
  | 'branch'
  | 'evals'
  | 'eval-detail'
  | 'history'
  | 'plan'
  | 'plan-edit'
  | 'experiments'
  | 'experiment-detail'
  | 'experiment-compare';

export const THEME_OPTIONS = ['quiet-quant', 'ansi', 'auto'] as const;

export interface AlphaXTuiAppProps {
  controller: TuiController;
  store: string;
  uiTheme: Theme;
  prefsPath?: string;
  env?: NodeJS.ProcessEnv;
  columns?: number;
  rows?: number;
  tailTurns?: number;
  initialOverlay?: OverlayKind;
  prototype?: boolean;
  onThemeChange?: (theme: Theme) => void;
  /** Optional repo root override for built-in dataset preset detection. */
  presetRoot?: string;
}

interface BranchCreateState {
  active: boolean;
  field: 'turn' | 'name';
  turnId: string;
  name: string;
}

function defaultNewValues(): Record<string, string> {
  return Object.fromEntries(NEW_SESSION_FIELDS.map((field) => [field.key, field.defaultValue]));
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

const PLAN_BUSY_MESSAGE = '正在运行；请先等待或取消当前轮次后再操作研究计划';

function planEditValuesFromPlan(plan: ResearchPlan): Record<string, string> {
  const protocol = plan.protocol;
  return {
    hypothesis: plan.hypothesis ?? '',
    falsification_criteria: protocol?.falsification_criteria ?? '',
    validation_start: protocol?.validation?.start ?? '',
    validation_end: protocol?.validation?.end ?? '',
    notes: plan.notes ?? protocol?.notes ?? '',
    primary_metric_horizon: protocol?.primary_metric?.horizon ?? '',
    primary_metric_metric: protocol?.primary_metric?.metric ?? '',
    primary_metric_role: protocol?.primary_metric?.role ?? '',
  };
}

function latestSessionExperiment(experiments: ExperimentSummary[]): ExperimentSummary | null {
  if (experiments.length === 0) return null;
  const timestamp = (item: ExperimentSummary): number => {
    const parsed = Date.parse(item.updated_at ?? item.created_at ?? '');
    return Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
  };
  let latest = experiments[0]!;
  let latestTime = timestamp(latest);
  for (const item of experiments.slice(1)) {
    const time = timestamp(item);
    if (time > latestTime) {
      latest = item;
      latestTime = time;
    }
  }
  return latest;
}

function fitOverlayLines<T>(lines: T[], max: number | null): T[] {
  if (max === null || lines.length <= max) return lines;
  if (max <= 1) return lines.slice(0, Math.max(1, max));
  return [...lines.slice(0, max - 1), lines[lines.length - 1]!];
}

function fitPlanOverlayLines(lines: StyledLine[], max: number | null): StyledLine[] {
  if (max === null || lines.length <= max) return lines;
  if (max <= 1) return lines.slice(0, Math.max(1, max));
  const isErrorLine = (item: StyledLine): boolean =>
    item.spans.some((part) => part.color === 'error');
  const errorLines = lines.filter(isErrorLine);
  if (errorLines.length === 0) return fitOverlayLines(lines, max);
  const footer = lines[lines.length - 1]!;
  const body = lines.slice(0, -1).filter((item) => !isErrorLine(item));
  const essentialCount = errorLines.length + 1;
  if (max >= essentialCount) {
    return [...body.slice(0, max - essentialCount), ...errorLines, footer];
  }
  if (max <= errorLines.length) return errorLines.slice(0, max);
  return [...errorLines.slice(0, Math.max(1, max - 1)), footer].slice(0, max);
}

export function AlphaXTuiApp({
  controller,
  store,
  uiTheme,
  prefsPath,
  env = process.env,
  columns: columnsProp,
  rows: rowsProp,
  tailTurns = 20,
  initialOverlay = null,
  prototype = false,
  onThemeChange,
  presetRoot,
}: AlphaXTuiAppProps) {
  const app = useApp();
  const windowSize = useWindowSize();
  const columns = columnsProp ?? windowSize.columns ?? 80;
  const rows = rowsProp ?? (columnsProp === undefined ? windowSize.rows ?? null : null);
  const [, setVersion] = useState(0);
  const [activeTheme, setActiveTheme] = useState<Theme>(uiTheme);
  const [themeSelected, setThemeSelected] = useState(0);
  const [screen, setScreen] = useState<'welcome' | 'home' | 'session'>(controller.currentSessionId ? 'session' : 'welcome');
  const [overlay, setOverlay] = useState<OverlayKind>(initialOverlay);
  const [message, setMessage] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(0);
  const [sessions, setSessions] = useState<Array<Record<string, unknown>>>([]);
  const [draft, setDraft] = useState('');
  const [exitArmed, setExitArmed] = useState(false);
  const [visibleTurns, setVisibleTurns] = useState(tailTurns);
  const [expandedTools, setExpandedTools] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [selectedEval, setSelectedEval] = useState(0);
  const [evalDetailFrom, setEvalDetailFrom] = useState<'evals' | 'session' | 'history'>('session');
  const [historySelected, setHistorySelected] = useState(0);
  const [focus, setFocus] = useState<SessionFocus>('composer');
  const [suggestionIndex, setSuggestionIndex] = useState(0);
  const [dismissedSuggestions, setDismissedSuggestions] = useState(false);
  const [draftHistory, setDraftHistory] = useState<string[]>([]);
  const [historyCursor, setHistoryCursor] = useState<number | null>(null);
  const [scrollResetKey, setScrollResetKey] = useState(0);
  const [branchSelected, setBranchSelected] = useState(0);
  const [branchCreate, setBranchCreate] = useState<BranchCreateState>({
    active: false,
    field: 'turn',
    turnId: '',
    name: '',
  });
  const [newValues, setNewValues] = useState<Record<string, string>>(defaultNewValues);
  const [newField, setNewField] = useState(0);
  const [newError, setNewError] = useState('');
  const [newMode, setNewMode] = useState<NewSessionMode>('quick');
  const [newPreset, setNewPreset] = useState<SessionPreset>(() => detectDefaultPreset(presetRoot));
  const [newCreating, setNewCreating] = useState(false);
  const [welcomeSelected, setWelcomeSelected] = useState(0);
  const [homeCreating, setHomeCreating] = useState(false);
  const [experiments, setExperiments] = useState<ExperimentSummary[]>([]);
  const [planDetail, setPlanDetail] = useState<ExperimentDetail | null>(null);
  const [planEditField, setPlanEditField] = useState(0);
  const [planEditValues, setPlanEditValues] = useState<Record<string, string>>({});
  const [planError, setPlanError] = useState('');
  const [registryExperiments, setRegistryExperiments] = useState<ExperimentSummary[]>([]);
  const [registrySelected, setRegistrySelected] = useState(0);
  const [registryChecked, setRegistryChecked] = useState<string[]>([]);
  const [registryError, setRegistryError] = useState('');
  const [experimentDetail, setExperimentDetail] = useState<ExperimentDetail | null>(null);
  const [experimentCompare, setExperimentCompare] = useState<ExperimentComparison | null>(null);
  const screenRef = useRef(screen);
  screenRef.current = screen;
  const overlayRef = useRef(overlay);
  overlayRef.current = overlay;
  const planOpenedKeyRef = useRef<string | null>(null);
  const planMutatingRef = useRef(false);
  const experimentsRefreshSeqRef = useRef(0);
  const registryRequestSeqRef = useRef(0);

  const refreshSessions = async () => {
    try {
      setSessions(await controller.listSessions());
    } catch (error) {
      setMessage(errorMessage(error));
    }
  };

  const refreshExperiments = async (
    sessionId: string | null = controller.currentSessionId,
  ): Promise<void> => {
    if (prototype || !sessionId) return;
    const sequence = ++experimentsRefreshSeqRef.current;
    let list: ExperimentSummary[];
    try {
      list = await controller.listExperiments(sessionId);
    } catch {
      return;
    }
    if (sequence !== experimentsRefreshSeqRef.current) return;
    if (controller.currentSessionId !== sessionId) return;
    setExperiments(list);
    const latest = latestSessionExperiment(list);
    if (!latest || latest.plan_status !== 'awaiting_confirmation') return;
    const key = `${latest.id}:${latest.active_revision}`;
    if (planOpenedKeyRef.current === key) return;
    planOpenedKeyRef.current = key;
    try {
      const detail = await controller.getExperiment(latest.id);
      if (sequence !== experimentsRefreshSeqRef.current) return;
      if (controller.currentSessionId !== sessionId) return;
      if (detail.active_plan?.state === 'awaiting_confirmation') {
        setPlanDetail(detail);
        setPlanError('');
        setOverlay('plan');
      }
    } catch (error) {
      if (sequence === experimentsRefreshSeqRef.current) {
        planOpenedKeyRef.current = null;
        setMessage(errorMessage(error));
      }
    }
  };

  const refreshRegistryExperiments = async (): Promise<void> => {
    const sequence = ++registryRequestSeqRef.current;
    try {
      const list = await controller.listExperiments();
      if (sequence !== registryRequestSeqRef.current) return;
      setRegistryExperiments(list);
      setRegistrySelected((index) => Math.min(index, Math.max(0, list.length - 1)));
      setRegistryChecked((ids) => ids.filter((id) => list.some((item) => item.id === id)));
    } catch (error) {
      if (sequence !== registryRequestSeqRef.current) return;
      setRegistryExperiments([]);
      setRegistryError(errorMessage(error));
    }
  };

  useEffect(() => {
    const unsubscribe = controller.subscribe((update) => {
      setVersion((value) => value + 1);
      if (update.type === 'evaluation_finished') {
        setMessage('评估完成 · 查看 RESEARCH RESULT');
        const finished = update.event;
        if (finished && finished.event === 'evaluation_finished') {
          const finishedId = finished.evaluationId;
          const cardsNow = evaluationCards(controller.show);
          const index = cardsNow.findIndex((card) => card.evaluationId === finishedId);
          if (index >= 0) {
            setSelectedEval(index);
            setHistorySelected(index);
          }
        }
      } else if (
        update.type === 'turn_finished'
        || update.type === 'turn_failed'
        || update.type === 'evaluation_failed'
      ) {
        setMessage(null);
      }
      if (
        (update.type === 'turn_finished' || update.type === 'evaluation_finished')
        && !prototype
        && screenRef.current === 'session'
        && controller.currentSessionId
      ) {
        void refreshExperiments(controller.currentSessionId);
      }
    });
    const pref = loadPrefs(prefsPath, env);
    setSidebarOpen(pref.sidebar_open);
    void refreshSessions();
    if (
      !prototype
      && screenRef.current === 'session'
      && controller.currentSessionId
    ) {
      void refreshExperiments(controller.currentSessionId);
    }
    return () => {
      unsubscribe();
      void controller.close();
    };
  }, [controller]);

  useEffect(() => {
    if (screen === 'welcome' || screen === 'home') {
      void refreshSessions();
    }
  }, [screen]);

  useEffect(() => {
    if (focus === 'inspector' && !(canSplit(columns) && sidebarOpen)) {
      setFocus('composer');
    }
  }, [focus, columns, sidebarOpen]);

  const allRows: SessionRow[] = useMemo(() => sessionRows(sessions), [sessions]);
  const filteredRows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return allRows;
    return allRows.filter((row) =>
      `${row.sessionId} ${row.universe} ${row.asOf} ${row.createdAt} ${row.model} ${row.label} ${row.detail}`
        .toLowerCase()
        .includes(needle),
    );
  }, [allRows, query]);
  const safeSelected = filteredRows.length === 0 ? 0 : Math.min(selected, filteredRows.length - 1);

  useEffect(() => {
    if (selected >= filteredRows.length) {
      setSelected(filteredRows.length === 0 ? 0 : filteredRows.length - 1);
    }
  }, [filteredRows.length, selected]);

  const cards = evaluationCards(controller.show);
  useEffect(() => {
    if (cards.length === 0) {
      if (selectedEval !== 0) setSelectedEval(0);
    } else if (selectedEval >= cards.length) {
      setSelectedEval(cards.length - 1);
    }
  }, [cards.length, selectedEval]);

  const suggestions: SessionSuggestion[] = dismissedSuggestions
    ? []
    : sessionSuggestions(draft, controller.show, overlay !== null);
  const safeSuggestionIndex = suggestions.length > 0
    ? Math.min(suggestionIndex, suggestions.length - 1)
    : 0;

  const resetScroll = () => setScrollResetKey((value) => value + 1);

  const updateDraft = (next: string) => {
    setDraft(next);
    setSuggestionIndex(0);
    setDismissedSuggestions(false);
    setHistoryCursor(null);
    setExitArmed(false);
  };

  const openSelected = async () => {
    const row = filteredRows[safeSelected];
    if (!row) return;
    try {
      await controller.openSession(row.sessionId);
      setScreen('session');
      setOverlay(null);
      setMessage(null);
      setVisibleTurns(tailTurns);
      setFocus('composer');
      setSelectedEval(0);
      setExperiments([]);
      setPlanDetail(null);
      setPlanError('');
      resetScroll();
      void refreshExperiments(row.sessionId);
    } catch (error) {
      setMessage(errorMessage(error));
    }
  };

  const openNewSession = () => {
    const preset = detectDefaultPreset(presetRoot);
    setNewPreset(preset);
    setNewMode('quick');
    setNewField(0);
    setNewError('');
    setNewCreating(false);
    setNewValues(preset.available ? { ...defaultNewValues(), ...preset.config } : defaultNewValues());
    setOverlay('new');
  };

  const configFromValues = (values: Record<string, string>): Record<string, unknown> => {
    const config: Record<string, unknown> = {
      market: values.market,
      universe: values.universe,
      panel: values.panel,
      calendar: values.calendar,
      as_of: values.as_of,
      train_start: values.train_start,
      train_end: values.train_end,
    };
    if (values.memory_db) config.memory_db = values.memory_db;
    return config;
  };

  const startWelcomeResearch = async (prompt: string) => {
    if (homeCreating) return;
    const preset = newPreset;
    if (!preset.available) {
      openNewSession();
      setMessage(preset.reason ?? '未检测到内置研究数据');
      return;
    }
    setHomeCreating(true);
    setMessage(null);
    try {
      const sessionId = await controller.createSession(configFromValues(preset.config), process.cwd(), {
        name: preset.config.model,
        baseUrl: preset.config.base_url,
      });
      setHomeCreating(false);
      setQuery('');
      setScreen('session');
      setOverlay(null);
      setMessage(null);
      setVisibleTurns(tailTurns);
      setFocus('composer');
      setSelectedEval(0);
      setExperiments([]);
      setPlanDetail(null);
      setPlanError('');
      resetScroll();
      void refreshExperiments(sessionId);
      const text = prompt.trim();
      if (text) {
        setDraftHistory((current) => (current[current.length - 1] === text ? current : [...current, text]));
        void controller.send(text).catch((error) => setMessage(errorMessage(error)));
      }
    } catch (error) {
      setHomeCreating(false);
      setMessage(errorMessage(error));
    }
  };

  const submitNewSession = async () => {
    if (newCreating) return;
    if (newMode === 'quick' && !newPreset.available) {
      setNewMode('advanced');
      setNewField(0);
      setNewError(newPreset.reason ?? '未检测到内置数据，请填写本地数据路径与日期');
      return;
    }
    const source = newMode === 'quick' ? newPreset.config : newValues;
    const values = Object.fromEntries(
      Object.entries(source).map(([key, value]) => [key, String(value).trim()]),
    );
    const config = configFromValues(values);
    setNewCreating(true);
    setNewError('');
    try {
      const sessionId = await controller.createSession(config, process.cwd(), {
        name: values.model,
        baseUrl: values.base_url,
      });
      setNewCreating(false);
      setOverlay(null);
      setScreen('session');
      setMessage(null);
      setVisibleTurns(tailTurns);
      setFocus('composer');
      setSelectedEval(0);
      setExperiments([]);
      setPlanDetail(null);
      setPlanError('');
      resetScroll();
      void refreshExperiments(sessionId);
    } catch (error) {
      setNewCreating(false);
      setNewError(errorMessage(error));
    }
  };

  const updateNewField = (next: string) => {
    const field = NEW_SESSION_FIELDS[newField]!;
    setNewValues((current) => ({ ...current, [field.key]: next }));
  };

  const openBranchOverlay = () => {
    const branches = (controller.show?.branches ?? []) as unknown as Array<Record<string, unknown>>;
    const current = Math.max(0, branches.findIndex((item) => item.id === controller.currentBranchId));
    const completed = projectTurns(controller.show).filter((turn) => turn.status === 'completed');
    const latestTurn = completed.at(-1)?.turnId ?? null;
    setBranchSelected(current);
    setBranchCreate({
      active: false,
      field: 'turn',
      turnId: latestTurn !== null ? String(latestTurn) : '',
      name: '',
    });
    setOverlay('branch');
  };

  const openEvalOverlay = () => {
    setOverlay('evals');
  };

  const openHistoryOverlay = () => {
    const count = evaluationCards(controller.show).length;
    setHistorySelected(count === 0 ? 0 : Math.min(selectedEval, count - 1));
    setOverlay('history');
  };

  const openExperimentsOverlay = () => {
    setRegistryExperiments([]);
    setRegistrySelected(0);
    setRegistryChecked([]);
    setRegistryError('');
    setExperimentDetail(null);
    setExperimentCompare(null);
    setOverlay('experiments');
    void refreshRegistryExperiments();
  };

  const openThemeOverlay = () => {
    const index = THEME_OPTIONS.findIndex((name) => name === activeTheme.name);
    setThemeSelected(index >= 0 ? index : 0);
    setOverlay('theme');
  };

  const activateEvaluation = (card: EvaluationCard) => {
    if (card.canStart) {
      const action = card.canRetry
        ? controller.retryEvaluation(card.evaluationId)
        : controller.startEvaluation(card.evaluationId);
      void action
        .then(() => setMessage('评估运行中…'))
        .catch((error) => setMessage(errorMessage(error)));
      return;
    }
    setEvalDetailFrom(overlay === 'evals' ? 'evals' : overlay === 'history' ? 'history' : 'session');
    setOverlay('eval-detail');
  };

  const handleNewOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (newCreating) return;
    if (newMode === 'quick') {
      if (key.escape) {
        setOverlay(null);
        return;
      }
      if (input === 'a' || input === 'A') {
        setNewMode('advanced');
        setNewField(0);
        setNewError('');
        return;
      }
      if (key.return) {
        if (newPreset.available) {
          void submitNewSession();
        } else {
          setNewMode('advanced');
          setNewField(0);
          setNewError(newPreset.reason ?? '请配置本地数据路径与日期');
        }
      }
      return;
    }
    if (key.escape) {
      setNewMode('quick');
      setNewValues(newPreset.available ? { ...defaultNewValues(), ...newPreset.config } : defaultNewValues());
      setNewError('');
      return;
    }
    if (key.tab) {
      setNewField((index) => (index + (key.shift ? -1 + NEW_SESSION_FIELDS.length : 1)) % NEW_SESSION_FIELDS.length);
      return;
    }
    if (key.return) {
      void submitNewSession();
      return;
    }
    if (key.backspace) {
      const current = newValues[NEW_SESSION_FIELDS[newField]!.key] ?? '';
      updateNewField(current.slice(0, -1));
      return;
    }
    if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n') {
      const current = newValues[NEW_SESSION_FIELDS[newField]!.key] ?? '';
      updateNewField(current + input);
    }
  };

  const handleThemeOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (key.escape) {
      setOverlay(null);
      return;
    }
    if (key.upArrow || key.downArrow) {
      setThemeSelected((index) => (index + (key.downArrow ? 1 : -1) + THEME_OPTIONS.length) % THEME_OPTIONS.length);
      return;
    }
    if (key.return) {
      const choice = THEME_OPTIONS[themeSelected]!;
      const resolved = resolveTheme(choice, { env });
      setActiveTheme(resolved);
      updatePref(prefsPath, 'theme', choice, env);
      onThemeChange?.(resolved);
      setOverlay(null);
      setMessage(`已切换主题：${choice}`);
    }
  };

  const handleBranchOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    const branches = (controller.show?.branches ?? []) as unknown as Array<Record<string, unknown>>;
    if (branchCreate.active) {
      if (key.escape) {
        setBranchCreate((state) => ({ ...state, active: false }));
        return;
      }
      if (key.tab) {
        setBranchCreate((state) => ({ ...state, field: state.field === 'turn' ? 'name' : 'turn' }));
        return;
      }
      if (key.backspace) {
        setBranchCreate((state) => ({
          ...state,
          [state.field === 'turn' ? 'turnId' : 'name']: (state.field === 'turn' ? state.turnId : state.name).slice(0, -1),
        }));
        return;
      }
      if (key.return) {
        const turnId = Number.parseInt(branchCreate.turnId.trim(), 10);
        if (!Number.isInteger(turnId) || turnId <= 0) {
          setMessage('完成轮次 ID 必须是正整数');
          return;
        }
        void controller.forkBranch(turnId, branchCreate.name.trim() || undefined)
          .then(() => {
            setMessage(null);
            setBranchCreate((state) => ({ ...state, active: false }));
            setOverlay(null);
            setVisibleTurns(tailTurns);
            setSelectedEval(0);
            resetScroll();
          })
          .catch((error) => setMessage(errorMessage(error)));
        return;
      }
      if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n') {
        setBranchCreate((state) => ({
          ...state,
          [state.field === 'turn' ? 'turnId' : 'name']:
            (state.field === 'turn' ? state.turnId : state.name) + input,
        }));
      }
      return;
    }
    if (key.escape) {
      setOverlay(null);
      return;
    }
    if (key.upArrow || key.downArrow) {
      if (branches.length > 0) {
        setBranchSelected((index) => (index + (key.downArrow ? 1 : -1) + branches.length) % branches.length);
      }
      return;
    }
    if (input === 'c') {
      setBranchCreate((state) => ({ ...state, active: true, field: 'turn' }));
      return;
    }
    if (key.return && branches.length > 0) {
      const target = branches[Math.min(branchSelected, branches.length - 1)]!;
      if (target.id === controller.currentBranchId) {
        setOverlay(null);
        return;
      }
      void controller.switchBranch(String(target.id))
        .then(() => {
          setMessage(null);
          setOverlay(null);
          setVisibleTurns(tailTurns);
          setSelectedEval(0);
          resetScroll();
        })
        .catch((error) => setMessage(errorMessage(error)));
    }
  };

  const handleHistoryOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    const historyCards = evaluationCards(controller.show);
    if (key.escape || (key.ctrl && input === 'r')) {
      setOverlay(null);
      return;
    }
    if (key.ctrl && input === 'o') {
      setExpandedTools((value) => !value);
      return;
    }
    if (key.upArrow || key.downArrow) {
      if (historyCards.length > 0) {
        setHistorySelected((index) => (
          index + (key.downArrow ? 1 : -1) + historyCards.length
        ) % historyCards.length);
      }
      return;
    }
    if (key.return) {
      if (historyCards.length === 0) {
        setOverlay(null);
        return;
      }
      const index = Math.min(historySelected, historyCards.length - 1);
      setSelectedEval(index);
      setEvalDetailFrom('history');
      setOverlay('eval-detail');
    }
  };

  const selectedRegistryExperiment = (): ExperimentSummary | null => {
    if (registryExperiments.length === 0) return null;
    const index = Math.min(Math.max(0, registrySelected), registryExperiments.length - 1);
    return registryExperiments[index] ?? null;
  };

  const inspectRegistryExperiment = async (experimentId: string) => {
    setRegistryError('');
    try {
      const detail = await controller.getExperiment(experimentId);
      if (overlayRef.current !== 'experiments') return;
      setExperimentDetail(detail);
      setOverlay('experiment-detail');
    } catch (error) {
      if (overlayRef.current !== 'experiments') return;
      setRegistryError(errorMessage(error));
    }
  };

  const compareRegistrySelection = async () => {
    if (registryChecked.length !== 2) {
      setRegistryError('Select exactly 2 experiments to compare');
      return;
    }
    const ids: [string, string] = [registryChecked[0]!, registryChecked[1]!];
    setRegistryError('');
    try {
      const comparison = await controller.compareExperiments(ids);
      if (overlayRef.current !== 'experiments') return;
      setExperimentCompare(comparison);
      setOverlay('experiment-compare');
    } catch (error) {
      if (overlayRef.current !== 'experiments') return;
      setRegistryError(errorMessage(error));
    }
  };

  const reproduceRegistryExperiment = async () => {
    const selected = selectedRegistryExperiment();
    if (!selected) {
      setRegistryError('Select an experiment to reproduce');
      return;
    }
    setRegistryError('');
    try {
      const child = await controller.reproduceExperiment(selected.id);
      if (overlayRef.current !== 'experiments') return;
      if (
        child.active_plan?.state === 'awaiting_confirmation'
        || child.plan_status === 'awaiting_confirmation'
      ) {
        setPlanDetail(child);
        if (child.active_plan) {
          planOpenedKeyRef.current = `${child.id}:${child.active_plan.revision}`;
        }
        setPlanError('');
        setOverlay('plan');
      } else {
        setExperimentDetail(child);
        setOverlay('experiment-detail');
      }
      if (!prototype) {
        void refreshExperiments(controller.currentSessionId);
        void refreshRegistryExperiments();
      }
    } catch (error) {
      if (overlayRef.current !== 'experiments') return;
      setRegistryError(errorMessage(error));
    }
  };

  const handleExperimentsOverlayInput = (
    input: string,
    key: Parameters<Parameters<typeof useInput>[0]>[1],
  ) => {
    if (key.escape) {
      setRegistryError('');
      setOverlay(null);
      return;
    }
    if (key.upArrow || key.downArrow) {
      if (registryExperiments.length > 0) {
        setRegistrySelected((index) => (
          index + (key.downArrow ? 1 : -1) + registryExperiments.length
        ) % registryExperiments.length);
      }
      return;
    }
    if (!key.ctrl && !key.meta && input === ' ') {
      const selected = selectedRegistryExperiment();
      if (!selected) return;
      if (registryChecked.includes(selected.id)) {
        setRegistryChecked((ids) => ids.filter((id) => id !== selected.id));
        setRegistryError('');
        return;
      }
      if (registryChecked.length >= 2) {
        setRegistryError('Select at most 2 experiments to compare');
        return;
      }
      setRegistryError('');
      setRegistryChecked((ids) => [...ids, selected.id]);
      return;
    }
    if (!key.ctrl && !key.meta && input === 'd') {
      void compareRegistrySelection();
      return;
    }
    if (!key.ctrl && !key.meta && input === 'r') {
      void reproduceRegistryExperiment();
      return;
    }
    if (key.return) {
      const selected = selectedRegistryExperiment();
      if (selected) void inspectRegistryExperiment(selected.id);
    }
  };

  const handleExperimentDetailOverlayInput = (
    input: string,
    key: Parameters<Parameters<typeof useInput>[0]>[1],
  ) => {
    if (key.escape || (key.ctrl && input === 'c') || input === '\u0003') {
      setOverlay('experiments');
    }
  };

  const handleExperimentCompareOverlayInput = (
    input: string,
    key: Parameters<Parameters<typeof useInput>[0]>[1],
  ) => {
    if (key.escape || (key.ctrl && input === 'c') || input === '\u0003') {
      setOverlay('experiments');
    }
  };

  const handleEvalOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    const cards = evaluationCards(controller.show);
    if (overlay === 'eval-detail') {
      if (key.ctrl && input === 'o') {
        setExpandedTools((value) => !value);
        return;
      }
      if (key.escape || key.return || (key.ctrl && input === 'b')) {
        if (evalDetailFrom === 'evals') setOverlay('evals');
        else if (evalDetailFrom === 'history') setOverlay('history');
        else {
          setOverlay(null);
          if (canSplit(columns) && sidebarOpen) setFocus('inspector');
        }
      }
      return;
    }
    if (key.escape || (key.ctrl && input === 'b')) {
      setOverlay(null);
      setFocus('composer');
      return;
    }
    if (key.ctrl && input === 'o') {
      setExpandedTools((value) => !value);
      return;
    }
    if (key.upArrow || key.downArrow) {
      if (cards.length > 0) {
        setSelectedEval((index) => (index + (key.downArrow ? 1 : -1) + cards.length) % cards.length);
      }
      return;
    }
    if (key.return && cards.length > 0) {
      const card = cards[Math.min(selectedEval, cards.length - 1)]!;
      activateEvaluation(card);
    }
  };

  const planMutationBlocked = (): boolean => {
    if (!controller.running && !controller.evaluationRunning && !controller.externalBusy) {
      return false;
    }
    setPlanError(PLAN_BUSY_MESSAGE);
    return true;
  };

  const approveCurrentPlan = async () => {
    if (planMutatingRef.current || planMutationBlocked()) return;
    const detail = planDetail;
    const plan = detail?.active_plan;
    if (!detail || !plan) {
      setOverlay(null);
      return;
    }
    planMutatingRef.current = true;
    setPlanError('');
    try {
      const updated = await controller.approvePlan(detail.id, plan.revision);
      setPlanDetail(updated);
      if (updated.active_plan) {
        planOpenedKeyRef.current = `${updated.id}:${updated.active_plan.revision}`;
      }
      setOverlay(null);
      await refreshExperiments();
    } catch (error) {
      setPlanError(errorMessage(error));
    } finally {
      planMutatingRef.current = false;
    }
  };

  const rejectCurrentPlan = async () => {
    if (planMutatingRef.current || planMutationBlocked()) return;
    const detail = planDetail;
    const plan = detail?.active_plan;
    if (!detail || !plan) {
      setOverlay(null);
      return;
    }
    planMutatingRef.current = true;
    setPlanError('');
    try {
      const updated = await controller.rejectPlan(detail.id, plan.revision);
      setPlanDetail(updated);
      if (updated.active_plan) {
        planOpenedKeyRef.current = `${updated.id}:${updated.active_plan.revision}`;
      }
      setOverlay(null);
      await refreshExperiments();
    } catch (error) {
      setPlanError(errorMessage(error));
    } finally {
      planMutatingRef.current = false;
    }
  };

  const savePlanEdit = async () => {
    if (planMutatingRef.current || planMutationBlocked()) return;
    const detail = planDetail;
    const plan = detail?.active_plan;
    if (!detail || !plan) {
      setOverlay('plan');
      return;
    }
    planMutatingRef.current = true;
    setPlanError('');
    try {
      const updated = await controller.editPlan(
        detail.id,
        plan.revision,
        planEditPatch(planEditValues),
      );
      setPlanDetail(updated);
      if (updated.active_plan) {
        planOpenedKeyRef.current = `${updated.id}:${updated.active_plan.revision}`;
      }
      setOverlay('plan');
      await refreshExperiments();
    } catch (error) {
      setPlanError(errorMessage(error));
    } finally {
      planMutatingRef.current = false;
    }
  };

  const openPlanEditor = () => {
    const plan = planDetail?.active_plan;
    if (!plan) return;
    setPlanEditValues(planEditValuesFromPlan(plan));
    setPlanEditField(0);
    setPlanError('');
    setOverlay('plan-edit');
  };

  const handlePlanOverlayInput = (
    input: string,
    key: Parameters<Parameters<typeof useInput>[0]>[1],
  ) => {
    if (key.escape) {
      void rejectCurrentPlan();
      return;
    }
    if (key.return) {
      void approveCurrentPlan();
      return;
    }
    if (!key.ctrl && !key.meta && input === 'e') {
      openPlanEditor();
    }
  };

  const handlePlanEditOverlayInput = (
    input: string,
    key: Parameters<Parameters<typeof useInput>[0]>[1],
  ) => {
    if (key.escape) {
      setPlanError('');
      setOverlay('plan');
      return;
    }
    if (key.tab) {
      setPlanEditField((index) => (
        index + (key.shift ? -1 : 1) + PLAN_EDIT_FIELDS.length
      ) % PLAN_EDIT_FIELDS.length);
      return;
    }
    if (key.return) {
      void savePlanEdit();
      return;
    }
    const field = PLAN_EDIT_FIELDS[planEditField] ?? PLAN_EDIT_FIELDS[0]!;
    if (key.backspace) {
      setPlanEditValues((values) => ({
        ...values,
        [field.key]: (values[field.key] ?? '').slice(0, -1),
      }));
      return;
    }
    if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n' && input !== '\t') {
      setPlanEditValues((values) => ({
        ...values,
        [field.key]: (values[field.key] ?? '') + input,
      }));
    }
  };

  const handleOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (overlay === 'plan') {
      handlePlanOverlayInput(input, key);
      return;
    }
    if (overlay === 'plan-edit') {
      handlePlanEditOverlayInput(input, key);
      return;
    }
    if ((key.ctrl && input === 'c') || input === '\u0003') {
      setOverlay(null);
      return;
    }
    if (overlay === 'help') {
      if (key.escape || key.return || input === '?') setOverlay(null);
      return;
    }
    if (overlay === 'new') {
      handleNewOverlayInput(input, key);
      return;
    }
    if (overlay === 'theme') {
      handleThemeOverlayInput(input, key);
      return;
    }
    if (overlay === 'branch') {
      handleBranchOverlayInput(input, key);
      return;
    }
    if (overlay === 'history') {
      handleHistoryOverlayInput(input, key);
      return;
    }
    if (overlay === 'experiments') {
      handleExperimentsOverlayInput(input, key);
      return;
    }
    if (overlay === 'experiment-detail') {
      handleExperimentDetailOverlayInput(input, key);
      return;
    }
    if (overlay === 'experiment-compare') {
      handleExperimentCompareOverlayInput(input, key);
      return;
    }
    if (overlay === 'evals' || overlay === 'eval-detail') {
      handleEvalOverlayInput(input, key);
    }
  };

  const handleHomeInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    const welcomeMode = screen === 'welcome';
    if (welcomeMode) {
      if (homeCreating) return;
      if ((key.ctrl && input === 'c') || input === '\u0003' || (key.ctrl && input === 'd')) {
        app.exit();
        return;
      }
      if (key.ctrl && (input === 'n' || input === 'N')) {
        openNewSession();
        return;
      }
      if (key.tab) {
        if (sessions.length > 0) {
          setQuery('');
          setSelected(0);
          setScreen('home');
        }
        return;
      }
      if (key.upArrow || key.downArrow) {
        setWelcomeSelected((index) => (
          index + (key.downArrow ? 1 : -1) + RESEARCH_SUGGESTIONS.length
        ) % RESEARCH_SUGGESTIONS.length);
        return;
      }
      if (key.return) {
        const selectedItem = RESEARCH_SUGGESTIONS[Math.min(welcomeSelected, RESEARCH_SUGGESTIONS.length - 1)]!;
        const prompt = query.trim() || selectedItem.prompt;
        void startWelcomeResearch(prompt);
        return;
      }
      if (key.backspace) {
        setQuery((value) => value.slice(0, -1));
        return;
      }
      if (key.escape) {
        if (query) setQuery('');
        return;
      }
      if (input === '?' && query === '') {
        setOverlay('help');
        return;
      }
      if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n') {
        setQuery((value) => value + input);
      }
      return;
    }
    if (key.escape || key.tab) {
      setQuery('');
      setMessage(null);
      setScreen('welcome');
      return;
    }
    if (key.upArrow || key.downArrow) {
      if (filteredRows.length === 0) return;
      const delta = key.upArrow ? -1 : 1;
      setSelected((safeSelected + delta + filteredRows.length) % filteredRows.length);
      return;
    }
    if (key.return) {
      void openSelected();
      return;
    }
    if (key.backspace) {
      setQuery((value) => value.slice(0, -1));
      return;
    }
    if (key.ctrl && input === 'r') {
      void refreshSessions();
      return;
    }
    if (key.ctrl && (input === 'n' || input === 'N')) {
      openNewSession();
      return;
    }
    if (input === '?') {
      setOverlay('help');
      return;
    }
    if (!query && input === 'n') {
      openNewSession();
      return;
    }
    if (!query && input === 'q') {
      app.exit();
      return;
    }
    if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n') {
      setQuery((value) => value + input);
    }
  };

  const handleSlashCommand = (text: string): boolean => {
    const command = parseSlashCommand(text);
    if (!command) return false;
    if (command === '/help') {
      updateDraft('');
      setOverlay('help');
      return true;
    }
    if (command === '/new') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再新建会话');
        return true;
      }
      updateDraft('');
      openNewSession();
      return true;
    }
    if (command === '/sessions') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再返回会话首页');
        return true;
      }
      updateDraft('');
      setScreen(sessions.length > 0 ? 'home' : 'welcome');
      setOverlay(null);
      setFocus('composer');
      setMessage(null);
      return true;
    }
    if (command === '/branch') {
      updateDraft('');
      openBranchOverlay();
      return true;
    }
    if (command === '/evals') {
      updateDraft('');
      if (canSplit(columns)) {
        setSidebarOpen(true);
        updatePref(prefsPath, 'sidebar_open', true, env);
        setFocus('inspector');
      } else {
        openEvalOverlay();
      }
      return true;
    }
    if (command === '/history') {
      updateDraft('');
      openHistoryOverlay();
      return true;
    }
    if (command === '/artifacts') {
      updateDraft('');
      if (evaluationArtifacts(controller.show).length === 0) {
        setMessage('暂无评估产物');
        return true;
      }
      if (canSplit(columns)) {
        setSidebarOpen(true);
        updatePref(prefsPath, 'sidebar_open', true, env);
        setFocus('inspector');
      } else {
        openEvalOverlay();
      }
      setMessage('已聚焦评估产物');
      return true;
    }
    if (command === '/refresh') {
      updateDraft('');
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再刷新');
        return true;
      }
      void controller.refresh().then(() => {
        setMessage(controller.lastError ?? '已刷新会话');
        if (!prototype && screenRef.current === 'session' && controller.currentSessionId) {
          void refreshExperiments(controller.currentSessionId);
        }
      }).catch((error) => setMessage(errorMessage(error)));
      return true;
    }
    if (command === '/cancel') {
      updateDraft('');
      if (controller.running) {
        setMessage('正在取消…');
        void controller.cancel();
      } else {
        setMessage('当前没有运行中的轮次');
      }
      return true;
    }
    if (command === '/theme') {
      updateDraft('');
      openThemeOverlay();
      return true;
    }
    if (command === '/quit') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再退出');
        return true;
      }
      app.exit();
      return true;
    }
    return false;
  };

  const cycleFocus = (reverse: boolean) => {
    const inspectable = canSplit(columns) && sidebarOpen;
    const order: SessionFocus[] = inspectable
      ? ['composer', 'transcript', 'inspector']
      : ['composer', 'transcript'];
    const current = order.includes(focus) ? focus : 'composer';
    const index = Math.max(0, order.indexOf(current));
    setFocus(order[(index + (reverse ? -1 + order.length : 1)) % order.length]!);
  };

  const completeSuggestion = (suggestion: SessionSuggestion) => {
    if (suggestion.kind === 'command') {
      updateDraft(`${suggestion.value} `);
      return;
    }
    updateDraft(applySessionArtifactMention(draft, suggestion.value));
  };

  const handleSessionInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (overlay) {
      handleOverlayInput(input, key);
      return;
    }
    if ((key.ctrl && input === 'c') || input === '\u0003') {
      if (controller.running) {
        setMessage('正在取消…');
        void controller.cancel();
        return;
      }
      if (draft.trim()) {
        updateDraft('');
        setMessage('已清空草稿');
        return;
      }
      if (exitArmed) {
        app.exit();
        return;
      }
      setExitArmed(true);
      setMessage('再按一次 Ctrl+C 退出');
      return;
    }
    if (key.ctrl && input === 'd') {
      if (!draft.trim()) {
        if (exitArmed) {
          app.exit();
          return;
        }
        setExitArmed(true);
        setMessage('再按一次 Ctrl+D 退出');
      }
      return;
    }
    if (key.ctrl && input === 'b') {
      if (canSplit(columns)) {
        const next = !sidebarOpen;
        setSidebarOpen(next);
        updatePref(prefsPath, 'sidebar_open', next, env);
        if (next) setFocus('inspector');
        else if (focus === 'inspector') setFocus('composer');
        setMessage(next ? 'Inspector 已展开' : 'Inspector 已折叠');
      } else {
        openEvalOverlay();
        setMessage('Inspector 已打开');
      }
      return;
    }
    if (key.ctrl && input === 'r') {
      openExperimentsOverlay();
      return;
    }
    if (key.ctrl && input === 'o') {
      setExpandedTools((value) => {
        setMessage(!value ? '已展开执行详情' : '已折叠执行详情');
        return !value;
      });
      return;
    }
    if (key.ctrl && input === 'e') {
      const total = projectTurns(controller.show).length;
      if (visibleTurns >= total) {
        setMessage('已显示全部轮次');
      } else {
        setVisibleTurns((value) => Math.min(total, value + tailTurns));
        resetScroll();
        setMessage(`已加载更早轮次（显示 ${Math.min(total, visibleTurns + tailTurns)}/${total}）`);
      }
      return;
    }
    if (input === '?' && (draft === '' || focus !== 'composer')) {
      setOverlay('help');
      return;
    }
    if (focus === 'transcript') {
      if (key.escape) {
        setFocus('composer');
        return;
      }
      if (key.tab) {
        cycleFocus(Boolean(key.shift));
        return;
      }
      if (key.pageUp || key.pageDown || key.upArrow || key.downArrow) {
        return; // SessionScreen owns transcript scrolling.
      }
      return;
    }
    if (focus === 'inspector') {
      if (key.escape) {
        setFocus('composer');
        return;
      }
      if (key.tab) {
        cycleFocus(Boolean(key.shift));
        return;
      }
      if (key.upArrow || key.downArrow) {
        if (cards.length > 0) {
          setSelectedEval((index) => (index + (key.downArrow ? 1 : -1) + cards.length) % cards.length);
        }
        return;
      }
      if (key.return) {
        if (cards.length === 0) {
          setMessage('暂无配对评估');
          return;
        }
        activateEvaluation(cards[Math.min(selectedEval, cards.length - 1)]!);
        return;
      }
      return;
    }

    // Composer focus.
    if (suggestions.length > 0) {
      if (key.upArrow || key.downArrow) {
        setSuggestionIndex((current) => (
          current + (key.downArrow ? 1 : -1) + suggestions.length
        ) % suggestions.length);
        return;
      }
      if (key.escape) {
        setDismissedSuggestions(true);
        return;
      }
      if (key.tab) {
        completeSuggestion(suggestions[safeSuggestionIndex]!);
        return;
      }
      if (key.return && !key.shift) {
        const suggestion = suggestions[safeSuggestionIndex]!;
        if (suggestion.kind === 'command') {
          updateDraft('');
          handleSlashCommand(suggestion.value);
          return;
        }
        if (draft.trim() !== suggestion.value) {
          completeSuggestion(suggestion);
          return;
        }
      }
    }
    if (key.tab) {
      cycleFocus(Boolean(key.shift));
      return;
    }
    if (key.escape) {
      if (controller.running) {
        setMessage('正在取消…');
        void controller.cancel();
        return;
      }
      if (draft !== '') {
        updateDraft('');
        return;
      }
      if (focus !== 'composer') {
        setFocus('composer');
      }
      return;
    }
    if (input === '\n' || (key.return && key.shift) || (key.ctrl && input === 'j')) {
      updateDraft(`${draft}\n`);
      return;
    }
    if (key.return) {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消当前轮次');
        return;
      }
      const text = draft;
      if (!text.trim()) return;
      if (handleSlashCommand(text.trim())) return;
      setDraft('');
      setSuggestionIndex(0);
      setDismissedSuggestions(false);
      setHistoryCursor(null);
      setExitArmed(false);
      setMessage(null);
      setDraftHistory((current) => (current[current.length - 1] === text ? current : [...current, text]));
      resetScroll();
      void controller.send(text).catch((error) => setMessage(errorMessage(error)));
      return;
    }
    if (key.backspace) {
      updateDraft(draft.slice(0, -1));
      return;
    }
    if (key.upArrow && (draft === '' || historyCursor !== null) && draftHistory.length > 0) {
      const next = historyCursor === null ? draftHistory.length - 1 : Math.max(0, historyCursor - 1);
      setHistoryCursor(next);
      setDraft(draftHistory[next] ?? '');
      setSuggestionIndex(0);
      setDismissedSuggestions(false);
      return;
    }
    if (key.downArrow && historyCursor !== null) {
      const next = historyCursor + 1;
      if (next >= draftHistory.length) {
        setHistoryCursor(null);
        setDraft('');
      } else {
        setHistoryCursor(next);
        setDraft(draftHistory[next] ?? '');
      }
      return;
    }
    if (!key.ctrl && !key.meta && input && input !== '\r' && input !== '\n') {
      updateDraft(draft + input);
    }
  };

  useInput((input, key) => {
    if (overlay) {
      handleOverlayInput(input, key);
      return;
    }
    if (screen === 'welcome' || screen === 'home') {
      handleHomeInput(input, key);
    } else {
      handleSessionInput(input, key);
    }
  }, { isActive: !prototype });

  const theme = activeTheme;

  if (prototype) {
    return <PrototypeScreen columns={columns} rows={rows ?? undefined} theme={theme} />;
  }

  const width = columnsProp ?? windowSize.columns ?? 80;

  if (overlay === 'new') {
    return (
      <Box flexDirection="column" width={columns}>
        <Header
          lines={[
            truncateDisplay(`${SYMBOLS.brand} AlphaX  quantitative research`, Math.max(8, columns - 4)),
            truncateMiddle(`workspace ${store}`, Math.max(8, columns - 4)),
          ]}
          theme={theme}
        />
        <Box justifyContent="center">
          <NewSessionScreen
            values={newValues}
            fieldIndex={newField}
            error={newError}
            columns={columns}
            theme={theme}
            mode={newMode}
            preset={newPreset}
            creating={newCreating}
          />
        </Box>
      </Box>
    );
  }

  if (overlay === 'help') {
    return (
      <Box flexDirection="column" width={columns}>
        <Box justifyContent="center">
          <HelpScreen columns={columns} rows={rows} theme={theme} />
        </Box>
      </Box>
    );
  }

  if (overlay === 'plan' || overlay === 'plan-edit') {
    const plan = planDetail?.active_plan ?? null;
    const overlayWidth = Math.min(Math.max(36, columns - 4), 86);
    const innerWidth = Math.max(14, overlayWidth - 6);
    const contentHeight = rows !== null && rows > 0 ? Math.max(6, rows - 8) : null;
    const maybeLines = plan
      ? overlay === 'plan'
        ? buildResearchPlanLines(plan, { width: innerWidth, error: planError })
        : buildPlanEditorLines(plan, planEditField, planEditValues, {
          width: innerWidth,
          error: planError,
        })
      : [
        line(span('RESEARCH PLAN', 'heading', true)),
        { spans: [] },
        line(span('研究计划不可用', 'error')),
        line(span('Esc 关闭', 'secondary')),
      ].map((item) => clipStyledLine(item, innerWidth));
    const planOverlayLines = fitPlanOverlayLines(maybeLines, contentHeight);
    return (
      <Box
        flexDirection="column"
        width={columns}
        height={rows !== null && rows > 0 ? rows : undefined}
        backgroundColor={theme.colors.background}
        justifyContent="center"
        alignItems="center"
      >
        <Overlay
          title={overlay === 'plan' ? 'Research Plan' : 'Edit Research Plan'}
          width={columns}
          theme={theme}
        >
          <LinesView lines={planOverlayLines} theme={theme} />
        </Overlay>
      </Box>
    );
  }

  if (
    overlay === 'branch'
    || overlay === 'theme'
    || overlay === 'evals'
    || overlay === 'eval-detail'
    || overlay === 'history'
    || overlay === 'experiments'
    || overlay === 'experiment-detail'
    || overlay === 'experiment-compare'
  ) {
    const branches = (controller.show?.branches ?? []) as unknown as Array<Record<string, unknown>>;
    const overlayWidth = Math.min(Math.max(36, columns - 4), 92);
    const innerWidth = Math.max(20, overlayWidth - 6);
    const contentHeight = rows !== null && rows > 0 ? Math.max(6, rows - 6) : null;
    const selectedCard = cards[Math.min(selectedEval, Math.max(0, cards.length - 1))];
    let overlayLines: StyledLine[] | null = null;
    if (overlay === 'history') {
      overlayLines = fitOverlayLines(
        buildSessionHistoryLines({
          width: innerWidth,
          show: controller.show,
          selectedIndex: historySelected,
          expanded: expandedTools,
        }),
        contentHeight,
      );
    } else if (overlay === 'experiments') {
      overlayLines = fitOverlayLines(
        buildExperimentRegistryLines(registryExperiments, {
          width: innerWidth,
          selectedIndex: registrySelected,
          checkedIds: registryChecked,
          error: registryError,
          maxHeight: contentHeight ?? undefined,
        }),
        contentHeight,
      );
    } else if (overlay === 'experiment-detail') {
      overlayLines = fitOverlayLines(
        experimentDetail
          ? [
            ...buildExperimentDetailLines(experimentDetail, { width: innerWidth }),
            { spans: [] },
            clipStyledLine(line(span('Esc Back', 'secondary')), innerWidth),
          ]
          : [
            clipStyledLine(line(span('◇ EXPERIMENT', 'heading', true)), innerWidth),
            { spans: [] },
            clipStyledLine(line(span('Experiment detail unavailable', 'warning')), innerWidth),
            clipStyledLine(line(span('Esc Back', 'secondary')), innerWidth),
          ],
        contentHeight,
      );
    } else if (overlay === 'experiment-compare') {
      overlayLines = fitOverlayLines(
        experimentCompare
          ? [
            ...buildExperimentCompareLines(experimentCompare, { width: innerWidth }),
            { spans: [] },
            clipStyledLine(line(span('Esc Back', 'secondary')), innerWidth),
          ]
          : [
            clipStyledLine(line(span('EXPERIMENT DIFF', 'heading', true)), innerWidth),
            { spans: [] },
            clipStyledLine(line(span('Experiment comparison unavailable', 'warning')), innerWidth),
            clipStyledLine(line(span('Esc Back', 'secondary')), innerWidth),
          ],
        contentHeight,
      );
    } else if (overlay === 'eval-detail') {
      overlayLines = fitOverlayLines(
        selectedCard
          ? buildEvaluationDetailLines(selectedCard, innerWidth)
          : [line(span('EVALUATION DETAIL', 'accent', true)), { spans: [] }, line(span('暂无配对评估', 'muted')), line(span('Esc 关闭', 'muted'))],
        contentHeight,
      );
    } else if (overlay === 'evals') {
      overlayLines = buildSessionInspectorLines({
        width: innerWidth,
        height: contentHeight ?? 30,
        show: controller.show,
        live: controller.live,
        running: controller.running,
        cancelling: controller.cancelling,
        focus: 'inspector',
        selectedEval,
        expandedTools,
        standalone: true,
        store,
        pad: contentHeight !== null,
        pendingPlan: planDetail?.active_plan ?? null,
        experiments,
      });
    }
    return (
      <Box
        flexDirection="column"
        width={columns}
        height={rows !== null && rows > 0 ? rows : undefined}
        backgroundColor={theme.colors.background}
        justifyContent="center"
        alignItems="center"
      >
        <Box
          flexDirection="column"
          borderStyle="single"
          borderColor={theme.colors.border}
          backgroundColor={theme.colors.surface}
          paddingX={2}
          width={overlayWidth}
        >
          {overlay === 'branch' ? (
            <>
              <Text color={theme.colors.accent} bold>分支</Text>
              {branches.map((branch, index) => (
                <Text
                  key={String(branch.id)}
                  color={index === branchSelected ? theme.colors.accent : theme.colors.foreground}
                >
                  {index === branchSelected ? `${SYMBOLS.selected} ` : '  '}
                  {branchLabel(branch)} ({String(branch.id).slice(0, 8)}) · head {String(branch.head_turn_id ?? '')}
                  {branch.id === controller.currentBranchId ? ' · 当前' : ''}
                </Text>
              ))}
              {branchCreate.active ? (
                <Box flexDirection="column" marginTop={1}>
                  <Text color={theme.colors.accent} bold>从已完成轮次创建命名分支</Text>
                  <Text color={branchCreate.field === 'turn' ? theme.colors.accent : theme.colors.muted}>
                    完成轮次 ID：{branchCreate.turnId || ' '}
                  </Text>
                  <Text color={branchCreate.field === 'name' ? theme.colors.accent : theme.colors.muted}>
                    新分支名称：{branchCreate.name || '（可选）'}
                  </Text>
                  <Text color={theme.colors.muted}>Tab 切换字段 · Enter 创建 · Esc 返回</Text>
                </Box>
              ) : (
                <Text color={theme.colors.muted}>
                  {columns < 56 ? '↑↓ Enter · c 创建 · Esc 关闭' : '↑/↓ 选择分支 · Enter 切换 · c 创建分支 · Esc 关闭'}
                </Text>
              )}
              {message ? <Text color={theme.colors.warning}>{message}</Text> : null}
            </>
          ) : null}
          {overlay === 'theme' ? (
            <>
              <Text color={theme.colors.accent} bold>主题</Text>
              {THEME_OPTIONS.map((name, index) => (
                <Text key={name} color={index === themeSelected ? theme.colors.accent : theme.colors.foreground}>
                  {index === themeSelected ? `${SYMBOLS.selected} ` : '  '}
                  {name}
                  {name === theme.name ? ' · 当前' : ''}
                </Text>
              ))}
              <Text color={theme.colors.muted}>
                {columns < 56 ? '↑↓ Enter · Esc 关闭' : '↑/↓ 选择 · Enter 应用并保存 · Esc 取消'}
              </Text>
            </>
          ) : null}
          {overlayLines ? <LinesView lines={overlayLines} theme={theme} /> : null}
        </Box>
      </Box>
    );
  }

  if (screen === 'welcome') {
    return (
      <WelcomeScreen
        store={store}
        query={query}
        selected={welcomeSelected}
        creating={homeCreating}
        message={message}
        columns={width}
        heightRows={rows}
        theme={theme}
        preset={newPreset}
        sessionsCount={sessions.length}
      />
    );
  }

  if (screen === 'home' || !controller.currentSessionId) {
    return (
      <HomeScreen
        store={store}
        query={query}
        rows={filteredRows}
        selected={safeSelected}
        message={message ?? ''}
        columns={width}
        heightRows={rows}
        theme={theme}
      />
    );
  }

  return (
    <SessionScreen
      controller={controller}
      theme={theme}
      store={store}
      columns={width}
      rows={rows}
      draft={draft}
      message={message}
      visibleTurns={visibleTurns}
      expandedTools={expandedTools}
      sidebarOpen={sidebarOpen}
      selectedEval={selectedEval}
      focus={focus}
      suggestions={suggestions}
      suggestionIndex={safeSuggestionIndex}
      overlayOpen={false}
      exitArmed={exitArmed}
      scrollResetKey={scrollResetKey}
      pendingPlan={planDetail?.active_plan ?? null}
      experiments={experiments}
    />
  );
}
