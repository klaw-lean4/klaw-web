export type TabId = "law-focus" | "cases" | "workers" | "pipeline" | "corpus" | "metrics";

export type GpuBackendOption = "auto" | "cuda" | "rocm" | "vulkan" | "wgpu" | "cpu";

export interface HealthStatus {
  ok: boolean;
  plane1_generation: number;
  snap_date: string;
  plane2_pg_enabled: boolean;
}

export interface LawVersion {
  mst: string;
  law_id: string;
  kind: string;
  level: string;
  name: string;
  promulgated: string | null;
  effective: string;
  valid: string;
  defect_count?: number;
  grade_counts?: Record<string, number>;
}

export interface GraphLawNode {
  law_id: string;
  name: string;
  level: string;
  kind: string;
  relation: "center" | "upstream" | "downstream" | string;
  defect_count: number;
  grade_counts: Record<string, number>;
}

export interface GraphLawEdge {
  from: string;
  to: string;
  relation: string;
  article_ref: string;
  has_defect: boolean;
  grade?: string;
  summary?: string;
}

export interface LawGraphResponse {
  center: GraphLawNode;
  nodes: GraphLawNode[];
  edges: GraphLawEdge[];
  total_neighbors: number;
  defective_neighbors: number;
}

export interface ArticleItem {
  mst: string;
  law_id: string;
  part: string;
  jo: number;
  jo_br: number;
  ord: number;
  title: string;
  text: string;
}

export interface VerifyFinding {
  id: string | number;
  snap_date: string;
  law_id: string;
  law_name?: string;
  peer_law_id?: string | null;
  finding_kind: string;
  grade: "A" | "B" | "C" | "M";
  lean_theorem: string;
  summary: string;
  art_a?: string;
  art_b?: string;
  merged_count?: number;
  places?: Array<{ law: string; law_id: string; art: string; quote: string }>;
  verdict?: string;
}

export interface FindingPlace {
  law: string;
  resolved_law_id: string;
  art: string;
  quote: string;
}

export interface FindingDetail extends Omit<VerifyFinding, "places"> {
  grade_label: string;
  places: FindingPlace[];
}

export interface ImpactClosureResponse {
  target_law_id: string;
  as_of: string | null;
  plane: "plane1_csr" | "plane2_pg";
  impacted_law_ids: string[];
}

export interface WorkerNode {
  worker_id?: string;
  worker: string;
  online: boolean;
  last_heartbeat_age_sec: number;
  cpu_pct: number;
  free_disk_gb: number;
  gpu: boolean;
  gpu_name?: string | null;
  gpu_backend?: string | null;
  gpu_busy: boolean;
  vram_free_mb: number;
  active_leases: number;
  completed_jobs: number;
  audit_pass_rate: number;
  last_seen?: number;
}

export interface RemoteJob {
  job_id: string;
  shard_id: string;
  batch_kind: "gpu_earley_batch" | "gpu_cyk_batch" | "gpu_norm_sat_batch" | "shard_verify";
  req_gpu: boolean;
  req_vram_mb: number;
  state: "queued" | "leased" | "running" | "completed" | "failed" | "cancelled";
  status?: string;
  worker?: string | null;
  attempts: number;
  audit_sampled?: boolean;
  updated_at: string;
}

export interface WorkersOverview {
  nodes: WorkerNode[];
  jobs: RemoteJob[];
  audit_sample_bps: number;
  determinism_failures: number;
  min_idle_vram_mb?: number;
  heartbeat_interval_sec?: number;
}

export interface WorkerHeartbeatInput {
  worker_id: string;
  gpu: boolean;
  gpu_name?: string;
  gpu_backend?: string;
  gpu_busy: boolean;
  vram_free_mb: number;
  cpu_pct: number;
  free_disk_gb: number;
}

export interface WorkerConfigInput {
  min_idle_vram_mb: number;
  heartbeat_interval_sec: number;
  audit_sample_bps: number;
}

export interface WorkerConfigResponse extends WorkerConfigInput {
  ok: boolean;
}

export interface PipelineStatus {
  plane1: {
    generation: number;
    snap_date: string;
    laws_count: number;
    articles_count: number;
    ir_units_count: number;
    csr_edges_count: number;
    packfile_ram_mb: number;
  };
  plane2: {
    pg_enabled: boolean;
    es_nori_enabled: boolean;
    temporal_routing: string;
  };
  gpu_engine: {
    wgpu_backend: string;
    dfa_tagger_active: boolean;
    earley_buckets: string[];
    norm_sat_atom_cap: number;
    lean_cert_theorem: string;
    check_buckets_total: number;
    check_buckets_ready: number;
  };
}

