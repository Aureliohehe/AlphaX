import type { EvaluationRecord, ShowData, TurnRecord } from './bridge/protocol.js';

const OSC = /(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?/g;
const STRING = /(?:\x1b[P^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c)?/g;
const CSI = /(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?/g;
const ESC = /\x1b[@-Z\\-_]?/g;
const CONTROL = /[\x00-\x08\x0b\x0c\x0d\x0e-\x1f\x7f-\x9f]/g;

export function sanitizeTerminalText(value: unknown): string {
  if (value === null || value === undefined) {
    return '';
  }
  return String(value)
    .replace(OSC, '')
    .replace(STRING, '')
    .replace(CSI, '')
    .replace(ESC, '')
    .replace(CONTROL, '');
}

export interface ToolCard {
  id: string;
  name: string;
  arguments: string;
  output: string | null;
  status: string;
}

export interface TokenTotals {
  prompt: number;
  completion: number;
  total: number;
}

export interface TurnView {
  turnId: number | null;
  prompt: string;
  answer: string | null;
  status: string;
  reason: string | null;
  startedAt: string | null;
  modelCalls: number | null;
  toolCalls: number | null;
  tokens: TokenTotals | null;
  tools: ToolCard[];
  compactions: Array<Record<string, unknown>>;
}

function encodeOutput(output: unknown): string | null {
  if (output === null || output === undefined) {
    return null;
  }
  if (typeof output === 'string') {
    return sanitizeTerminalText(output);
  }
  try {
    return sanitizeTerminalText(JSON.stringify(output, null, 2));
  } catch {
    return sanitizeTerminalText(String(output));
  }
}

function toolCards(events: Array<{ kind?: string; data?: Record<string, unknown> }>, terminalStatus?: string): ToolCard[] {
  const cards: ToolCard[] = [];
  const update = (card: ToolCard) => {
    const index = cards.findIndex((item) => item.id === card.id);
    if (index >= 0) {
      cards[index] = card;
    } else {
      cards.push(card);
    }
  };
  for (const event of events) {
    const kind = event.kind;
    const data = event.data ?? {};
    if (kind === 'tool_started') {
      update({
        id: sanitizeTerminalText(data.id ?? ''),
        name: sanitizeTerminalText(data.name ?? ''),
        arguments: sanitizeTerminalText(data.arguments ?? ''),
        output: null,
        status: 'running',
      });
    } else if (kind === 'tool_finished') {
      const id = sanitizeTerminalText(data.id ?? '');
      const existing = cards.find((card) => card.id === id);
      const output = data.output;
      const failed = typeof output === 'object' && output !== null && (output as Record<string, unknown>).ok === false;
      update({
        id,
        name: sanitizeTerminalText(data.name ?? ''),
        arguments: existing?.arguments ?? '',
        output: encodeOutput(output),
        status: failed ? 'failed' : 'completed',
      });
    }
  }
  if (terminalStatus && terminalStatus !== 'running') {
    return cards.map((card) => (card.status === 'running'
      ? { ...card, status: 'incomplete' }
      : card));
  }
  return cards;
}

function compactionEvents(events: Array<{ kind?: string; data?: Record<string, unknown> }>): Array<Record<string, unknown>> {
  return events
    .filter((event) => event.kind === 'context_compacted')
    .map((event) => {
      const data = event.data ?? {};
      return {
        through_turn_id: data.through_turn_id,
        covered_turns: data.covered_turns,
        mode: sanitizeTerminalText(data.mode ?? ''),
        usage: data.usage,
      };
    });
}

function finiteCount(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

function usageFromEvent(data: Record<string, unknown> | undefined): TokenTotals | null {
  if (!data || typeof data !== 'object') return null;
  const usage = data.usage;
  if (!usage || typeof usage !== 'object') return null;
  const record = usage as Record<string, unknown>;
  const prompt = finiteCount(record.prompt_tokens) ?? 0;
  const completion = finiteCount(record.completion_tokens) ?? 0;
  const total = finiteCount(record.total_tokens);
  if (total === null && prompt === 0 && completion === 0) return null;
  return { prompt, completion, total: total ?? prompt + completion };
}

function addTokens(current: TokenTotals | null, add: TokenTotals | null): TokenTotals | null {
  if (!add) return current;
  if (!current) return add;
  return {
    prompt: current.prompt + add.prompt,
    completion: current.completion + add.completion,
    total: current.total + add.total,
  };
}

function turnTokens(events: Array<{ kind?: string; data?: Record<string, unknown> }>): TokenTotals | null {
  let total: TokenTotals | null = null;
  for (const event of events) {
    if (event.kind === 'model_finished') {
      total = addTokens(total, usageFromEvent(event.data));
    }
  }
  return total;
}

export function projectTurns(show: ShowData | null | undefined): TurnView[] {
  const turns = show?.turns ?? [];
  return turns.map((turn: TurnRecord) => {
    const events = turn.events ?? [];
    const runFinished = [...events].reverse().find((event) => event.kind === 'run_finished')?.data;
    return {
      turnId: turn.id ?? null,
      prompt: sanitizeTerminalText(turn.prompt ?? ''),
      answer: turn.answer !== null && turn.answer !== undefined ? sanitizeTerminalText(turn.answer) : null,
      status: String(turn.status ?? ''),
      reason: turn.reason ? sanitizeTerminalText(turn.reason) : null,
      startedAt: typeof turn.started_at === 'string' ? turn.started_at : null,
      modelCalls: finiteCount(runFinished?.model_calls),
      toolCalls: finiteCount(runFinished?.tool_calls),
      tokens: turnTokens(events),
      tools: toolCards(events, turn.status),
      compactions: compactionEvents(events),
    };
  });
}

export class LiveTurn {
  prompt: string;
  sourceText: string;
  status: string;
  reason: string | null;
  tools: ToolCard[];
  compactions: Array<Record<string, unknown>>;
  modelCalls: number;
  toolCalls: number;
  tokens: TokenTotals | null;

  constructor(
    prompt: string,
    options: {
      sourceText?: string;
      status?: string;
      reason?: string | null;
      tools?: ToolCard[];
      compactions?: Array<Record<string, unknown>>;
      modelCalls?: number;
      toolCalls?: number;
      tokens?: TokenTotals | null;
    } = {},
  ) {
    this.prompt = prompt;
    this.sourceText = options.sourceText ?? '';
    this.status = options.status ?? 'running';
    this.reason = options.reason ?? null;
    this.tools = options.tools ?? [];
    this.compactions = options.compactions ?? [];
    this.modelCalls = options.modelCalls ?? 0;
    this.toolCalls = options.toolCalls ?? 0;
    this.tokens = options.tokens ?? null;
  }
}

export function liveText(live: LiveTurn): string {
  return sanitizeTerminalText(live.sourceText);
}

export function applyLiveEvent(
  live: LiveTurn,
  event: { kind: string; data?: Record<string, unknown> },
): LiveTurn {
  const kind = event.kind;
  const data = event.data ?? {};
  const copy = (patch: Partial<LiveTurn> = {}) => new LiveTurn(live.prompt, {
    sourceText: live.sourceText,
    status: live.status,
    reason: live.reason,
    tools: [...live.tools],
    compactions: [...live.compactions],
    modelCalls: live.modelCalls,
    toolCalls: live.toolCalls,
    tokens: live.tokens,
    ...patch,
  });
  if (kind === 'run_started') {
    return copy({ status: 'running', reason: null });
  }
  if (kind === 'model_started') {
    const number = data.number;
    return copy({ modelCalls: typeof number === 'number' ? Math.max(live.modelCalls, number) : live.modelCalls });
  }
  if (kind === 'model_finished') {
    return copy({ tokens: addTokens(live.tokens, usageFromEvent(data)) });
  }
  if (kind === 'text_delta') {
    return copy({ sourceText: live.sourceText + String(data.text ?? '') });
  }
  if (kind === 'tool_started') {
    const card: ToolCard = {
      id: sanitizeTerminalText(data.id ?? ''),
      name: sanitizeTerminalText(data.name ?? ''),
      arguments: sanitizeTerminalText(data.arguments ?? ''),
      output: null,
      status: 'running',
    };
    return copy({ tools: [...live.tools.filter((item) => item.id !== card.id), card] });
  }
  if (kind === 'tool_finished') {
    const id = sanitizeTerminalText(data.id ?? '');
    const existing = live.tools.find((item) => item.id === id);
    const output = data.output;
    const failed = typeof output === 'object' && output !== null && (output as Record<string, unknown>).ok === false;
    const card: ToolCard = {
      id,
      name: sanitizeTerminalText(data.name ?? existing?.name ?? ''),
      arguments: existing?.arguments ?? sanitizeTerminalText(data.arguments ?? ''),
      output: encodeOutput(output),
      status: failed ? 'failed' : 'completed',
    };
    const replaced = live.tools.some((item) => item.id === id);
    const tools = replaced
      ? live.tools.map((item) => (item.id === id ? card : item))
      : [...live.tools, card];
    return copy({ tools });
  }
  if (kind === 'context_compacted') {
    return copy({
      compactions: [...live.compactions, {
        through_turn_id: data.through_turn_id,
        covered_turns: data.covered_turns,
        mode: sanitizeTerminalText(data.mode ?? ''),
        usage: data.usage,
      }],
    });
  }
  if (kind === 'run_finished') {
    return copy({
      status: String(data.status ?? live.status),
      reason: data.reason ? sanitizeTerminalText(data.reason) : null,
      modelCalls: typeof data.model_calls === 'number' ? data.model_calls : live.modelCalls,
      toolCalls: typeof data.tool_calls === 'number' ? data.tool_calls : live.toolCalls,
    });
  }
  return copy();
}

export interface HorizonSummary {
  pairedRows: number | null;
  pairedSessions: number | null;
  control: Record<string, unknown> | null;
  variant: Record<string, unknown> | null;
  delta: Record<string, unknown> | null;
  reason: string | null;
}

export interface EvaluationCard {
  evaluationId: string;
  status: string;
  attempts: number;
  reason: string | null;
  control: string;
  variant: string;
  horizons: Record<'1d' | '5d', HorizonSummary>;
  unavailable: boolean;
  canStart: boolean;
  canRetry: boolean;
}

function renderPair(node: unknown): string {
  if (typeof node !== 'object' || node === null) {
    return sanitizeTerminalText(node);
  }
  const value = node as Record<string, unknown>;
  const op = String(value.op ?? '');
  if (op === 'feature') {
    return sanitizeTerminalText(value.feature ?? '');
  }
  if (['rank', 'negate', 'abs', 'log'].includes(op)) {
    const inner = renderPair(value.input);
    if (op === 'rank') return `rank(${inner})`;
    if (op === 'negate') return `-(${inner})`;
    return `${op}(${inner})`;
  }
  if (op.startsWith('ts_')) {
    if (op === 'ts_corr') {
      return `${op}(${renderPair(value.left)}, ${renderPair(value.right)}, ${value.window})`;
    }
    return `${op}(${sanitizeTerminalText(value.feature)}, ${value.window})`;
  }
  try {
    return sanitizeTerminalText(JSON.stringify(value, Object.keys(value).sort()));
  } catch {
    return sanitizeTerminalText(String(node));
  }
}

function horizon(result: Record<string, unknown> | null | undefined, name: '1d' | '5d'): HorizonSummary {
  const horizons = result?.horizons as Record<string, unknown> | undefined;
  const raw = horizons?.[name] as Record<string, unknown> | undefined;
  if (!raw || typeof raw !== 'object') {
    return { pairedRows: null, pairedSessions: null, control: null, variant: null, delta: null, reason: null };
  }
  const sample = (raw.sample ?? {}) as Record<string, unknown>;
  const roles = (raw.role as unknown) ?? raw;
  const controlRaw = (raw.control ?? {}) as Record<string, unknown>;
  const variantRaw = (raw.variant ?? {}) as Record<string, unknown>;
  const deltaRaw = (raw.variant_minus_control ?? {}) as Record<string, unknown>;
  const pick = (source: Record<string, unknown>) => ({
    rank_ic: source.rank_ic ?? null,
    rank_icir: source.rank_icir ?? null,
    turnover: source.turnover ?? null,
  });
  return {
    pairedRows: typeof sample.paired_rows === 'number' ? sample.paired_rows : null,
    pairedSessions: typeof sample.paired_sessions === 'number' ? sample.paired_sessions : null,
    control: pick(controlRaw),
    variant: pick(variantRaw),
    delta: pick(deltaRaw),
    reason: raw.reason ? sanitizeTerminalText(raw.reason) : null,
  };
}

export function evaluationCards(show: ShowData | null | undefined): EvaluationCard[] {
  return (show?.evaluations ?? []).map((item: EvaluationRecord) => {
    const status = String(item.status ?? '');
    const result = (typeof item.result === 'object' && item.result !== null ? item.result : null) as Record<string, unknown> | null;
    const unavailable = status === 'unavailable' || (status === 'completed' && result === null);
    const pair = (item.pair ?? {}) as Record<string, unknown>;
    return {
      evaluationId: String(item.evaluation_id ?? ''),
      status,
      attempts: Number(item.attempts ?? 0),
      reason: item.reason ? sanitizeTerminalText(item.reason) : null,
      control: renderPair(pair.control),
      variant: renderPair(pair.variant),
      horizons: { '1d': horizon(result, '1d'), '5d': horizon(result, '5d') },
      unavailable,
      canStart: ['queued', 'failed', 'interrupted'].includes(status) && !unavailable,
      canRetry: ['failed', 'interrupted'].includes(status) && !unavailable,
    };
  });
}

export interface SessionRow {
  sessionId: string;
  universe: string;
  asOf: string;
  createdAt: string;
  model: string;
  label: string;
  detail: string;
}

function compactTimestamp(value: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(value);
  return match ? `${match[1]} ${match[2]}` : value;
}

export function sessionRows(sessions: Array<Record<string, unknown>>): SessionRow[] {
  return sessions.map((session) => {
    const scope = (session.scope ?? {}) as Record<string, unknown>;
    const model = (session.model ?? {}) as Record<string, unknown>;
    const universe = sanitizeTerminalText(scope.universe ?? '');
    const asOf = sanitizeTerminalText(scope.as_of ?? '');
    const createdAt = sanitizeTerminalText(session.created_at ?? '');
    const sessionId = sanitizeTerminalText(session.id ?? '');
    const modelName = sanitizeTerminalText(model.name ?? '');
    return {
      sessionId,
      universe,
      asOf,
      createdAt,
      model: modelName,
      label: `${universe} · ${asOf} · ${compactTimestamp(createdAt)}`,
      detail: `${sessionId.slice(0, 8)} · ${modelName}`,
    };
  });
}

export function branchLabel(branch: Record<string, unknown>): string {
  const name = sanitizeTerminalText(branch.name ?? branch.id ?? 'main');
  const identifier = sanitizeTerminalText(branch.id ?? '');
  return identifier === '' || identifier === 'main' || name === identifier ? name : name;
}

export const SLASH_COMMANDS = [
  '/sessions', '/new', '/branch', '/evals', '/history', '/artifacts',
  '/refresh', '/cancel', '/theme', '/help', '/quit',
] as const;

export function parseSlashCommand(text: string): string | null {
  const stripped = text.trim();
  return (SLASH_COMMANDS as readonly string[]).includes(stripped) ? stripped : null;
}

export function statusLine(
  show: ShowData | null | undefined,
  options: {
    running: boolean;
    cancelling: boolean;
    live?: LiveTurn | null;
    message?: string | null;
    sidebarOpen?: boolean;
    columns?: number | null;
  },
): string {
  let branch = 'main';
  if (show?.branch) {
    branch = branchLabel(show.branch as unknown as Record<string, unknown>);
  }
  let state = '空闲';
  if (options.running) {
    state = options.cancelling ? '正在取消' : '运行中';
  }
  const modelCalls = options.live?.modelCalls ?? 0;
  const toolCalls = options.live?.toolCalls ?? 0;
  const parts = [state, `分支 ${branch}`, `模型调用 ${modelCalls} · 工具调用 ${toolCalls}`];
  if (options.sidebarOpen) {
    parts.push('评估侧栏开');
  }
  if (options.message) {
    parts.push(sanitizeTerminalText(options.message));
  }
  if (options.columns !== undefined && options.columns !== null && options.columns >= 56) {
    parts.push('? 帮助');
  }
  return parts.filter(Boolean).join(' · ');
}
