export type IncidentSource = "github_actions" | "monitoring" | "github_issue" | "manual";
export type InvestigationOutcome = "completed" | "inconclusive" | "failed";
export type ConfidenceLevel = "high" | "medium" | "low" | "none";
export type ApprovalStatus = "pending" | "approved" | "edited" | "rejected";
export type InvestigationStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "approved"
  | "edited"
  | "rejected"
  | "published"
  | "inconclusive"
  | "failed";

export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
}

export interface StackFrame {
  file_path: string;
  line_number: number;
  function_name: string | null;
  code_line: string | null;
}

export interface ParsedIncident {
  parser_version: string;
  service: string;
  repo: string | null;
  commit_sha: string | null;
  run_id: string | null;
  error_category: string;
  error_type: string | null;
  error_message: string;
  primary_file: string | null;
  primary_line: number | null;
  stack_frames: StackFrame[];
  missing_dependency: string | null;
  missing_env_key: string | null;
  first_timestamp: string | null;
  last_timestamp: string | null;
  ci_error_lines: string[];
  parse_status: "parsed" | "partial" | "empty";
  truncated: boolean;
  warnings: string[];
  raw_log_line_count: number;
  raw_log_sha256: string | null;
}

export interface IncidentCreatePayload {
  source: IncidentSource;
  service: string;
  summary?: string;
  error_message: string;
  raw_log?: string;
  repo?: string;
  commit_sha?: string;
  run_id?: string;
}

export interface IncidentRecord {
  incident_id: string;
  dedupe_key: string;
  source: IncidentSource;
  status: string;
  service: string;
  summary: string | null;
  error_message: string;
  raw_log: string | null;
  repo: string | null;
  commit_sha: string | null;
  run_id: string | null;
  external_id: string | null;
  occurred_at: string | null;
  received_at: string;
  parsed: ParsedIncident;
}

export interface IncidentSubmitResponse {
  incident_id: string;
  status: string;
  duplicate: boolean;
  source: IncidentSource;
  service: string;
  error_category: string;
  parse_status: string;
  received_at: string;
}

export interface EvidenceItem {
  id: string;
  source: "github" | "logs" | "health" | "config" | "docs";
  artifact: string;
  summary: string;
  supports: string[];
  refutes: string[];
  excerpt_redacted: string | null;
  timestamp: string;
}

export interface HypothesisItem {
  id: string;
  rank: number;
  claim: string;
  falsifier: string;
  suggested_tool: string;
  suggested_args: Record<string, string>;
  status: "open" | "supported" | "refuted" | "inconclusive";
  supporting_evidence_ids: string[];
  refuting_evidence_ids: string[];
}

export interface ToolCallRecord {
  tool_name: string;
  args_hash: string;
  status: "ok" | "error" | "blocked_duplicate" | "blocked_budget";
  duration_ms: number;
  artifact: string;
  summary: string;
}

export interface InvestigationReport {
  summary: string;
  outcome: InvestigationOutcome;
  confidence: ConfidenceLevel;
  proposed_root_cause: string | null;
  timeline: string[];
  evidence_items: EvidenceItem[];
  refuted_hypotheses: string[];
  open_hypotheses: string[];
  documentation_note: string;
  suggested_next_step: string;
  limitations: string[];
}

export interface InvestigationResult {
  investigation_id: string;
  incident_id: string;
  status: InvestigationStatus;
  outcome: InvestigationOutcome;
  confidence: ConfidenceLevel;
  approval_status: ApprovalStatus;
  reviewer_id: string | null;
  reviewer_feedback: string | null;
  rejection_count: number;
  version: number;
  iteration_count: number;
  tool_call_count: number;
  duplicate_call_count: number;
  token_count: number;
  estimated_cost_usd: number;
  budget_exhausted_reason: string | null;
  hypotheses: HypothesisItem[];
  evidence_log: EvidenceItem[];
  tool_history: ToolCallRecord[];
  report: InvestigationReport | null;
  final_report: InvestigationReport | null;
  publish_receipt: Record<string, string> | null;
  trace_events: string[];
  created_at: string;
  updated_at: string;
}