export interface ReviewDecision {
  id: string;
  law_id: string;
  finding_id?: string;
  verdict: "confirmed" | "false_positive" | "needs_discussion";
  note: string;
  reviewer: string;
  created_at: string;
}

export interface MetricsEndpointItem {
  endpoint: string;
  requests: number;
  errors: number;
  not_modified: number;
  avg_latency_us: number;
}

export interface MetricsSummary {
  uptime_sec: number;
  requests_total: number;
  errors_total: number;
  cache_304_hits: number;
  etag_hit_rate_pct: number;
  endpoints: MetricsEndpointItem[];
  psql_pool: {
    spawns: number;
    reuses: number;
    respawns: number;
    queries: number;
  };
  workers: {
    total: number;
    online: number;
    gpu_idle: number;
    queued_jobs: number;
    running_jobs: number;
  };
}

export interface CaseSummary {
  law_id: string;
  case_no: string;
  case_name: string;
  court: string;
  decided_on: string | null;
  judgment_type: string;
  case_type: string;
  holding_excerpt: string;
}

export interface CaseListResponse {
  total: number;
  items: CaseSummary[];
}

export interface CaseSection {
  title: string;
  text: string;
}

export interface CaseCitedLaw {
  law_id: string;
  name: string;
  kind: string;
  level: string;
}

export interface OmittedRelatedHint {
  kind: string;
  label: string;
  law_id: string;
  reason: string;
  excerpt: string;
}

export interface StatuteUsageCheck {
  raw_citation: string;
  resolved_law_id: string;
  law_name: string;
  article_label: string;
  status: "valid" | "defect_in_statute" | "missing_or_amended" | "unmatched_law";
  status_reason: string;
  article_excerpt: string;
  article_findings: VerifyFinding[];
  omitted_related: OmittedRelatedHint[];
}

export interface PeerCaseComparison {
  law_id: string;
  case_no: string;
  case_name: string;
  court: string;
  decided_on: string | null;
  outcome: "positive" | "negative" | "neutral";
  outcome_label: string;
  is_divergent: boolean;
  shared_citation: string;
  holding_excerpt: string;
}

export interface PeerComparisonGroup {
  shared_citation: string;
  law_name: string;
  same_outcome_count: number;
  divergent_outcome_count: number;
  peers: PeerCaseComparison[];
}

export interface CaseStatutoryAudit {
  overall_verdict: "all_valid" | "needs_attention" | "defect_or_divergence";
  this_case_outcome: "positive" | "negative" | "neutral";
  this_case_outcome_label: string;
  summary_counts: {
    cited_articles: number;
    valid_count: number;
    defect_or_missing_count: number;
    omitted_hint_count: number;
    divergent_peer_cases: number;
  };
  statute_checks: StatuteUsageCheck[];
  peer_comparisons: PeerComparisonGroup[];
}

export interface CaseDetail {
  law_id: string;
  case_no: string;
  case_name: string;
  court: string;
  decided_on: string | null;
  judgment_type: string;
  case_type: string;
  holding: string;
  cited_statutes: string;
  cited_cases: string;
  sections: CaseSection[];
  cited_laws: CaseCitedLaw[];
  findings: VerifyFinding[];
  statutory_audit?: CaseStatutoryAudit;
}

export interface BuildStage {
  name: string;
  state: "done" | "running" | "waiting" | "failed" | string;
  seconds: number | null;
  rc: number | null;
}

export interface BuildFailure {
  stage: string;
  rc: number;
  detail: string;
}

export interface BuildJob {
  name: string;
  snap: string | null;
  state: string;
  started_at: number | null;
  elapsed_sec: number;
  eta_sec: number | null;
  progress_pct: number | null;
  stages: BuildStage[];
  failures: BuildFailure[];
  log_tail: string;
}

export interface QueueJob {
  name: string;
  started_at: number | null;
  mem_used_gb: number | null;
  mem_limit_gb: number | null;
  cores: number | null;
  eta_sec: number | null;
}

export interface BuildsStatus {
  builds: BuildJob[];
  queue: { available: boolean; running: QueueJob[]; waiting: QueueJob[] };
  updated_at: number;
}
