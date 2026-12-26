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

export type ExperimentPlanStatus =
  | 'awaiting_confirmation'
  | 'approved'
  | 'rejected'
  | 'superseded'
  | 'stale';

export type ExperimentRunStatus =
  | 'idle'
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled';

export type ExperimentCheckState = 'checked' | 'warning' | 'failed' | 'pending' | 'unverified';

export interface ResearchProtocol {
  market: string;
  universe: string;
  as_of: string;
  train_start: string;
  train_end: string;
  validation: { start: string; end: string } | null;
  prediction_horizons: string[];
  metrics: string[];
  primary_metric: { horizon: string; metric: string; role: string };
  control_text: string;
  variant_text: string;
  falsification_criteria: string;
  notes: string | null;
  control?: unknown;
  variant?: unknown;
}

export interface ResearchPlan {
  revision: number;
  plan_id: string;
  state: ExperimentPlanStatus;
  hypothesis: string;
  protocol: ResearchProtocol;
  plan_fingerprint: string;
  config_fingerprint: string;
  dataset_fingerprint: string;
  code_version: string | null;
  created_at: string;
  approved_at: string | null;
  created_from: string;
  notes?: string | null;
  scope_snapshot?: Record<string, unknown>;
}

export type ResearchPlanRevision = Omit<ResearchPlan, 'protocol' | 'scope_snapshot'>;

export interface ExperimentPrimaryMetric {
  label: string;
  value: number | null;
  text: string;
}

export interface ExperimentSummary {
  id: string;
  title: string;
  parent_experiment_id: string | null;
  plan_status: ExperimentPlanStatus;
  run_status: ExperimentRunStatus;
  stage: string;
  primary_metric: ExperimentPrimaryMetric | null;
  active_revision: number;
  config_fingerprint: string | null;
  dataset_fingerprint: string | null;
  code_version: string | null;
  source_session_id: string | null;
  source_branch_id: string | null;
  source_turn_id: number | null;
  created_at: string;
  updated_at: string;
  duplicate_of: string | null;
}

export interface ExperimentEvidence {
  experiment_id: string;
  plan_revision: number;
  plan_fingerprint: string;
  config_fingerprint: string;
  session_id: string;
  evaluation_id: string;
  evidence_kind: string;
  created_at: string;
  status: string;
  reason: string | null;
  attempts: number | null;
  result: Record<string, unknown> | null;
}

export interface ExperimentArtifact {
  artifact_id: string;
  kind: string;
  path: string;
  sha256: string | null;
  created_at: string;
}

export interface ExperimentCheck {
  name: string;
  state: ExperimentCheckState;
  detail: string;
  evidence: Record<string, unknown>;
}

export interface ExperimentDetail extends ExperimentSummary {
  active_plan_id: string | null;
  evaluation_config: Record<string, unknown> | null;
  created_by: string;
  active_plan: ResearchPlan | null;
  revisions: ResearchPlanRevision[];
  evidence: ExperimentEvidence[];
  artifacts: ExperimentArtifact[];
  checks: ExperimentCheck[];
}

export interface ExperimentComparisonRow {
  field: string;
  label?: string;
  base: unknown;
  current: unknown;
  delta?: unknown;
  changed: boolean;
}

export interface ExperimentComparisonProjection extends ExperimentSummary {
  hypothesis: string | null;
  protocol: Omit<ResearchProtocol, 'control' | 'variant'> | null;
  windows: {
    train: [string | null, string | null];
    validation: { start: string; end: string } | null;
  } | null;
  primary_metric_spec: ResearchProtocol['primary_metric'] | null;
  plan_fingerprint: string | null;
  evidence_count: number;
  checks: ExperimentCheck[];
}

export interface ExperimentComparison {
  base: ExperimentComparisonProjection;
  current: ExperimentComparisonProjection;
  diff: ExperimentComparisonRow[];
  rows: ExperimentComparisonRow[];
}
