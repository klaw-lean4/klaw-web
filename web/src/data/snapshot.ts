import type {
  ArticleItem,
  CaseDetail,
  CaseSummary,
  GraphLawEdge,
  GraphLawNode,
  LawGraphResponse,
  LawVersion,
  MetricsSummary,
  PipelineStatus,
  ReviewDecision,
  VerifyFinding,
  WorkersOverview,
} from "../types";

export const SNAPSHOT_PIPELINE: PipelineStatus = {
  plane1: {
    generation: 14,
    snap_date: "2026-12-09",
    laws_count: 197500,
    articles_count: 2788020,
    ir_units_count: 10856700,
    csr_edges_count: 3072635,
    packfile_ram_mb: 512,
  },
  plane2: {
    pg_enabled: true,
    es_nori_enabled: true,
    temporal_routing: "Plane 1 CSR (최신) / Plane 2 PG17 daterange (과거 as_of)",
  },
  gpu_engine: {
    wgpu_backend: "wgpu / Vulkan + CUDA/ROCm 네이티브 커널",
    dfa_tagger_active: true,
    earley_buckets: ["6..16", "17..32", "33..63"],
    norm_sat_atom_cap: 64,
    lean_cert_theorem: "KLawC.Theories.ResolutionCert.checkRes_sound",
    check_buckets_total: 64,
    check_buckets_ready: 64,
  },
};

export const SNAPSHOT_LAWS: LawVersion[] = [
  {
    mst: "law:26120901",
    law_id: "law:001872",
    kind: "law",
    level: "법률",
    name: "약사법",
    promulgated: "2024-02-20",
    effective: "2024-08-21",
    valid: "[2024-08-21,)",
    defect_count: 1,
    grade_counts: { B: 1 },
  },
  {
    mst: "admrul:2000984",
    law_id: "admrul:2000984",
    kind: "admrul",
    level: "행정규칙",
    name: "국토교통부 부패신고 처리 및 신고자 보호 등에 관한 규정",
    promulgated: "2023-05-11",
    effective: "2023-05-11",
    valid: "[2023-05-11,)",
    defect_count: 1,
    grade_counts: { M: 1 },
  },
  {
    mst: "admrul:2083810",
    law_id: "admrul:2083810",
    kind: "admrul",
    level: "행정규칙",
    name: "강원지방우정청 CS강사 운영에 관한 지침",
    promulgated: "2022-09-01",
    effective: "2022-09-01",
    valid: "[2022-09-01,)",
    defect_count: 0,
    grade_counts: {},
  },
  {
    mst: "admrul:2099110",
    law_id: "admrul:2099110",
    kind: "admrul",
    level: "행정규칙",
    name: "문화유산 및 미술품 물납 심의에 관한 규정",
    promulgated: "2024-05-17",
    effective: "2024-05-17",
    valid: "[2024-05-17,)",
    defect_count: 1,
    grade_counts: { C: 1 },
  },
  {
    mst: "law:001245",
    law_id: "law:001245",
    kind: "law",
    level: "총리령·부령",
    name: "주류제조관리사에 관한 규칙",
    promulgated: "2021-03-16",
    effective: "2021-03-16",
    valid: "[2021-03-16,)",
    defect_count: 1,
    grade_counts: { A: 1 },
  },
  {
    mst: "ordin:388001",
    law_id: "ordin:388001",
    kind: "ordin",
    level: "자치법규",
    name: "고흥군 100원 택시 운행 및 이용주민 지원에 관한 조례",
    promulgated: "2024-01-05",
    effective: "2024-01-05",
    valid: "[2024-01-05,)",
    defect_count: 0,
    grade_counts: {},
  },
];