export interface ApprovalDecisionPayload {
  action: "approve" | "edit" | "reject";
  reviewer_id: string;
  feedback?: string;
  edited_report?: InvestigationReport;
  expected_version?: number;
  idempotency_key?: string;
}

export interface ApprovalDecisionResponse {
  investigation_id: string;
  action: "approve" | "edit" | "reject";
  status: InvestigationStatus;
  approval_status: ApprovalStatus;
  reviewer_id: string;
  duplicate_request: boolean;
  publish_status: "pending" | "published" | "skipped" | "failed";
  publish_receipt: Record<string, string> | null;
  rejection_count: number;
  version: number;
  final_report: InvestigationReport | null;
  updated_at: string;
}

export interface AuditLogEntry {
  id: string;
  event_type: string;
  actor: string;
  details: Record<string, unknown>;
  investigation_id: string | null;
  incident_id: string | null;
  created_at: string;
}

export interface IngestionSummary {
  docs_dir: string;
  total_chunks: number;
  added_or_updated: number;
  skipped_unchanged: number;
  removed_stale: number;
  backend: string;
}

export interface KnowledgeDocumentSummary {
  source_path: string;
  title: string;
  service: string;
  doc_type: string;
  date: string | null;
  chunk_count: number;
}

export interface RetrievedChunk {
  chunk_id: string;
  source_path: string;
  title: string;
  section: string;
  service: string;
  doc_type: string;
  date: string | null;
  content: string;
  score: number;
  vector_rank: number | null;
  bm25_rank: number | null;
}

export type EventProcessingStatus =
  | "received"
  | "queued"
  | "processed"
  | "duplicate"
  | "ignored"
  | "failed";

export interface IncomingEventRecord {
  event_id: string;
  source: string;
  event_type: string;
  repo_or_service: string;
  processing_status: EventProcessingStatus;
  failure_reason: string | null;
  incident_id: string | null;
  investigation_id: string | null;
  rule_id: string | null;
  summary: Record<string, unknown>;
  received_at: string;
}

export type AutomationEventSource = "github_actions" | "monitoring" | "github_issue" | "all";

export interface AutomationRuleRecord {
  id: string;
  name: string;
  enabled: boolean;
  event_source: AutomationEventSource;
  repo_or_service: string | null;
  action: "auto_investigate";
  last_status: string | null;
  last_investigation_id: string | null;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AutomationRuleCreatePayload {
  name: string;
  enabled: boolean;
  event_source: AutomationEventSource;
  repo_or_service?: string;
  action?: "auto_investigate";
}

export interface AutomationRuleUpdatePayload {
  name?: string;
  enabled?: boolean;
  event_source?: AutomationEventSource;
  repo_or_service?: string;
}

export interface IntegrationStatusItem {
  key: string;
  name: string;
  category: "vcs" | "observability" | "llm" | "database" | "webhooks" | "rag";
  status: "connected" | "configured" | "degraded" | "disconnected" | "disabled";
  summary: string;
  details: Record<string, string>;
}

export interface GitHubRepoValidateResponse {
  repo: string;
  accessible: boolean;
  commit_count_checked: number;
  latest_sha: string | null;
  error: string | null;
}

export interface DemoRepoStatusResponse {
  repo: string;
  repo_accessible: boolean;
  repo_error: string | null;
  latest_event: IncomingEventRecord | null;
  latest_ci_conclusion: string | null;
  latest_ci_run_url: string | null;
  latest_ci_run_id: string | null;
  latest_ci_sha: string | null;
  event_count: number;
  failed_investigation_count: number;
  latest_investigation_id: string | null;
  latest_investigation_status: string | null;
  latest_investigation_outcome: string | null;
  latest_investigation_summary: string | null;
}
