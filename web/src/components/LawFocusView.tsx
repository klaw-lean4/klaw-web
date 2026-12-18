import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileSearch,
  Filter,
  GitFork,
  MessageSquarePlus,
  Scale,
  Search,
  ShieldAlert,
} from "lucide-react";
import {
  getLawArticles,
  getLawGraph,
  getLawImpact,
  listFindings,
  listReviews,
  searchLaws,
  submitReview,
} from "../api/client";
import type {
  ArticleItem,
  GraphLawEdge,
  GraphLawNode,
  ImpactClosureResponse,
  LawGraphResponse,
  LawVersion,
  ReviewDecision,
  VerifyFinding,
} from "../types";
import { HelpHint } from "./HelpHint";
import { FindingDetailModal } from "./FindingDetailModal";

const GRADE_STYLE: Record<string, string> = {
  A: "bg-rose-500/12 text-rose-700 dark:text-rose-300 border-rose-500/30",
  B: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  C: "bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30",
  M: "bg-sky-500/12 text-sky-700 dark:text-sky-300 border-sky-500/30",
};

const GRADE_LABEL: Record<string, string> = {
  A: "인용·형식 결함",
  B: "적합 조건 해소",
  C: "규범 충돌 후보",
  M: "정의 불일치·기타",
};

const GRADES = ["ALL", "A", "B", "C", "M"] as const;