export const SNAPSHOT_ARTICLES: Record<string, ArticleItem[]> = {
  "law:001872": [
    {
      mst: "law:26120901",
      law_id: "law:001872",
      part: "본칙",
      jo: 21,
      jo_br: 2,
      ord: 0,
      title: "제21조의2(한약사의 개설 등)",
      text: "① 약사 또는 한약사가 아니면 약국을 개설할 수 없다. ② 이 법에 적합한 신고를 받은 경우에는 약국 개설등록을 수리하여야 한다.",
    },
    {
      mst: "law:26120901",
      law_id: "law:001872",
      part: "본칙",
      jo: 20,
      jo_br: 0,
      ord: 0,
      title: "제20조(약국 개설등록)",
      text: "① 약사 또는 한약사가 아니면 약국을 개설할 수 없다. ② 약국을 개설하려는 자는 보건복지부령으로 정하는 바에 따라 시장·군수·구청장에게 개설등록을 하여야 한다.",
    },
  ],
  "admrul:2000984": [
    {
      mst: "admrul:2000984",
      law_id: "admrul:2000984",
      part: "본칙",
      jo: 2,
      jo_br: 0,
      ord: 0,
      title: "제2조(정의)",
      text: "4. «공직자»란 국토교통부 소속 공무원 및 무기계약직 근로자 등 국토교통부 소속 모든 직원을 말한다. 7. «공직자»란 「부패방지 및 국민권익위원회의 설치와 운영에 관한 법률」 제2조제3호의 어느 하나에 해당하는 자를 말한다.",
    },
  ],
  "admrul:2099110": [
    {
      mst: "admrul:2099110",
      law_id: "admrul:2099110",
      part: "본칙",
      jo: 5,
      jo_br: 0,
      ord: 0,
      title: "제5조(물납 요청 등)",
      text: "① 국가유산청장은 제4조에 따른 심의·의결 결과 물납이 필요하다고 인정하는 경우 관할 세무서장에게 물납을 요청하여야 한다. ② 제1항에도 불구하고 다음 각 호의 어느 하나에 해당하는 경우에는 물납을 요청할 수 없다.",
    },
  ],
  "law:001245": [
    {
      mst: "law:001245",
      law_id: "law:001245",
      part: "본칙",
      jo: 5,
      jo_br: 0,
      ord: 0,
      title: "제5조(학과시험의 면제)",
      text: "「주세법」 제19조제6항 단서에 따라 학과시험을 면제받으려는 사람은 별지 서식의 신청서를 제출하여야 한다.",
    },
  ],
};

export const SNAPSHOT_FINDINGS: VerifyFinding[] = [
  {
    id: "정의불일치:2000984:제2조:공직자",
    snap_date: "2026-12-09",
    law_id: "admrul:2000984",
    law_name: "국토교통부 부패신고 처리 및 신고자 보호 등에 관한 규정",
    finding_kind: "정의 불일치",
    grade: "M",
    lean_theorem: "KLawC.Core.Defs.distinct_def_check",
    summary: "같은 조의 제4호와 제7호가 «공직자»를 서로 다른 문구로 정의한다.",
    verdict: "확인",
    places: [
      {
        law: "국토교통부 부패신고 처리 및 신고자 보호 등에 관한 규정",
        law_id: "2000984",
        art: "제2조 제4호",
        quote: "«공직자»란 국토교통부 소속 공무원 및 무기계약직 근로자 등 국토교통부 소속 모든 직원을 말한다.",
      },
      {
        law: "국토교통부 부패신고 처리 및 신고자 보호 등에 관한 규정",
        law_id: "2000984",
        art: "제2조 제7호",
        quote: "«공직자»란 「부패방지 및 국민권익위원회의 설치와 운영에 관한 법률」 제2조제3호의 어느 하나에 해당하는 자를 말한다.",
      },
    ],
  },
  {
    id: "충돌후보:2099110:제5조",
    snap_date: "2026-12-09",
    law_id: "admrul:2099110",
    law_name: "문화유산 및 미술품 물납 심의에 관한 규정",
    finding_kind: "규범 충돌 후보",
    grade: "C",
    lean_theorem: "KLawC.Theories.ResolutionCert.witness_clash",
    summary: "제5조 제1항의 물납 요청 의무와 제2항 각 호의 요청 금지 문구가 증인 상황에서 겹친다.",
    verdict: "확인",
  },
  {
    id: "인용결함:001245:제5조",
    snap_date: "2026-12-09",
    law_id: "law:001245",
    law_name: "주류제조관리사에 관한 규칙",
    peer_law_id: "law:주세법",
    finding_kind: "존재하지 않는 조·항 인용",
    grade: "A",
    lean_theorem: "KLawC.Core.Refs.Art.matches_false",
    summary: "규칙 제5조가 「주세법」 제19조제6항 단서를 인용하지만 「주세법」 제19조는 제5항까지만 존재한다.",
    verdict: "확인",
  },
  {
    id: "적합해소:001872:제21조의2",
    snap_date: "2026-12-09",
    law_id: "law:001872",
    law_name: "약사법",
    finding_kind: "적합 조건 해소",
    grade: "B",
    lean_theorem: "KLawC.Theories.Fit.fit_resolves_all",
    summary: "«이 법에 적합» 제약을 반영하면 모든 읽기·모든 상황에서 충돌이 없음을 Lean 4 커널이 증명.",
    verdict: "증명 완료",
  },
];

