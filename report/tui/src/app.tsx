import React, { useEffect, useMemo, useState } from 'react';
import { Box, Text, useApp, useInput, useWindowSize } from 'ink';
import { ControllerError, type TuiController } from './controller.js';
import { Header } from './components/Chrome.js';
import { HomeScreen } from './screens/HomeScreen.js';
import { SessionScreen } from './screens/SessionScreen.js';
import { NEW_SESSION_FIELDS, NewSessionScreen } from './screens/NewSessionScreen.js';
import { HelpScreen } from './screens/HelpScreen.js';
import { displayWidth, layoutInfo, truncateDisplay } from './layout.js';
import { loadPrefs, savePrefs, updatePref } from './prefs.js';
import type { Theme } from './theme.js';
import {
  SLASH_COMMANDS,
  branchLabel,
  evaluationCards,
  parseSlashCommand,
  projectTurns,
  sessionRows,
  statusLine,
  type SessionRow,
} from './view.js';

export type OverlayKind =
  | null
  | 'help'
  | 'new'
  | 'theme'
  | 'branch'
  | 'evals'
  | 'eval-detail';

export interface AlphaXTuiAppProps {
  controller: TuiController;
  store: string;
  uiTheme: Theme;
  prefsPath?: string;
  env?: NodeJS.ProcessEnv;
  columns?: number;
  tailTurns?: number;
  initialOverlay?: OverlayKind;
  prototype?: boolean;
}

function defaultNewValues(): Record<string, string> {
  return Object.fromEntries(NEW_SESSION_FIELDS.map((field) => [field.key, field.defaultValue]));
}

