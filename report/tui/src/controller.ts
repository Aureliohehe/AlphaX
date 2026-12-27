import { randomUUID } from 'node:crypto';
import type {
  BridgeEvent,
  CreateResult,
  CreateSessionParams,
  EvaluationRecord,
  EvaluationStartResult,
  ExperimentComparison,
  ExperimentComparisonRow,
  ExperimentDetail,
  ExperimentSummary,
  ForkResult,
  NavResult,
  SendResult,
  ShowData,
  TurnResult,
} from './bridge/protocol.js';
import { LiveTurn, applyLiveEvent, liveText } from './view.js';

export class ControllerError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = 'ControllerError';
    this.code = code;
  }
}

export interface BridgeLike {
  onEvent(handler: (event: BridgeEvent) => void): () => void;
  request<T = unknown>(method: string, params?: Record<string, unknown>): Promise<T>;
  close(timeoutMs?: number): Promise<void>;
}

export interface ControllerUpdate {
  type: 'state' | 'agent_event' | 'turn_finished' | 'turn_failed' | 'evaluation_finished' | 'evaluation_failed';
  event?: BridgeEvent;
}

export class TuiController {
  readonly bridge: BridgeLike;
  currentSessionId: string | null = null;
  currentBranchId: string | null = null;
  show: ShowData | null = null;
  activeRequestId: string | null = null;
  activePrompt: string | null = null;
  activeEvaluationId: string | null = null;
  lastError: string | null = null;
  externalBusy = false;
  running = false;
  cancelling = false;
  evaluationRunning = false;
  closed = false;
  live: LiveTurn | null = null;
  private readonly requestIdFactory: () => string;
  private readonly listeners = new Set<(update: ControllerUpdate) => void>();
  private readonly unsubscribeBridge: () => void;
  private pending: Promise<void> = Promise.resolve();

  constructor(bridge: BridgeLike, options: { requestIdFactory?: () => string } = {}) {
    this.bridge = bridge;
    this.requestIdFactory = options.requestIdFactory ?? (() => randomUUID());
    this.unsubscribeBridge = bridge.onEvent((event) => this.handleEvent(event));
  }

  get liveText(): string {
    return this.live ? liveText(this.live) : '';
  }