export const SNAPSHOT_WORKERS: WorkersOverview = {
  audit_sample_bps: 100,
  determinism_failures: 0,
  min_idle_vram_mb: 2048,
  heartbeat_interval_sec: 30,
  nodes: [
    {
      worker: "gpu-win-node-01",
      online: true,
      last_heartbeat_age_sec: 12,
      cpu_pct: 18.4,
      free_disk_gb: 214.5,
      gpu: true,
      gpu_busy: false,
      vram_free_mb: 5840,
      active_leases: 1,
      completed_jobs: 42,
      audit_pass_rate: 100.0,
    },
    {
      worker: "ubuntu-dev-cpu-02",
      online: true,
      last_heartbeat_age_sec: 27,
      cpu_pct: 41.2,
      free_disk_gb: 118.0,
      gpu: false,
      gpu_busy: false,
      vram_free_mb: 0,
      active_leases: 2,
      completed_jobs: 185,
      audit_pass_rate: 100.0,
    },
    {
      worker: "gpu-rocm-node-03",
      online: false,
      last_heartbeat_age_sec: 412,
      cpu_pct: 0,
      free_disk_gb: 95.2,
      gpu: true,
      gpu_busy: false,
      vram_free_mb: 8192,
      active_leases: 0,
      completed_jobs: 19,
      audit_pass_rate: 100.0,
    },
  ],
  jobs: [
    {
      job_id: "job-eb-20261216-01",
      shard_id: "law_p00_bucket16",
      batch_kind: "gpu_earley_batch",
      req_gpu: true,
      req_vram_mb: 1536,
      state: "leased",
      worker: "gpu-win-node-01",
      attempts: 1,
      audit_sampled: true,
      updated_at: "2026-12-16 13:55:12",
    },
    {
      job_id: "job-ns-20261216-02",
      shard_id: "admrul_sat64_T12",
      batch_kind: "gpu_norm_sat_batch",
      req_gpu: true,
      req_vram_mb: 1024,
      state: "queued",
      worker: null,
      attempts: 0,
      audit_sampled: false,
      updated_at: "2026-12-16 13:54:50",
    },
    {
      job_id: "job-cyk-20261216-03",
      shard_id: "ordin_p04_bucket32",
      batch_kind: "gpu_cyk_batch",
      req_gpu: true,
      req_vram_mb: 1280,
      state: "completed",
      worker: "gpu-win-node-01",
      attempts: 1,
      audit_sampled: true,
      updated_at: "2026-12-16 13:51:04",
    },
  ],
};

export const SNAPSHOT_REVIEWS: ReviewDecision[] = [
  {
    id: "rev-001",
    law_id: "admrul:2000984",
    finding_id: "정의불일치:2000984:제2조:공직자",
    verdict: "confirmed",
    note: "제2조 제4호와 제7호 원문 대조 완료 — 내부 직원 vs 외부법 준용 범위 차이 확인.",
    reviewer: "srain0626",
    created_at: "2026-12-12 18:20:00",
  },
];

export const SNAPSHOT_METRICS: MetricsSummary = {
  uptime_sec: 14820.4,
  requests_total: 4218,
  errors_total: 3,
  cache_304_hits: 1842,
  etag_hit_rate_pct: 43.67,
  endpoints: [
    { endpoint: "/v1/laws/{law_id}/articles", requests: 1420, errors: 0, not_modified: 780, avg_latency_us: 342.5 },
    { endpoint: "/v1/laws/{law_id}/impact", requests: 890, errors: 0, not_modified: 410, avg_latency_us: 615.2 },
    { endpoint: "/v1/laws/{law_id}", requests: 760, errors: 1, not_modified: 382, avg_latency_us: 198.4 },
    { endpoint: "/v1/findings", requests: 540, errors: 0, not_modified: 210, avg_latency_us: 488.9 },
    { endpoint: "/v1/laws/{law_id}/shortest-path", requests: 215, errors: 2, not_modified: 60, avg_latency_us: 890.1 },
    { endpoint: "/v1/health", requests: 185, errors: 0, not_modified: 0, avg_latency_us: 48.2 },
    { endpoint: "/v1/workers/stream", requests: 42, errors: 0, not_modified: 0, avg_latency_us: 125.0 },
    { endpoint: "/v1/metrics/summary", requests: 94, errors: 0, not_modified: 0, avg_latency_us: 162.8 },
    { endpoint: "/metrics", requests: 72, errors: 0, not_modified: 0, avg_latency_us: 112.4 },
  ],
  psql_pool: {
    spawns: 4,
    reuses: 612,
    respawns: 1,
    queries: 616,
  },
  workers: {
    total: 3,
    online: 2,
    gpu_idle: 1,
    queued_jobs: 1,
    running_jobs: 1,
  },
};

