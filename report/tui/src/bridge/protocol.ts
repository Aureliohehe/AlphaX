export interface BridgeErrorPayload {
  code: string;
  message: string;
}

export interface BridgeRequest {
  id: string;
  method: string;
  params?: Record<string, unknown>;
}

export interface BridgeResponse<T = unknown> {
  id: string;
  ok: boolean;
  result?: T;
  error?: BridgeErrorPayload;
}

export interface TurnResult {
  status: string;
  reason?: string | null;
  answer?: string | null;
  request_id?: string;
  messages?: unknown[];
  model_calls?: number;
  tool_calls?: number;
  [key: string]: unknown;
}

export interface BranchRecord {
  id: string;
  name: string;
  head_turn_id: number | null;
  fork_turn_id?: number | null;
  source_branch_id?: string | null;
  created_at?: string;
}

export interface ToolEvent {
  id: number;
  kind: string;
  data: Record<string, unknown>;
}

export interface TurnRecord {
  id: number;
  prompt: string;
  answer?: string | null;
  status: string;
  reason?: string | null;
  messages?: unknown[];
  events?: ToolEvent[];
  [key: string]: unknown;
}

export interface EvaluationRecord {
  evaluation_id: string;
  status: string;
  attempts: number;
  reason?: string | null;
  pair: Record<string, unknown>;
  result?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface ShowData {
  id: string;
  branch: BranchRecord;
  branches: BranchRecord[];
  scope: Record<string, unknown>;
  model: Record<string, unknown>;
  turns: TurnRecord[];
  evaluations: EvaluationRecord[];
  compaction?: unknown;
  created_at?: string;
  [key: string]: unknown;
}

export interface NavResult {
  show: ShowData | null;
  externalBusy?: boolean;
  lastError?: string | null;
}

export interface CreateResult extends NavResult {
  sessionId: string;
}

export interface ForkResult extends NavResult {
  branch: BranchRecord;
}

export type BridgeEvent =
  | { event: 'agent_event'; requestId: string; kind: string; data: Record<string, unknown> }
  | { event: 'turn_finished'; requestId: string; result: TurnResult }
  | { event: 'turn_failed'; requestId: string; error: string }
  | { event: 'evaluation_finished'; evaluationId: string; result: EvaluationRecord }
  | { event: 'evaluation_failed'; evaluationId: string; error: string };

export interface SendResult {
  requestId: string;
}

export interface EvaluationStartResult {
  evaluationId: string;
}

export interface ListSessionsParams {
  query?: string;
}

export interface CreateSessionParams {
  config: Record<string, unknown>;
  baseDir: string;
  model: { name: string; baseUrl?: string };
}