  subscribe(listener: (update: ControllerUpdate) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private notify(update: ControllerUpdate = { type: 'state' }): void {
    for (const listener of this.listeners) {
      listener(update);
    }
  }

  private applyNav(result: NavResult): ShowData | null {
    if (result.show !== undefined) {
      this.show = result.show;
      if (result.show?.branch?.id) {
        this.currentBranchId = result.show.branch.id;
      }
    }
    if (result.externalBusy !== undefined) {
      this.externalBusy = Boolean(result.externalBusy);
    }
    if (result.lastError !== undefined) {
      this.lastError = result.lastError ?? null;
    }
    this.notify();
    return this.show;
  }

  async listSessions(query = ''): Promise<Array<Record<string, unknown>>> {
    const sessions = await this.bridge.request<Array<Record<string, unknown>>>('list_sessions', { query });
    return sessions ?? [];
  }

  async createSession(config: Record<string, unknown>, baseDir: string, model: { name: string; baseUrl?: string }): Promise<string> {
    const params: Record<string, unknown> = { config, baseDir, model };
    const result = await this.bridge.request<CreateResult>('create_session', params);
    this.currentSessionId = result.sessionId;
    this.lastError = null;
    this.applyNav(result);
    return result.sessionId;
  }

  async openSession(sessionId: string, branchId?: string): Promise<ShowData> {
    if (this.running && (sessionId !== this.currentSessionId || (branchId ?? 'main') !== (this.currentBranchId ?? 'main'))) {
      throw new ControllerError('busy', 'A research turn is still running; cancel or wait before switching sessions or branches');
    }
    const result = await this.bridge.request<NavResult>('open_session', { sessionId, branchId });
    this.currentSessionId = sessionId;
    this.lastError = null;
    const show = this.applyNav(result);
    if (!show) {
      throw new ControllerError('invalid_state', 'The bridge did not return session data');
    }
    return show;
  }

  async refresh(): Promise<ShowData | null> {
    if (this.running && this.activeRequestId !== null) {
      // Bridge deliberately exposes snapshots while a turn runs; refresh still returns current state.
    }
    const result = await this.bridge.request<NavResult>('refresh', {});
    return this.applyNav(result);
  }

  async switchBranch(branchId: string): Promise<ShowData> {
    if (this.running) {
      throw new ControllerError('busy', 'A research turn is still running; cancel or wait before switching branches');
    }
    if (!this.currentSessionId) {
      throw new ControllerError('invalid_state', 'Open a research session first');
    }
    const result = await this.bridge.request<NavResult>('switch_branch', { branchId });
    const show = this.applyNav(result);
    if (!show) {
      throw new ControllerError('invalid_state', 'The bridge did not return session data');
    }
    return show;
  }

  async forkBranch(fromTurnId: number, name?: string): Promise<Record<string, unknown>> {
    if (this.running) {
      throw new ControllerError('busy', 'A research turn is still running; cancel or wait before creating a branch');
    }
    if (!this.currentSessionId) {
      throw new ControllerError('invalid_state', 'Open a research session first');
    }
    const result = await this.bridge.request<ForkResult>('fork_branch', { fromTurnId, name });
    this.applyNav(result);
    this.currentBranchId = result.show?.branch?.id ?? result.branch?.id ?? this.currentBranchId;
    this.notify();
    return result.branch as unknown as Record<string, unknown>;
  }

  async send(prompt: string, requestId?: string): Promise<string> {
    if (this.closed) {
      throw new ControllerError('invalid_state', 'The TUI controller is closed');
    }
    if (!this.currentSessionId) {
      throw new ControllerError('invalid_state', 'Open or create a research session first');
    }
    if (this.running) {
      throw new ControllerError('busy', 'A research turn is still running; cancel or wait before sending another message');
    }
    if (!prompt.trim()) {
      throw new Error('Provide a non-empty research message');
    }
    const identifier = requestId ?? this.requestIdFactory();
    this.running = true;
    this.cancelling = false;
    this.activeRequestId = identifier;
    this.activePrompt = prompt;
    this.live = new LiveTurn(prompt);
    this.lastError = null;
    this.notify();
    try {
      const result = await this.bridge.request<SendResult>('send', { prompt, requestId: identifier });
      const activeId = result.requestId ?? identifier;
      this.activeRequestId = activeId;
      this.notify();
      return activeId;
    } catch (error) {
      this.running = false;
      this.cancelling = false;
      this.activeRequestId = null;
      this.activePrompt = null;
      this.live = null;
      this.notify();
      throw error;
    }
  }

  async cancel(): Promise<boolean> {
    if (!this.running) {
      return false;
    }
    this.cancelling = true;
    this.notify();
    const result = await this.bridge.request<{ cancelled: boolean }>('cancel', {});
    if (!result?.cancelled) {
      this.cancelling = false;
      this.notify();
    }
    return Boolean(result?.cancelled);
  }

  async startEvaluation(evaluationId: string): Promise<string> {
    if (this.closed) {
      throw new ControllerError('invalid_state', 'The TUI controller is closed');
    }
    if (!this.currentSessionId) {
      throw new ControllerError('invalid_state', 'Open a research session first');
    }
    if (this.evaluationRunning) {
      throw new ControllerError('busy', 'An evaluation is already running; wait for it to finish');
    }
    this.evaluationRunning = true;
    this.activeEvaluationId = evaluationId;
    this.lastError = null;
    this.notify();
    try {
      const result = await this.bridge.request<EvaluationStartResult>('start_evaluation', { evaluationId });
      return result.evaluationId ?? evaluationId;
    } catch (error) {
      this.evaluationRunning = false;
      this.activeEvaluationId = null;
      this.notify();
      throw error;
    }
  }

  async retryEvaluation(evaluationId: string): Promise<string> {
    if (this.evaluationRunning) {
      throw new ControllerError('busy', 'An evaluation is already running; wait for it to finish');
    }
    this.evaluationRunning = true;
    this.activeEvaluationId = evaluationId;
    this.lastError = null;
    this.notify();
    try {
      const result = await this.bridge.request<EvaluationStartResult>('retry_evaluation', { evaluationId });
      return result.evaluationId ?? evaluationId;
    } catch (error) {
      this.evaluationRunning = false;
      this.activeEvaluationId = null;
      this.notify();
      throw error;
    }
  }

  private requireNonEmptyText(value: unknown, label: string): string {
    if (typeof value !== 'string' || !value.trim()) {
      throw new ControllerError('invalid_argument', `${label} must be a non-empty string`);
    }
    return value;
  }

  private requirePositiveRevision(value: unknown, label: string): number {
    if (!Number.isInteger(value) || (value as number) <= 0) {
      throw new ControllerError('invalid_argument', `${label} must be a positive integer`);
    }
    return value as number;
  }

  async listExperiments(sessionId?: string): Promise<ExperimentSummary[]> {
    const params: Record<string, unknown> = {};
    if (sessionId !== undefined) {
      params.sessionId = this.requireNonEmptyText(sessionId, 'sessionId');
    }
    const experiments = await this.bridge.request<ExperimentSummary[]>('list_experiments', params);
    return experiments ?? [];
  }

  async getExperiment(experimentId: string): Promise<ExperimentDetail> {
    const id = this.requireNonEmptyText(experimentId, 'experimentId');
    return this.bridge.request<ExperimentDetail>('get_experiment', { experimentId: id });
  }

  async approvePlan(experimentId: string, revision: number): Promise<ExperimentDetail> {
    const id = this.requireNonEmptyText(experimentId, 'experimentId');
    const revisionNumber = this.requirePositiveRevision(revision, 'revision');
    const detail = await this.bridge.request<ExperimentDetail>('approve_plan', {
      experimentId: id,
      revision: revisionNumber,
    });
    this.notify();
    return detail;
  }

  async editPlan(
    experimentId: string,
    baseRevision: number,
    patch: Record<string, unknown>,
  ): Promise<ExperimentDetail> {
    const id = this.requireNonEmptyText(experimentId, 'experimentId');
    const revision = this.requirePositiveRevision(baseRevision, 'baseRevision');
    const detail = await this.bridge.request<ExperimentDetail>('edit_plan', {
      experimentId: id,
      baseRevision: revision,
      patch,
    });
    this.notify();
    return detail;
  }

  async rejectPlan(experimentId: string, revision: number): Promise<ExperimentDetail> {
    const id = this.requireNonEmptyText(experimentId, 'experimentId');
    const revisionNumber = this.requirePositiveRevision(revision, 'revision');
    const detail = await this.bridge.request<ExperimentDetail>('reject_plan', {
      experimentId: id,
      revision: revisionNumber,
    });
    this.notify();
    return detail;
  }

  async reproduceExperiment(experimentId: string, targetSessionId?: string): Promise<ExperimentDetail> {
    const id = this.requireNonEmptyText(experimentId, 'experimentId');
    const params: Record<string, unknown> = { experimentId: id };
    if (targetSessionId !== undefined) {
      params.targetSessionId = this.requireNonEmptyText(targetSessionId, 'targetSessionId');
    }
    const detail = await this.bridge.request<ExperimentDetail>('reproduce_experiment', params);
    this.notify();
    return detail;
  }

  async compareExperiments(experimentIds: [string, string]): Promise<ExperimentComparison> {
    if (
      !Array.isArray(experimentIds)
      || experimentIds.length !== 2
      || experimentIds.some((id) => typeof id !== 'string' || !id.trim())
    ) {
      throw new ControllerError('invalid_argument', 'experimentIds must contain two non-empty strings');
    }
    const result = await this.bridge.request<Omit<ExperimentComparison, 'diff' | 'rows'> & {
      diff?: ExperimentComparisonRow[];
      rows?: ExperimentComparisonRow[];
    }>('compare_experiments', { experimentIds: [experimentIds[0], experimentIds[1]] });
    const rows = result.rows ?? result.diff ?? [];
    return { ...result, diff: result.diff ?? rows, rows };
  }

  private handleEvent(event: BridgeEvent): void {
    if (event.event === 'agent_event') {
      if (event.requestId !== this.activeRequestId) {
        return;
      }
      if (!this.live) {
        this.live = new LiveTurn(this.activePrompt ?? '');
      }
      this.live = applyLiveEvent(this.live, event);
      this.notify({ type: 'agent_event', event });
      return;
    }
    if (event.event === 'turn_finished' || event.event === 'turn_failed') {
      if (event.requestId !== this.activeRequestId) {
        return;
      }
      const failure = event.event === 'turn_failed' ? event.error : null;
      const result = event.event === 'turn_finished' ? event.result : null;
      this.running = false;
      this.cancelling = false;
      if (failure) {
        this.lastError = failure;
      }
      this.pending = this.pending.then(async () => {
        try {
          await this.refresh();
        } catch (error) {
          this.lastError = error instanceof Error ? error.message : String(error);
        }
        if (failure) {
          this.lastError = failure;
        }
        this.live = null;
        this.activeRequestId = null;
        this.activePrompt = null;
        this.notify({ type: event.event, event });
      });
      return;
    }
    if (event.event === 'evaluation_finished' || event.event === 'evaluation_failed') {
      this.evaluationRunning = false;
      if (event.event === 'evaluation_failed') {
        this.lastError = event.error;
      }
      this.pending = this.pending.then(async () => {
        try {
          await this.refresh();
        } catch (error) {
          if (!this.lastError) {
            this.lastError = error instanceof Error ? error.message : String(error);
          }
        }
        if (event.event === 'evaluation_failed') {
          this.lastError = event.error;
        }
        this.activeEvaluationId = null;
        this.notify({ type: event.event, event });
      });
    }
  }

  async waitForIdle(): Promise<void> {
    await this.pending;
  }

  async close(timeoutMs = 2000): Promise<void> {
    if (this.closed) {
      return;
    }
    this.closed = true;
    this.unsubscribeBridge();
    await this.bridge.close(timeoutMs);
  }
}