export function getSnapshotLawGraph(lawId: string, defectiveOnly = false): LawGraphResponse {
  const centerLaw = SNAPSHOT_LAWS.find((l) => l.law_id === lawId) ?? SNAPSHOT_LAWS[0];
  const center: GraphLawNode = {
    law_id: centerLaw.law_id,
    name: centerLaw.name,
    level: centerLaw.level,
    kind: centerLaw.kind,
    relation: "center",
    defect_count: centerLaw.defect_count ?? 0,
    grade_counts: centerLaw.grade_counts ?? {},
  };

  const rawNeighbors: Array<{ node: GraphLawNode; edge: GraphLawEdge }> =
    centerLaw.law_id === "law:001872"
      ? [
          {
            node: {
              law_id: "law:001245",
              name: "주류제조관리사에 관한 규칙",
              level: "총리령·부령",
              kind: "law",
              relation: "downstream",
              defect_count: 1,
              grade_counts: { A: 1 },
            },
            edge: {
              from: "law:001872",
              to: "law:001245",
              relation: "downstream",
              article_ref: "제20조 → 제5조",
              has_defect: true,
              grade: "A",
              summary: "존재하지 않는 조·항 인용 결함 포함",
            },
          },
          {
            node: {
              law_id: "admrul:2000984",
              name: "국토교통부 부패신고 처리 및 신고자 보호 등에 관한 규정",
              level: "행정규칙",
              kind: "admrul",
              relation: "downstream",
              defect_count: 1,
              grade_counts: { M: 1 },
            },
            edge: {
              from: "law:001872",
              to: "admrul:2000984",
              relation: "downstream",
              article_ref: "제21조의2 → 제2조",
              has_defect: true,
              grade: "M",
              summary: "정의 불일치(공직자) 검토 대상",
            },
          },
          {
            node: {
              law_id: "ordin:388001",
              name: "고흥군 100원 택시 운행 및 이용주민 지원에 관한 조례",
              level: "자치법규",
              kind: "ordin",
              relation: "downstream",
              defect_count: 0,
              grade_counts: {},
            },
            edge: {
              from: "law:001872",
              to: "ordin:388001",
              relation: "downstream",
              article_ref: "제20조 준용",
              has_defect: false,
            },
          },
        ]
      : [
          {
            node: {
              law_id: "law:001872",
              name: "약사법",
              level: "법률",
              kind: "law",
              relation: "upstream",
              defect_count: 1,
              grade_counts: { B: 1 },
            },
            edge: {
              from: "law:001872",
              to: centerLaw.law_id,
              relation: "upstream",
              article_ref: "상위 모법 위임",
              has_defect: (centerLaw.defect_count ?? 0) > 0,
              grade: Object.keys(centerLaw.grade_counts ?? {})[0],
              summary:
                (centerLaw.defect_count ?? 0) > 0
                  ? "하위 법령 조문 정합성 검토 대상"
                  : undefined,
            },
          },
          {
            node: {
              law_id: "admrul:2099110",
              name: "문화유산 및 미술품 물납 심의에 관한 규정",
              level: "행정규칙",
              kind: "admrul",
              relation: "downstream",
              defect_count: 1,
              grade_counts: { C: 1 },
            },
            edge: {
              from: centerLaw.law_id,
              to: "admrul:2099110",
              relation: "downstream",
              article_ref: "제5조 참조",
              has_defect: true,
              grade: "C",
              summary: "규범 충돌 후보 포함",
            },
          },
          {
            node: {
              law_id: "admrul:2083810",
              name: "강원지방우정청 CS강사 운영에 관한 지침",
              level: "행정규칙",
              kind: "admrul",
              relation: "downstream",
              defect_count: 0,
              grade_counts: {},
            },
            edge: {
              from: centerLaw.law_id,
              to: "admrul:2083810",
              relation: "downstream",
              article_ref: "일반 참조",
              has_defect: false,
            },
          },
        ];

  const total_neighbors = rawNeighbors.length;
  const defective_neighbors = rawNeighbors.filter((n) => n.node.defect_count > 0).length;
  const filtered = defectiveOnly
    ? rawNeighbors.filter((n) => n.node.defect_count > 0)
    : rawNeighbors;

  return {
    center,
    nodes: filtered.map((n) => n.node),
    edges: filtered.map((n) => n.edge),
    total_neighbors,
    defective_neighbors,
  };
}