export function LawFocusView() {
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("all");
  const [listDefectiveOnly, setListDefectiveOnly] = useState(false);
  const [listGrade, setListGrade] = useState<string>("ALL");
  const [graphDefectiveOnly, setGraphDefectiveOnly] = useState(false);
  const [asOf, setAsOf] = useState("");
  const [laws, setLaws] = useState<LawVersion[]>([]);
  const [selected, setSelected] = useState<LawVersion | null>(null);
  const [articles, setArticles] = useState<ArticleItem[]>([]);
  const [impact, setImpact] = useState<ImpactClosureResponse | null>(null);
  const [graph, setGraph] = useState<LawGraphResponse | null>(null);
  const [findings, setFindings] = useState<VerifyFinding[]>([]);
  const [findingGradeFilter, setFindingGradeFilter] = useState<string>("ALL");
  const [reviews, setReviews] = useState<ReviewDecision[]>([]);
  const [selectedFindingId, setSelectedFindingId] = useState<string>("");
  const [detailFinding, setDetailFinding] = useState<VerifyFinding | null>(null);
  const [verdict, setVerdict] = useState<ReviewDecision["verdict"]>("confirmed");
  const [note, setNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void searchLaws(query, kind, {
      defectiveOnly: listDefectiveOnly,
      grade: listGrade,
    }).then((rows) => {
      if (cancelled) return;
      setLaws(rows);
      setSelected((prev) => {
        if (prev && rows.some((r) => r.law_id === prev.law_id)) return prev;
        return rows[0] ?? prev;
      });
    });
    return () => {
      cancelled = true;
    };
  }, [query, kind, listDefectiveOnly, listGrade]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    const id = selected.law_id;
    setFindingGradeFilter("ALL");
    void Promise.all([
      getLawArticles(id, asOf || undefined),
      getLawImpact(id, asOf || undefined),
      listFindings(id),
      listReviews(id),
    ]).then(([arts, imp, fnds, revs]) => {
      if (cancelled) return;
      setArticles(arts);
      setImpact(imp);
      setFindings(fnds);
      setSelectedFindingId(fnds[0]?.id !== undefined ? String(fnds[0].id) : "");
      setReviews(revs);
    });
    return () => {
      cancelled = true;
    };
  }, [selected, asOf]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    void getLawGraph(selected.law_id, graphDefectiveOnly).then((g) => {
      if (!cancelled) setGraph(g);
    });
    return () => {
      cancelled = true;
    };
  }, [selected, graphDefectiveOnly]);

  async function jumpToLaw(targetId: string) {
    const existing = laws.find((l) => l.law_id === targetId || l.name === targetId);
    if (existing) {
      setSelected(existing);
      return;
    }
    const found = await searchLaws(targetId.replace(/^(law|admrul|ordin|prec):/, ""), "all");
    if (found.length > 0) {
      setSelected(found[0]);
    }
  }

  async function handleReviewSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || !note.trim()) return;
    setSubmitting(true);
    try {
      const saved = await submitReview({
        law_id: selected.law_id,
        finding_id: selectedFindingId || undefined,
        verdict,
        note: note.trim(),
        reviewer: "local-reviewer",
      });
      setReviews((prev) => [saved, ...prev]);
      setNote("");
    } finally {
      setSubmitting(false);
    }
  }

  const upstreamNodes = useMemo<GraphLawNode[]>(() => {
    if (!graph) return [];
    return graph.nodes.filter((n) => n.relation === "upstream").slice(0, 5);
  }, [graph]);

  const downstreamNodes = useMemo<GraphLawNode[]>(() => {
    if (!graph) return [];
    return graph.nodes.filter((n) => n.relation !== "upstream" && n.relation !== "center").slice(0, 5);
  }, [graph]);

  const edgeByTarget = useMemo(() => {
    const map = new Map<string, GraphLawEdge>();
    if (!graph) return map;
    for (const e of graph.edges) {
      const key = e.from === graph.center.law_id ? e.to : e.from;
      map.set(key, e);
    }
    return map;
  }, [graph]);

  const hoveredInfo = useMemo(() => {
    if (!hoveredNodeId || !graph) return null;
    const node = graph.nodes.find((n) => n.law_id === hoveredNodeId);
    if (!node) return null;
    const edge = edgeByTarget.get(node.law_id);
    return { node, edge };
  }, [hoveredNodeId, graph, edgeByTarget]);

  const findingGradeCounts = useMemo(() => {
    const counts: Record<"A" | "B" | "C" | "M", number> = { A: 0, B: 0, C: 0, M: 0 };
    for (const f of findings) {
      if (f.grade in counts) counts[f.grade] += 1;
    }
    return counts;
  }, [findings]);

  const visibleFindings = useMemo(() => {
    if (findingGradeFilter === "ALL") return findings;
    return findings.filter((f) => f.grade === findingGradeFilter);
  }, [findings, findingGradeFilter]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
      {/* Left: Search & Statute List */}
      <div className="lg:col-span-4 space-y-3 min-w-0">
        <div className="rounded-2xl border border-border bg-card p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-card-foreground min-w-0">
              <Search className="w-4 h-4 text-primary shrink-0" />
              <span className="truncate">특정 법률 중점 검색</span>
            </div>
            <HelpHint text="법령명, law_id, 위계, 결함 여부 및 등급으로 검색합니다. 기준일(as_of)을 지정하면 Plane 2 PostgreSQL 17 시점 스냅샷으로 라우팅됩니다." />
          </div>
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="법령명, law_id (예: law:001872), 위계..."
            aria-label="특정 법률 검색"
            className="w-full rounded-xl border border-input bg-secondary/70 px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
          />
          <div className="flex flex-wrap gap-2">
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value)}
              aria-label="법령 위계 필터"
              className="flex-1 min-w-[120px] rounded-xl border border-input bg-secondary/70 px-2.5 py-1.5 text-xs text-foreground focus:border-primary focus:outline-none"
            >
              <option value="all">전체 위계</option>
              <option value="law">법령 (법률·시행령·부령)</option>
              <option value="admrul">행정규칙</option>
              <option value="ordin">자치법규</option>
              <option value="prec">판례</option>
            </select>
            <label className="flex items-center gap-1.5 rounded-xl border border-input bg-secondary/70 px-2.5 py-1.5">
              <Clock className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
              <span className="sr-only">시점 질의 기준일</span>
              <input
                type="date"
                value={asOf}
                onChange={(e) => setAsOf(e.target.value)}
                aria-label="시점 질의 기준일"
                className="bg-transparent text-xs text-foreground focus:outline-none font-mono tabular-nums"
              />
            </label>
          </div>

          {/* Defective-only toggle + Grade filter */}
          <div className="flex flex-wrap items-center gap-2 pt-0.5">
            <button
              type="button"
              onClick={() => setListDefectiveOnly((prev) => !prev)}
              aria-pressed={listDefectiveOnly}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1 text-xs font-semibold transition-colors ${
                listDefectiveOnly
                  ? "border-rose-500/40 bg-rose-500/15 text-rose-700 dark:text-rose-300"
                  : "border-border bg-secondary/70 text-muted-foreground hover:text-foreground"
              }`}
            >
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
              <span>결함 있는 법률만</span>
            </button>
            <div className="flex flex-wrap items-center gap-1">
              {GRADES.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setListGrade(g)}
                  className={`rounded-lg border px-2 py-0.5 text-[11px] font-semibold transition-colors ${
                    listGrade === g
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-border bg-secondary/60 text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {g === "ALL" ? "전체" : g}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="rounded-2xl border border-border bg-card divide-y divide-border max-h-[540px] overflow-y-auto">
          {laws.length === 0 ? (
            <div className="p-6 text-center text-xs text-muted-foreground">
              검색 조건에 맞는 법령이 없습니다.
            </div>
          ) : (
            laws.map((law) => {
              const active = selected?.law_id === law.law_id;
              const defectCount = law.defect_count ?? 0;
              const gradeEntries = Object.entries(law.grade_counts ?? {}).filter(([, c]) => c > 0);
              return (
                <button
                  key={law.law_id}
                  type="button"
                  onClick={() => setSelected(law)}
                  className={`w-full text-left p-3.5 transition-colors ${
                    active
                      ? "bg-primary/10 border-l-2 border-primary"
                      : "hover:bg-secondary/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 min-w-0">
                    <span className="text-[11px] font-mono text-primary truncate">
                      {law.law_id}
                    </span>
                    <div className="flex items-center gap-1 shrink-0">
                      {defectCount > 0 && (
                        <span className="rounded-md border border-rose-500/30 bg-rose-500/12 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700 dark:text-rose-300 tabular-nums">
                          발견 {defectCount}
                        </span>
                      )}
                      <span className="rounded-md bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {law.level}
                      </span>
                    </div>
                  </div>
                  <div className="mt-1 text-sm font-medium text-card-foreground line-clamp-2">
                    {law.name}
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 min-w-0">
                    <span className="text-[11px] text-muted-foreground font-mono tabular-nums truncate">
                      시행 {law.effective} · {law.mst}
                    </span>
                    {gradeEntries.length > 0 && (
                      <div className="flex items-center gap-1 shrink-0">
                        {gradeEntries.map(([g, cnt]) => (
                          <span
                            key={g}
                            className={`rounded border px-1 py-0 text-[10px] font-mono font-semibold ${
                              GRADE_STYLE[g] ?? "border-border bg-secondary text-muted-foreground"
                            }`}
                          >
                            {g}:{cnt}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Right: Statute Deep-Dive & Interactive Related-Statutes Defect Graph */}
      <div className="lg:col-span-8 space-y-4 min-w-0">
        {!selected ? (
          <div className="rounded-2xl border border-border bg-card p-10 text-center text-sm text-muted-foreground">
            왼쪽 목록에서 검토할 법령을 선택하세요.
          </div>
        ) : (
          <>
            {/* Header + Interactive SVG Related-Statutes Defect Graph */}
            <div className="nr-obsidian-stage rounded-[24px] p-5 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Scale className="w-4 h-4 text-primary shrink-0" />
                    <span className="text-xs font-mono text-primary">{selected.law_id}</span>
                    <span className="rounded-full bg-white/10 px-2.5 py-0.5 text-[11px] text-oled-foreground">
                      {selected.level}
                    </span>
                    {(selected.defect_count ?? findings.length) > 0 && (
                      <span className="rounded-full border border-rose-500/40 bg-rose-500/20 px-2.5 py-0.5 text-[11px] font-semibold text-rose-200 tabular-nums">
                        검증 발견 {selected.defect_count ?? findings.length}건
                      </span>
                    )}
                  </div>
                  <h2 className="mt-1.5 font-display text-lg sm:text-xl font-normal text-oled-foreground break-words">
                    {selected.name}
                  </h2>
                  <p className="mt-1 text-xs text-oled-muted font-mono tabular-nums break-words">
                    판본 {selected.mst} · 공포 {selected.promulgated ?? "—"} · 시행{" "}
                    {selected.effective} · 유효구간 {selected.valid}
                  </p>
                </div>
                {impact && (
                  <div className="rounded-xl border border-oled-border bg-oled-elevated px-3.5 py-2 text-right shrink-0">
                    <div className="text-[11px] text-oled-muted flex items-center justify-end gap-1">
                      <GitFork className="w-3.5 h-3.5 text-primary" />
                      {impact.plane === "plane1_csr" ? "Plane 1 CSR" : "Plane 2 PG17"}
                    </div>
                    <div className="text-sm font-semibold text-oled-foreground tabular-nums">
                      피인용 영향 {impact.impacted_law_ids.length}건
                    </div>
                  </div>
                )}
              </div>

              {/* Interactive SVG Law Reference & Defect Impact Diagram */}
              <div className="rounded-2xl border border-oled-border bg-oled-elevated/90 p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2 text-oled-foreground font-medium">
                    <span>법령 참조 · 결함 영향 관계 그래프</span>
                    <HelpHint
                      inverted
                      text="왼쪽은 현재 법령이 인용하는 상위·근거 법령, 오른쪽은 현재 법령을 인용해 개정의 영향을 받는 하위 법령입니다. '결함 있는 법률만'을 켜면 검증 발견이 존재하는 인접 법령만 표시합니다."
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {graph && (
                      <span className="text-[11px] font-mono text-oled-muted tabular-nums">
                        결함 인접 {graph.defective_neighbors} / 전체 {graph.total_neighbors}
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => setGraphDefectiveOnly((prev) => !prev)}
                      aria-pressed={graphDefectiveOnly}
                      className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                        graphDefectiveOnly
                          ? "border-rose-400/50 bg-rose-500/20 text-rose-200"
                          : "border-white/15 bg-white/5 text-oled-muted hover:text-oled-foreground"
                      }`}
                    >
                      <Filter className="w-3 h-3 shrink-0" />
                      <span>결함 있는 법률만</span>
                    </button>
                  </div>
                </div>

                <div className="w-full overflow-x-auto">
                  <svg
                    viewBox="0 0 760 230"
                    className="w-full min-w-[560px] h-auto select-none"
                    role="img"
                    aria-label="법령 참조 및 영향 관계 다이어그램"
                  >
                    <defs>
                      <marker
                        id="arrow-ref"
                        viewBox="0 0 10 10"
                        refX="8"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 1 L 10 5 L 0 9 z" fill="#ff6b24" />
                      </marker>
                      <marker
                        id="arrow-impact"
                        viewBox="0 0 10 10"
                        refX="8"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 1 L 10 5 L 0 9 z" fill="#34d399" />
                      </marker>
                      <marker
                        id="arrow-defect"
                        viewBox="0 0 10 10"
                        refX="8"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto-start-reverse"
                      >
                        <path d="M 0 1 L 10 5 L 0 9 z" fill="#fb7185" />
                      </marker>
                    </defs>

                    {/* Column captions */}
                    <text x="108" y="18" textAnchor="middle" fill="#8a969b" fontSize="11">
                      인용 (상위 · 근거 법령)
                    </text>
                    <text x="380" y="18" textAnchor="middle" fill="#ff6b24" fontSize="11" fontWeight="600">
                      현재 중점 법령
                    </text>
                    <text x="652" y="18" textAnchor="middle" fill="#8a969b" fontSize="11">
                      피인용 (하위 영향 법령)
                    </text>

                    {/* Upstream edges & nodes */}
                    {upstreamNodes.length === 0 ? (
                      <g>
                        <rect
                          x="18"
                          y="92"
                          width="180"
                          height="46"
                          rx="10"
                          fill="rgba(255,255,255,0.03)"
                          stroke="rgba(255,255,255,0.10)"
                          strokeDasharray="4 4"
                        />
                        <text x="108" y="119" textAnchor="middle" fill="#8a969b" fontSize="11">
                          {graphDefectiveOnly ? "결함 있는 상위 법령 없음" : "직접 인용 법령 없음"}
                        </text>
                      </g>
                    ) : (
                      upstreamNodes.map((node, idx) => {
                        const count = upstreamNodes.length;
                        const span = Math.min(156, count * 46);
                        const startY = 116 - span / 2;
                        const y = count === 1 ? 116 : startY + (idx * span) / (count - 1);
                        const isHover = hoveredNodeId === node.law_id;
                        const edge = edgeByTarget.get(node.law_id);
                        const hasDefect = node.defect_count > 0 || Boolean(edge?.has_defect);
                        return (
                          <g
                            key={`up-${node.law_id}`}
                            className="cursor-pointer"
                            onMouseEnter={() => setHoveredNodeId(node.law_id)}
                            onMouseLeave={() => setHoveredNodeId(null)}
                            onClick={() => void jumpToLaw(node.law_id)}
                          >
                            <path
                              d={`M 198 ${y} C 240 ${y}, 246 116, 286 116`}
                              fill="none"
                              stroke={
                                hasDefect
                                  ? isHover
                                    ? "#fda4af"
                                    : "rgba(251,113,133,0.75)"
                                  : isHover
                                    ? "#ff8c42"
                                    : "rgba(255,107,36,0.6)"
                              }
                              strokeWidth={isHover ? 2.4 : 1.6}
                              markerEnd={hasDefect ? "url(#arrow-defect)" : "url(#arrow-ref)"}
                            />
                            <rect
                              x="16"
                              y={y - 21}
                              width="182"
                              height="42"
                              rx="10"
                              fill={isHover ? "#1e262b" : "#14191c"}
                              stroke={
                                hasDefect
                                  ? "#fb7185"
                                  : isHover
                                    ? "#ff6b24"
                                    : "rgba(255,255,255,0.14)"
                              }
                              strokeWidth={isHover || hasDefect ? 1.5 : 1}
                            />
                            <text
                              x="28"
                              y={y - 4}
                              fill={hasDefect ? "#fda4af" : "#ff8c42"}
                              fontSize="10"
                              fontFamily="IBM Plex Mono, monospace"
                            >
                              {node.law_id}
                            </text>
                            {node.defect_count > 0 && (
                              <text
                                x="188"
                                y={y - 4}
                                textAnchor="end"
                                fill="#fb7185"
                                fontSize="9.5"
                                fontWeight="600"
                              >
                                결함 {node.defect_count}
                              </text>
                            )}
                            <text x="28" y={y + 12} fill="#f5f7f6" fontSize="11">
                              {node.name.length > 15 ? `${node.name.slice(0, 14)}…` : node.name}
                            </text>
                          </g>
                        );
                      })
                    )}

                    {/* Center Focused Law Node */}
                    <g>
                      <rect
                        x="288"
                        y="80"
                        width="184"
                        height="72"
                        rx="14"
                        fill="#182026"
                        stroke="#ff6b24"
                        strokeWidth="2"
                      />
                      <text
                        x="380"
                        y="102"
                        textAnchor="middle"
                        fill="#ff8c42"
                        fontSize="11"
                        fontFamily="IBM Plex Mono, monospace"
                      >
                        {selected.law_id}
                      </text>
                      <text
                        x="380"
                        y="122"
                        textAnchor="middle"
                        fill="#ffffff"
                        fontSize="12.5"
                        fontWeight="600"
                      >
                        {selected.name.length > 15
                          ? `${selected.name.slice(0, 14)}…`
                          : selected.name}
                      </text>
                      <text x="380" y="139" textAnchor="middle" fill="#8a969b" fontSize="10">
                        {selected.level} · 발견 {selected.defect_count ?? findings.length}건
                      </text>
                    </g>

                    {/* Downstream Impacted Nodes */}
                    {downstreamNodes.length === 0 ? (
                      <g>
                        <rect
                          x="562"
                          y="92"
                          width="182"
                          height="46"
                          rx="10"
                          fill="rgba(255,255,255,0.03)"
                          stroke="rgba(255,255,255,0.10)"
                          strokeDasharray="4 4"
                        />
                        <text x="653" y="119" textAnchor="middle" fill="#8a969b" fontSize="11">
                          {graphDefectiveOnly ? "결함 있는 하위 법령 없음" : "피인용 법령 없음"}
                        </text>
                      </g>
                    ) : (
                      downstreamNodes.map((node, idx) => {
                        const count = downstreamNodes.length;
                        const span = Math.min(156, count * 46);
                        const startY = 116 - span / 2;
                        const y = count === 1 ? 116 : startY + (idx * span) / (count - 1);
                        const isHover = hoveredNodeId === node.law_id;
                        const edge = edgeByTarget.get(node.law_id);
                        const hasDefect = node.defect_count > 0 || Boolean(edge?.has_defect);
                        return (
                          <g
                            key={`dn-${node.law_id}`}
                            className="cursor-pointer"
                            onMouseEnter={() => setHoveredNodeId(node.law_id)}
                            onMouseLeave={() => setHoveredNodeId(null)}
                            onClick={() => void jumpToLaw(node.law_id)}
                          >
                            <path
                              d={`M 472 116 C 514 116, 520 ${y}, 560 ${y}`}
                              fill="none"
                              stroke={
                                hasDefect
                                  ? isHover
                                    ? "#fda4af"
                                    : "rgba(251,113,133,0.75)"
                                  : isHover
                                    ? "#6ee7b7"
                                    : "rgba(52,211,153,0.6)"
                              }
                              strokeWidth={isHover ? 2.4 : 1.6}
                              markerEnd={hasDefect ? "url(#arrow-defect)" : "url(#arrow-impact)"}
                            />
                            <rect
                              x="562"
                              y={y - 21}
                              width="182"
                              height="42"
                              rx="10"
                              fill={isHover ? "#1e262b" : "#14191c"}
                              stroke={
                                hasDefect
                                  ? "#fb7185"
                                  : isHover
                                    ? "#34d399"
                                    : "rgba(255,255,255,0.14)"
                              }
                              strokeWidth={isHover || hasDefect ? 1.5 : 1}
                            />
                            <text
                              x="574"
                              y={y - 4}
                              fill={hasDefect ? "#fda4af" : "#34d399"}
                              fontSize="10"
                              fontFamily="IBM Plex Mono, monospace"
                            >
                              {node.law_id}
                            </text>
                            {node.defect_count > 0 && (
                              <text
                                x="734"
                                y={y - 4}
                                textAnchor="end"
                                fill="#fb7185"
                                fontSize="9.5"
                                fontWeight="600"
                              >
                                결함 {node.defect_count}
                              </text>
                            )}
                            <text x="574" y={y + 12} fill="#f5f7f6" fontSize="11">
                              {node.name.length > 15 ? `${node.name.slice(0, 14)}…` : node.name}
                            </text>
                          </g>
                        );
                      })
                    )}
                  </svg>
                </div>

                {/* Hover / Legend Bar */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-white/10 text-[11px] text-oled-muted">
                  {hoveredInfo ? (
                    <div className="flex flex-wrap items-center gap-2 text-oled-foreground min-w-0">
                      <span className="font-mono text-primary">{hoveredInfo.node.law_id}</span>
                      <span className="truncate font-medium">{hoveredInfo.node.name}</span>
                      {hoveredInfo.edge?.article_ref && (
                        <span className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px]">
                          {hoveredInfo.edge.article_ref}
                        </span>
                      )}
                      {hoveredInfo.edge?.summary && (
                        <span className="text-rose-300 truncate">{hoveredInfo.edge.summary}</span>
                      )}
                    </div>
                  ) : (
                    <span>노드에 마우스를 올리면 참조 조문과 결함 요약을 볼 수 있으며, 클릭하면 해당 법령으로 이동합니다.</span>
                  )}
                  <div className="flex items-center gap-3 shrink-0">
                    <span className="inline-flex items-center gap-1">
                      <span className="w-2 h-2 rounded-full bg-rose-400" />
                      결함 포함
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <span className="w-2 h-2 rounded-full bg-emerald-400" />
                      정상 인접
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* Concrete Defect Breakdown & Findings */}
            <div className="rounded-2xl border border-border bg-card p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-card-foreground flex items-center gap-2">
                  <ShieldAlert className="w-4 h-4 text-primary shrink-0" />
                  <span>검증 발견 및 결함 브레이크다운 ({findings.length}건)</span>
                </h3>
                <div className="flex flex-wrap items-center gap-1">
                  {GRADES.map((g) => {
                    const cnt = g === "ALL" ? findings.length : findingGradeCounts[g];
                    return (
                      <button
                        key={g}
                        type="button"
                        onClick={() => setFindingGradeFilter(g)}
                        className={`rounded-lg border px-2 py-0.5 text-[11px] font-semibold transition-colors tabular-nums ${
                          findingGradeFilter === g
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-secondary/60 text-muted-foreground hover:text-foreground"
                        }`}
                      >
                        {g === "ALL" ? `전체 ${cnt}` : `${g} ${cnt}`}
                      </button>
                    );
                  })}
                </div>
              </div>

              {findings.length > 0 && (
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {(["A", "B", "C", "M"] as const).map((g) => (
                    <div
                      key={g}
                      className="rounded-xl border border-border bg-secondary/45 px-3 py-2 min-w-0"
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span
                          className={`rounded border px-1.5 py-0 text-[10px] font-semibold ${GRADE_STYLE[g]}`}
                        >
                          등급 {g}
                        </span>
                        <span className="text-sm font-semibold font-mono tabular-nums text-card-foreground">
                          {findingGradeCounts[g]}
                        </span>
                      </div>
                      <div className="mt-1 text-[11px] text-muted-foreground truncate">
                        {GRADE_LABEL[g]}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {visibleFindings.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {findings.length === 0
                    ? "이 법령에 등록된 등급 발견이 없습니다."
                    : `등급 ${findingGradeFilter}에 해당하는 발견이 없습니다.`}
                </p>
              ) : (
                <div className="space-y-2.5">
                  {visibleFindings.map((f) => {
                    const fid = String(f.id);
                    const isTarget = selectedFindingId === fid;
                    return (
                      <button
                        key={fid}
                        type="button"
                        onClick={() => {
                          setSelectedFindingId(fid);
                          setDetailFinding(f);
                        }}
                        aria-label={`${f.law_name ?? f.law_id} 발견 상세 보기`}
                        className={`block w-full text-left rounded-xl border p-3.5 space-y-1.5 cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-primary ${
                          isTarget
                            ? "border-primary/60 bg-primary/8"
                            : "border-border bg-secondary/45 hover:border-primary/35"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold truncate ${
                                GRADE_STYLE[f.grade] ?? ""
                              }`}
                            >
                              등급 {f.grade} · {f.finding_kind}
                            </span>
                            {f.verdict && (
                              <span className="text-[11px] font-medium text-[var(--signal-ok)] shrink-0">
                                {f.verdict}
                              </span>
                            )}
                          </div>
                          <span className="text-[11px] font-mono text-muted-foreground truncate">
                            {f.lean_theorem}
                          </span>
                        </div>
                        <p className="text-xs text-card-foreground leading-relaxed break-words">
                          {f.summary}
                          {(f.merged_count ?? 1) > 1 ? ` · 동일 발견 ${f.merged_count}건 합침` : ""}
                        </p>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Articles */}
            <div className="rounded-2xl border border-border bg-card p-4 space-y-3">
              <h3 className="text-sm font-semibold text-card-foreground flex items-center gap-2">
                <FileSearch className="w-4 h-4 text-primary shrink-0" />
                <span>조문 원문 ({articles.length}건)</span>
              </h3>
              {articles.length === 0 ? (
                <p className="text-xs text-muted-foreground">표시할 조문 데이터가 없습니다.</p>
              ) : (
                <div className="space-y-2.5">
                  {articles.map((art) => (
                    <div
                      key={`${art.part}-${art.jo}-${art.jo_br}-${art.ord}`}
                      className="rounded-xl border border-border bg-secondary/45 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs font-semibold text-primary min-w-0">
                        <span className="truncate">{art.title}</span>
                        <span className="font-mono text-[11px] text-muted-foreground shrink-0">
                          {art.part} · ord={art.ord}
                        </span>
                      </div>
                      <p className="mt-1.5 text-xs text-card-foreground leading-relaxed whitespace-pre-wrap break-words">
                        {art.text}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Review Workflow */}
            <div className="rounded-2xl border border-border bg-card p-4 space-y-3">
              <h3 className="text-sm font-semibold text-card-foreground flex items-center gap-2">
                <MessageSquarePlus className="w-4 h-4 text-[var(--signal-ok)] shrink-0" />
                <span>원문 대조 검토 의견 남기기</span>
              </h3>
              <form onSubmit={handleReviewSubmit} className="space-y-2.5">
                {findings.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <label className="text-muted-foreground shrink-0">대상 발견:</label>
                    <select
                      value={selectedFindingId}
                      onChange={(e) => setSelectedFindingId(e.target.value)}
                      className="flex-1 min-w-[200px] rounded-xl border border-input bg-secondary/70 px-2.5 py-1.5 text-xs text-foreground"
                    >
                      <option value="">법령 전체 (특정 발견 미지정)</option>
                      {findings.map((f) => {
                        const fid = String(f.id);
                        return (
                          <option key={fid} value={fid}>
                            [{f.grade}] {f.finding_kind} — {fid}
                          </option>
                        );
                      })}
                    </select>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {(
                    [
                      ["confirmed", "확인 (사실 일치)"],
                      ["false_positive", "오탐 (회귀 테스트 후보)"],
                      ["needs_discussion", "보류 (추가 검토)"],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      type="button"
                      key={val}
                      onClick={() => setVerdict(val)}
                      className={`rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors ${
                        verdict === val
                          ? "border-primary bg-primary/15 text-primary"
                          : "border-border bg-secondary/60 text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <textarea
                  rows={2}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="조문 번호와 원문 대조 근거를 적어주세요 (판정이나 가치 판단 대신 사실 기술)..."
                  className="w-full rounded-xl border border-input bg-secondary/70 px-3 py-2 text-xs text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
                />
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={submitting || !note.trim()}
                    className="rounded-xl bg-primary hover:opacity-90 disabled:opacity-40 px-4 py-2 text-xs font-semibold text-primary-foreground"
                  >
                    {submitting ? "저장 중..." : "검토 기록 저장"}
                  </button>
                </div>
              </form>

              {reviews.length > 0 && (
                <div className="pt-2 border-t border-border space-y-2">
                  {reviews.map((r) => (
                    <div
                      key={r.id}
                      className="flex items-start gap-2 text-xs text-card-foreground bg-secondary/45 rounded-xl p-3 border border-border"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5 text-[var(--signal-ok)] shrink-0 mt-0.5" />
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                          <span className="font-semibold text-card-foreground truncate">
                            {r.verdict} · {r.reviewer}
                          </span>
                          <span className="font-mono tabular-nums shrink-0">{r.created_at}</span>
                        </div>
                        <p className="mt-0.5 text-card-foreground break-words">{r.note}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </>
        )}
      </div>
      {detailFinding && (
        <FindingDetailModal
          finding={detailFinding}
          onClose={() => setDetailFinding(null)}
        />
      )}
    </div>
  );
}