export function AlphaXTuiApp({
  controller,
  store,
  uiTheme,
  prefsPath,
  env = process.env,
  columns: columnsProp,
  tailTurns = 20,
  prototype = false,
}: AlphaXTuiAppProps) {
  const app = useApp();
  const windowSize = useWindowSize();
  const columns = columnsProp ?? windowSize.columns ?? 80;
  const [, setVersion] = useState(0);
  const [screen, setScreen] = useState<'home' | 'session'>(controller.currentSessionId ? 'session' : 'home');
  const [overlay, setOverlay] = useState<OverlayKind>(null);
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
  const [newValues, setNewValues] = useState<Record<string, string>>(defaultNewValues);
  const [newField, setNewField] = useState(0);
  const [newError, setNewError] = useState('');

  const refreshSessions = async () => {
    try {
      setSessions(await controller.listSessions());
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
  };

  useEffect(() => {
    const unsubscribe = controller.subscribe((update) => {
      setVersion((value) => value + 1);
      if (update.type === 'turn_finished' || update.type === 'turn_failed' || update.type === 'evaluation_finished' || update.type === 'evaluation_failed') {
        setMessage(null);
      }
    });
    const pref = loadPrefs(prefsPath, env);
    setSidebarOpen(pref.sidebar_open);
    void refreshSessions();
    return () => {
      unsubscribe();
      void controller.close();
    };
  }, [controller]);

  useEffect(() => {
    if (screen === 'home') {
      void refreshSessions();
    }
  }, [screen]);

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

  const openSelected = async () => {
    const row = filteredRows[safeSelected];
    if (!row) return;
    try {
      await controller.openSession(row.sessionId);
      setScreen('session');
      setOverlay(null);
      setMessage(null);
      setVisibleTurns(tailTurns);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    }
  };

  const openNewSession = () => {
    setNewValues(defaultNewValues());
    setNewField(0);
    setNewError('');
    setOverlay('new');
  };

  const submitNewSession = async () => {
    const values = Object.fromEntries(
      Object.entries(newValues).map(([key, value]) => [key, value.trim()]),
    );
    const config: Record<string, unknown> = {
      market: values.market,
      universe: values.universe,
      panel: values.panel,
      calendar: values.calendar,
      as_of: values.as_of,
      train_start: values.train_start,
      train_end: values.train_end,
    };
    if (values.memory_db) {
      config.memory_db = values.memory_db;
    }
    try {
      await controller.createSession(config, process.cwd(), {
        name: values.model,
        baseUrl: values.base_url,
      });
      setOverlay(null);
      setScreen('session');
      setMessage(null);
      setVisibleTurns(tailTurns);
    } catch (error) {
      setNewError(error instanceof Error ? error.message : String(error));
    }
  };

  const updateNewField = (next: string) => {
    const field = NEW_SESSION_FIELDS[newField]!;
    setNewValues((current) => ({ ...current, [field.key]: next }));
  };

  const handleOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (overlay === 'help') {
      if (key.escape || key.return || input === '?') {
        setOverlay(null);
      }
      return;
    }
    if (overlay === 'new') {
      if (key.escape) {
        setOverlay(null);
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
      return;
    }
    if (overlay === 'theme') {
      if (key.escape) {
        setOverlay(null);
        return;
      }
      if (key.upArrow || key.downArrow) {
        const options = ['alpha-night', 'alpha-day', 'ansi', 'auto'];
        const current = options.indexOf(uiTheme.name === 'alpha-day' ? 'alpha-day' : 'alpha-night');
        const next = options[(Math.max(0, current) + (key.downArrow ? 1 : -1) + options.length) % options.length]!;
        setMessage(`主题选择：${next}`);
        return;
      }
      if (key.return) {
        setOverlay(null);
        setMessage('已应用主题');
      }
      return;
    }
    if (overlay === 'branch') {
      if (key.escape) {
        setOverlay(null);
      }
      return;
    }
    if (overlay === 'evals' || overlay === 'eval-detail') {
      if (key.escape) {
        setOverlay(null);
      }
    }
  };

  const handleHomeInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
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
      setDraft('');
      setOverlay('help');
      return true;
    }
    if (command === '/new') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再新建会话');
        return true;
      }
      setDraft('');
      openNewSession();
      return true;
    }
    if (command === '/sessions') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再返回会话首页');
        return true;
      }
      setDraft('');
      setScreen('home');
      setMessage(null);
      return true;
    }
    if (command === '/branch') {
      setDraft('');
      setOverlay('branch');
      return true;
    }
    if (command === '/evals') {
      setDraft('');
      if (layoutInfo(columns, { panelOpen: sidebarOpen }).split) {
        setSidebarOpen(true);
      } else {
        setOverlay('evals');
      }
      return true;
    }
    if (command === '/theme') {
      setDraft('');
      setOverlay('theme');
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

  const sessionOverlayInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (overlay === 'help') {
      if (key.escape || key.return || input === '?') setOverlay(null);
      return;
    }
    if (overlay === 'new') {
      if (key.escape) {
        setOverlay(null);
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
      return;
    }
    if (overlay === 'theme' || overlay === 'branch' || overlay === 'evals' || overlay === 'eval-detail') {
      if (key.escape || (key.ctrl && input === 'b')) {
        setOverlay(null);
      } else if (overlay === 'branch') {
        const branches = (controller.show?.branches ?? []) as unknown as Array<Record<string, unknown>>;
        if (key.upArrow || key.downArrow) {
          if (branches.length === 0) return;
          const current = Math.max(0, branches.findIndex((item) => item.id === controller.currentBranchId));
          const next = (current + (key.downArrow ? 1 : -1) + branches.length) % branches.length;
          setMessage(`分支选择：${branchLabel(branches[next]!)}`);
          return;
        }
        if (key.return && branches.length > 0) {
          const current = Math.max(0, branches.findIndex((item) => item.id === controller.currentBranchId));
          const target = branches[current];
          if (target && target.id !== controller.currentBranchId) {
            void controller.switchBranch(String(target.id)).then(() => {
              setMessage(null);
              setOverlay(null);
            }).catch((error) => setMessage(error instanceof Error ? error.message : String(error)));
          }
        }
      } else if (overlay === 'evals' || overlay === 'eval-detail') {
        const cards = evaluationCards(controller.show);
        if (key.upArrow || key.downArrow) {
          if (cards.length > 0) {
            setSelectedEval((Math.max(0, selectedEval) + (key.downArrow ? 1 : -1) + cards.length) % cards.length);
          }
          return;
        }
        if (key.return && cards.length > 0) {
          const card = cards[Math.min(selectedEval, cards.length - 1)]!;
          if (card.canStart) {
            const action = card.canRetry ? controller.retryEvaluation(card.evaluationId) : controller.startEvaluation(card.evaluationId);
            void action.then(() => setMessage('评估运行中…')).catch((error) => setMessage(error instanceof Error ? error.message : String(error)));
          } else {
            setOverlay('eval-detail');
          }
        }
      } else if (overlay === 'theme') {
        if (key.return) setOverlay(null);
      }
    }
  };

  const handleSessionInput = (input: string, key: Parameters<Parameters<typeof useInput>[0]>[1]) => {
    if (overlay) {
      sessionOverlayInput(input, key);
      return;
    }
    if (controller.running) {
      if (key.escape || (key.ctrl && input === 'c')) {
        setMessage('正在取消…');
        void controller.cancel();
        return;
      }
      if (key.return && !key.shift) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消当前轮次');
        return;
      }
    }
    if ((key.ctrl && input === 'c') || input === '\u0003') {
      if (controller.running) {
        setMessage('正在取消…');
        void controller.cancel();
        return;
      }
      if (draft.trim()) {
        setDraft('');
        setExitArmed(false);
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
    if (key.escape) {
      return;
    }
    if (key.tab) {
      setOverlay('branch');
      return;
    }
    if (key.ctrl && input === 'b') {
      if (layoutInfo(columns, { panelOpen: sidebarOpen }).split) {
        const next = !sidebarOpen;
        setSidebarOpen(next);
        updatePref(prefsPath, 'sidebar_open', next, env);
        setMessage(next ? '评估侧栏已打开' : '评估侧栏已关闭');
      } else {
        setOverlay('evals');
      }
      return;
    }
    if (key.ctrl && input === 'e') {
      const total = projectTurns(controller.show).length;
      if (visibleTurns >= total) {
        setMessage('已显示全部轮次');
      } else {
        setVisibleTurns((value) => Math.min(total, value + tailTurns));
        setMessage(`已加载更早轮次（显示 ${Math.min(total, visibleTurns + tailTurns)}/${total}）`);
      }
      return;
    }
    if (key.ctrl && input === 'o') {
      setExpandedTools((value) => {
        setMessage(!value ? '已展开工具详情' : '已折叠工具详情');
        return !value;
      });
      return;
    }
    if (key.ctrl && input === 'r') {
      if (controller.running) {
        setMessage('正在运行；按 Esc 或 Ctrl+C 取消后再刷新');
        return;
      }
      void controller.refresh().then(() => {
        setMessage(controller.lastError ?? null);
      }).catch((error) => setMessage(error instanceof Error ? error.message : String(error)));
      return;
    }
    if (input === '?') {
      setOverlay('help');
      return;
    }
    if (key.backspace) {
      setDraft((value) => value.slice(0, -1));
      return;
    }
    if (input === '\n' || (key.return && key.shift)) {
      if (!controller.running) setDraft((value) => `${value}\n`);
      return;
    }
    if (key.return) {
      if (controller.running) return;
      const text = draft;
      if (!text.trim()) return;
      if (handleSlashCommand(text.trim())) return;
      setDraft('');
      setExitArmed(false);
      setMessage(null);
      void controller.send(text).catch((error) => setMessage(error instanceof Error ? error.message : String(error)));
      return;
    }
    if (!key.ctrl && !key.meta && input) {
      setDraft((value) => value + input);
      setExitArmed(false);
    }
  };

  useInput((input, key) => {
    if (prototype) {
      if (key.escape || input === 'q') app.exit();
      return;
    }
    if (overlay) {
      handleOverlayInput(input, key);
      return;
    }
    if (screen === 'home') {
      handleHomeInput(input, key);
    } else {
      handleSessionInput(input, key);
    }
  });

  if (prototype) {
    return (
      <Box flexDirection="column" width={columns}>
        <Header lines={['α AlphaX · 执行日志原型', '演示数据']} theme={uiTheme} />
        <Text color={uiTheme.colors.ink}>执行工作区原型已迁移到 TypeScript TUI。</Text>
        <Text color={uiTheme.colors.muted}>按 Esc 或 q 退出。</Text>
      </Box>
    );
  }

  const width = columnsProp ?? windowSize.columns ?? 80;
  if (overlay === 'new') {
    return (
      <Box flexDirection="column" width={columns}>
        {screen === 'session' ? (
          <Header
            lines={[
              truncateDisplay(
                `α AlphaX · ${String(controller.show?.scope?.universe ?? '')} · as_of ${String(controller.show?.scope?.as_of ?? '')}`,
                Math.max(8, columns - 4),
              ),
            ]}
            theme={uiTheme}
          />
        ) : (
          <Header lines={['α AlphaX 研究会话', `存储：${store}`]} theme={uiTheme} />
        )}
        <Box justifyContent="center">
          <NewSessionScreen
            values={newValues}
            fieldIndex={newField}
            error={newError}
            columns={columns}
            theme={uiTheme}
          />
        </Box>
      </Box>
    );
  }

  if (overlay === 'help') {
    return (
      <Box flexDirection="column" width={columns}>
        <Box justifyContent="center">
          <HelpScreen columns={columns} theme={uiTheme} />
        </Box>
      </Box>
    );
  }

  if (overlay === 'branch' || overlay === 'theme' || overlay === 'evals' || overlay === 'eval-detail') {
    const branches = (controller.show?.branches ?? []) as unknown as Array<Record<string, unknown>>;
    const cards = evaluationCards(controller.show);
    const selectedCard = cards[Math.min(selectedEval, Math.max(0, cards.length - 1))];
    return (
      <Box flexDirection="column" width={columns}>
        <Box justifyContent="center">
          {overlay === 'branch' ? (
            <Box flexDirection="column" borderStyle="round" borderColor={uiTheme.colors.accent} paddingX={1} width={Math.min(columns, 78)}>
              <Text color={uiTheme.colors.accent} bold>分支</Text>
              {branches.map((branch, index) => (
                <Text key={String(branch.id)} color={branch.id === controller.currentBranchId ? uiTheme.colors.accent : uiTheme.colors.ink}>
                  {branch.id === controller.currentBranchId ? '› ' : '  '}
                  {String(branch.name ?? branch.id)} ({String(branch.id).slice(0, 8)}) · head {String(branch.head_turn_id ?? '')}
                </Text>
              ))}
              <Text color={uiTheme.colors.muted}>↑/↓ 选择分支 · Enter 切换 · Esc 关闭</Text>
            </Box>
          ) : null}
          {overlay === 'theme' ? (
            <Box flexDirection="column" borderStyle="round" borderColor={uiTheme.colors.accent} paddingX={1} width={Math.min(columns, 78)}>
              <Text color={uiTheme.colors.accent} bold>主题</Text>
              {['alpha-night', 'alpha-day', 'ansi', 'auto'].map((name) => (
                <Text key={name} color={name === uiTheme.name ? uiTheme.colors.accent : uiTheme.colors.ink}>
                  {name === uiTheme.name ? '› ' : '  '}
                  {name}
                </Text>
              ))}
              <Text color={uiTheme.colors.muted}>↑/↓ 选择 · Enter 应用 · Esc 取消</Text>
            </Box>
          ) : null}
          {overlay === 'evals' || overlay === 'eval-detail' ? (
            <Box flexDirection="column" borderStyle="round" borderColor={uiTheme.colors.accent} paddingX={1} width={Math.min(columns, 78)}>
              <Text color={uiTheme.colors.accent} bold>{overlay === 'eval-detail' ? '配对评估详情' : '配对评估'}</Text>
              {overlay === 'eval-detail' && selectedCard ? (
                <>
                  <Text color={uiTheme.colors.ink}>评估 ID：{selectedCard.evaluationId}</Text>
                  <Text color={uiTheme.colors.ink}>状态：{selectedCard.status} · 尝试 {selectedCard.attempts}</Text>
                  {selectedCard.unavailable ? (
                    <Text color={uiTheme.colors.warning}>结果不可用：{selectedCard.reason ?? '评估产物缺失'}</Text>
                  ) : selectedCard.reason ? (
                    <Text color={uiTheme.colors.warning}>原因：{selectedCard.reason}</Text>
                  ) : null}
                  <Text color={uiTheme.colors.muted}>对照表达式：{selectedCard.control}</Text>
                  <Text color={uiTheme.colors.muted}>变体表达式：{selectedCard.variant}</Text>
                  <Text color={uiTheme.colors.muted}>1d 配对样本：{String(selectedCard.horizons['1d'].pairedRows ?? '不可用')} 行</Text>
                  <Text color={uiTheme.colors.muted}>5d 配对样本：{String(selectedCard.horizons['5d'].pairedRows ?? '不可用')} 行</Text>
                  <Text color={uiTheme.colors.muted}>Esc / Enter 关闭</Text>
                </>
              ) : (
                <>
                  {cards.length === 0 ? <Text color={uiTheme.colors.muted}>暂无配对评估</Text> : null}
                  {cards.map((card, index) => (
                    <Box key={card.evaluationId} flexDirection="column">
                      <Text color={index === selectedEval ? uiTheme.colors.accent : uiTheme.colors.ink}>
                        {index === selectedEval ? '› ' : '  '}
                        {card.evaluationId.slice(0, 12)} · {card.status} · 尝试 {card.attempts}
                      </Text>
                      {card.unavailable ? (
                        <Text color={uiTheme.colors.warning}>   结果不可用：{card.reason ?? '评估产物缺失'}</Text>
                      ) : card.reason ? (
                        <Text color={uiTheme.colors.warning}>   原因：{card.reason}</Text>
                      ) : null}
                      <Text color={uiTheme.colors.muted}>   对照：{card.control}</Text>
                      <Text color={uiTheme.colors.muted}>   变体：{card.variant}</Text>
                    </Box>
                  ))}
                  <Text color={uiTheme.colors.muted}>↑/↓ 选择 · Enter 启动/重试或查看详情 · Esc 关闭</Text>
                </>
              )}
            </Box>
          ) : null}
        </Box>
      </Box>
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
        theme={uiTheme}
      />
    );
  }

  return (
    <SessionScreen
      controller={controller}
      theme={uiTheme}
      columns={width}
      draft={draft}
      message={message}
      visibleTurns={visibleTurns}
      expandedTools={expandedTools}
      sidebarOpen={sidebarOpen}
      selectedEval={selectedEval}
      overlayOpen={false}
    />
  );
}