export const SNAPSHOT_CASES: CaseSummary[] = [
  {
    law_id: "prec:2019do1503",
    case_no: "2019도1503",
    case_name: "약사법위반",
    court: "대법원",
    decided_on: "2021-06-24",
    judgment_type: "판결",
    case_type: "형사",
    holding_excerpt:
      "약사 또는 한약사가 아닌 자가 약국을 개설·운영한 경우 구 약사법 제20조제1항 위반죄의 성립 범위와 면허 대여의 판단 기준.",
  },
  {
    law_id: "prec:2020du41822",
    case_no: "2020두41822",
    case_name: "약국개설등록거부처분취소",
    court: "대법원",
    decided_on: "2022-03-17",
    judgment_type: "판결",
    case_type: "행정",
    holding_excerpt:
      "약사법 제20조제2항 및 제21조의2에 따른 약국 개설등록 수리 거부가 재량권 일탈·남용에 해당하는지 여부.",
  },
];

export const SNAPSHOT_CASE_DETAILS: Record<string, CaseDetail> = {
  "prec:2019do1503": {
    law_id: "prec:2019do1503",
    case_no: "2019도1503",
    case_name: "약사법위반",
    court: "대법원",
    decided_on: "2021-06-24",
    judgment_type: "판결",
    case_type: "형사",
    holding:
      "약사 또는 한약사가 아닌 자가 약국 개설등록 명의를 빌려 실질적으로 약국을 경영한 경우 약사법 제20조제1항 위반에 해당한다.",
    cited_statutes: "약사법 제20조제1항, 주류제조관리사에 관한 규칙 제5조",
    cited_cases: "대법원 2020두41822 판결",
    sections: [
      {
        title: "판결요지",
        text: "약국 개설 자격 제한은 국민 보건에 미치는 중대한 영향을 고려한 강행규정이므로, 실질적 운영 주체가 무자격자인 경우 형사 책임을 면할 수 없다.",
      },
    ],
    cited_laws: [
      { law_id: "law:001872", name: "약사법", kind: "law", level: "법률" },
      { law_id: "law:001245", name: "주류제조관리사에 관한 규칙", kind: "law", level: "총리령·부령" },
    ],
    findings: [SNAPSHOT_FINDINGS[2], SNAPSHOT_FINDINGS[3]],
    statutory_audit: {
      overall_verdict: "defect_or_divergence",
      this_case_outcome: "negative",
      this_case_outcome_label: "유죄 확정 · 처분 유지",
      summary_counts: {
        cited_articles: 2,
        valid_count: 1,
        defect_or_missing_count: 1,
        omitted_hint_count: 1,
        divergent_peer_cases: 1,
      },
      statute_checks: [
        {
          raw_citation: "약사법 제20조제1항",
          resolved_law_id: "law:001872",
          law_name: "약사법",
          article_label: "제20조(약국 개설등록)",
          status: "valid",
          status_reason: "현행 조문과 정확히 일치하며 인용 결함이 없습니다.",
          article_excerpt:
            "① 약사 또는 한약사가 아니면 약국을 개설할 수 없다. ② 약국을 개설하려는 자는 보건복지부령으로 정하는 바에 따라 시장·군수·구청장에게 개설등록을 하여야 한다.",
          article_findings: [],
          omitted_related: [
            {
              kind: "연관 조문",
              label: "약사법 제21조의2(한약사의 개설 등)",
              law_id: "law:001872",
              reason: "개설등록 수리 요건 및 한약사 범위와 직접 연동되는 단서·연관 조문입니다.",
              excerpt: "② 이 법에 적합한 신고를 받은 경우에는 약국 개설등록을 수리하여야 한다.",
            },
          ],
        },
        {
          raw_citation: "주류제조관리사에 관한 규칙 제5조",
          resolved_law_id: "law:001245",
          law_name: "주류제조관리사에 관한 규칙",
          article_label: "제5조(학과시험의 면제)",
          status: "defect_in_statute",
          status_reason: "인용된 조문 내부에 등급 A(존재하지 않는 조·항 인용) 결함이 존재합니다.",
          article_excerpt:
            "「주세법」 제19조제6항 단서에 따라 학과시험을 면제받으려는 사람은 별지 서식의 신청서를 제출하여야 한다.",
          article_findings: [SNAPSHOT_FINDINGS[2]],
          omitted_related: [],
        },
      ],
      peer_comparisons: [
        {
          shared_citation: "약사법 제20조",
          law_name: "약사법",
          same_outcome_count: 0,
          divergent_outcome_count: 1,
          peers: [
            {
              law_id: "prec:2020du41822",
              case_no: "2020두41822",
              case_name: "약국개설등록거부처분취소",
              court: "대법원",
              decided_on: "2022-03-17",
              outcome: "positive",
              outcome_label: "처분 취소 · 원고 승소",
              is_divergent: true,
              shared_citation: "약사법 제20조",
              holding_excerpt:
                "법령상 요건을 충족한 개설등록 신청을 합리적 근거 없이 거부한 처분은 위법하여 취소되어야 한다.",
            },
          ],
        },
      ],
    },
  },
  "prec:2020du41822": {
    law_id: "prec:2020du41822",
    case_no: "2020두41822",
    case_name: "약국개설등록거부처분취소",
    court: "대법원",
    decided_on: "2022-03-17",
    judgment_type: "판결",
    case_type: "행정",
    holding:
      "약사법 제20조 및 제21조의2 요건을 갖춘 약국 개설등록 신청에 대한 거부처분은 기속행위 법리에 반하여 위법하다.",
    cited_statutes: "약사법 제20조제2항, 약사법 제21조의2",
    cited_cases: "대법원 2019도1503 판결",
    sections: [
      {
        title: "판결요지",
        text: "법률에 적합한 개설등록 신청이 있는 경우 행정청은 별도의 공익적 제한 사유가 없는 한 등록을 수리하여야 한다.",
      },
    ],
    cited_laws: [{ law_id: "law:001872", name: "약사법", kind: "law", level: "법률" }],
    findings: [SNAPSHOT_FINDINGS[3]],
    statutory_audit: {
      overall_verdict: "needs_attention",
      this_case_outcome: "positive",
      this_case_outcome_label: "처분 취소 · 원고 승소",
      summary_counts: {
        cited_articles: 2,
        valid_count: 2,
        defect_or_missing_count: 0,
        omitted_hint_count: 0,
        divergent_peer_cases: 1,
      },
      statute_checks: [
        {
          raw_citation: "약사법 제20조제2항",
          resolved_law_id: "law:001872",
          law_name: "약사법",
          article_label: "제20조(약국 개설등록)",
          status: "valid",
          status_reason: "현행 조문과 일치하며 형식 결함이 없습니다.",
          article_excerpt:
            "② 약국을 개설하려는 자는 보건복지부령으로 정하는 바에 따라 시장·군수·구청장에게 개설등록을 하여야 한다.",
          article_findings: [],
          omitted_related: [],
        },
        {
          raw_citation: "약사법 제21조의2",
          resolved_law_id: "law:001872",
          law_name: "약사법",
          article_label: "제21조의2(한약사의 개설 등)",
          status: "valid",
          status_reason: "Lean 4 적합 조건 해소(등급 B) 증명이 완료된 조문입니다.",
          article_excerpt:
            "① 약사 또는 한약사가 아니면 약국을 개설할 수 없다. ② 이 법에 적합한 신고를 받은 경우에는 약국 개설등록을 수리하여야 한다.",
          article_findings: [SNAPSHOT_FINDINGS[3]],
          omitted_related: [],
        },
      ],
      peer_comparisons: [
        {
          shared_citation: "약사법 제20조",
          law_name: "약사법",
          same_outcome_count: 0,
          divergent_outcome_count: 1,
          peers: [
            {
              law_id: "prec:2019do1503",
              case_no: "2019도1503",
              case_name: "약사법위반",
              court: "대법원",
              decided_on: "2021-06-24",
              outcome: "negative",
              outcome_label: "유죄 확정 · 처분 유지",
              is_divergent: true,
              shared_citation: "약사법 제20조",
              holding_excerpt:
                "약사 또는 한약사가 아닌 자가 약국을 개설·운영한 경우 약사법 제20조제1항 위반죄가 성립한다.",
            },
          ],
        },
      ],
    },
  },
};
