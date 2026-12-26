import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BookOpen,
  CheckCircle2,
  Gavel,
  GitCompare,
  Link2,
  Search,
  ShieldAlert,
} from "lucide-react";
import { getCaseDetail, searchCases } from "../api/client";
import type {
  CaseDetail,
  CaseSection,
  CaseStatutoryAudit,
  CaseSummary,
  StatuteUsageCheck,
  VerifyFinding,
} from "../types";
import { HelpHint } from "./HelpHint";
import { FindingDetailModal } from "./FindingDetailModal";

const PAGE_SIZE = 30;

const VERDICT_META: Record<
  CaseStatutoryAudit["overall_verdict"],
  { label: string; style: string }
> = {
  all_valid: {
    label: "인용 법령 정합성 양호",
    style: "border-emerald-500/35 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
  },
  needs_attention: {
    label: "연관 단서 · 타 판례 비교 확인 필요",
    style: "border-amber-500/35 bg-amber-500/12 text-amber-700 dark:text-amber-300",
  },
  defect_or_divergence: {
    label: "조문 결함 · 구법 괴리 또는 상반 결론 감지",
    style: "border-rose-500/35 bg-rose-500/12 text-rose-700 dark:text-rose-300",
  },
};

const CHECK_STATUS_META: Record<
  StatuteUsageCheck["status"],
  { label: string; badge: string }
> = {
  valid: {
    label: "옳게 사용됨",
    badge: "border-emerald-500/30 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
  },
  defect_in_statute: {
    label: "조문 결함",
    badge: "border-rose-500/30 bg-rose-500/12 text-rose-700 dark:text-rose-300",
  },
  missing_or_amended: {
    label: "구법 괴리 · 미존재",
    badge: "border-amber-500/30 bg-amber-500/12 text-amber-700 dark:text-amber-300",
  },
  unmatched_law: {
    label: "미매칭 법령",
    badge: "border-border bg-secondary text-muted-foreground",
  },
};

const OUTCOME_STYLE: Record<"positive" | "negative" | "neutral", string> = {
  positive: "border-emerald-500/30 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300",
  negative: "border-rose-500/30 bg-rose-500/12 text-rose-700 dark:text-rose-300",
  neutral: "border-border bg-secondary text-muted-foreground",
};

/**
 * 상단 메타 `holding`(`<판시사항>`)이 비어 있지 않을 때는 Plane-1 섹션 배열에 함께 들어온
 * `판시사항`(`sec=18`) 중복 블록만 숨기고, `holding`이 비어 있을 때는 폴백으로 보존한다.
 * `주문`·`판결요지`·`이유`(`sec=19`)·`전문`(`sec=20`)·`본문` 등 나머지 섹션은 그대로 유지한다.
 */
export function filterVisibleCaseSections(
  holding: string,
  sections: readonly CaseSection[],
): CaseSection[] {
  const hasHolding = holding.trim().length > 0;
  return sections.filter((sec) => !(hasHolding && sec.title === "판시사항"));
}

export function CasesView() {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<CaseSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<CaseDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailFinding, setDetailFinding] = useState<VerifyFinding | null>(null);

  const openDetail = (lawId: string) => {
    setDetailLoading(true);
    void getCaseDetail(lawId)
      .then((detail) => {
        if (detail) setSelected(detail);
      })
      .finally(() => setDetailLoading(false));
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const timer = setTimeout(() => {
      void searchCases(query, PAGE_SIZE, offset)
        .then((res) => {
          if (cancelled) return;
          if (res) {
            setItems(res.items);
            setTotal(res.total);
            setError(null);
            if (!selected && res.items.length > 0) {
              openDetail(res.items[0].law_id);
            }
          } else {
            setItems([]);
            setTotal(0);
            setError("판례 검색 API에 연결할 수 없습니다.");
          }
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 200);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query, offset]);

  const audit = selected?.statutory_audit;

  return (
    <div className="space-y-4">
      {/* Search Bar */}
      <div className="rounded-2xl border border-border bg-card p-4 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-card-foreground">
          <Gavel className="w-4 h-4 text-primary shrink-0" />
          <span>판례 검토</span>
          <HelpHint text="사건번호, 사건명, 법원, 판시사항 키워드로 판례를 검색합니다. 판례를 선택하면 인용 법령 정합성 감사(옳게 사용됨 · 조문 결함 · 연관 단서 보완 후보)와 동일 조문 타 판례 결론 비교를 함께 제공합니다." />
          <span className="ml-auto text-[11px] font-mono text-muted-foreground tabular-nums">
            총 {total.toLocaleString()}건
          </span>
        </div>
        <div className="relative">
          <Search className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setOffset(0);
            }}
            placeholder="사건번호 (예: 2019도1503), 사건명, 법원, 판시사항 키워드..."
            aria-label="판례 검색"
            className="w-full rounded-xl border border-border bg-secondary/60 pl-9 pr-3 py-2 text-sm text-foreground placeholder:text-muted-foreground outline-none focus:border-primary"
          />
        </div>
        {error && <p className="text-xs text-rose-600 dark:text-rose-400">{error}</p>}
        {loading && <p className="text-xs text-muted-foreground">검색 중...</p>}
        {!loading && !error && items.length === 0 && (
          <p className="text-xs text-muted-foreground">검색 결과가 없습니다.</p>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left: Case List */}
        <div className="lg:col-span-4 space-y-3 min-w-0">
          {items.map((c) => (
            <button
              key={c.law_id}
              type="button"
              onClick={() => openDetail(c.law_id)}
              className={`w-full text-left rounded-2xl border bg-card p-4 space-y-2 min-w-0 transition-colors hover:border-primary/60 ${
                selected?.law_id === c.law_id ? "border-primary bg-primary/5" : "border-border"
              }`}
            >
              <div className="flex items-center justify-between gap-2 min-w-0">
                <span className="rounded-md border px-2 py-0.5 text-xs font-semibold bg-primary/15 text-primary border-primary/30 truncate">
                  판례 {c.case_no || c.law_id}
                </span>
                <span className="text-[11px] font-mono text-muted-foreground shrink-0 tabular-nums">
                  {c.decided_on ?? ""}
                </span>
              </div>
              <div className="text-sm font-semibold text-card-foreground truncate">
                {c.case_name || `판례 ${c.case_no}`}
              </div>
              <div className="text-[11px] text-muted-foreground truncate">
                {[c.court, c.case_type, c.judgment_type].filter(Boolean).join(" · ")}
              </div>
              {c.holding_excerpt && (
                <p className="text-xs text-muted-foreground leading-relaxed line-clamp-3 break-words">
                  {c.holding_excerpt}
                </p>
              )}
            </button>
          ))}
          {total > PAGE_SIZE && (
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-xl border border-border bg-card px-3 py-1.5 disabled:opacity-40"
              >
                이전
              </button>
              <span className="font-mono tabular-nums">
                {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} / {total.toLocaleString()}
              </span>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-xl border border-border bg-card px-3 py-1.5 disabled:opacity-40"
              >
                다음
              </button>
            </div>
          )}
        </div>

        {/* Right: Deep Statutory Usage Audit + Cross-Precedent Comparison + Case Body */}
        <div className="lg:col-span-8 space-y-4 min-w-0">
          {detailLoading && (
            <div className="rounded-2xl border border-border bg-card p-6 text-xs text-muted-foreground">
              판례 상세 및 법령 정합성 감사 불러오는 중...
            </div>
          )}

          {!detailLoading && !selected && (
            <div className="rounded-2xl border border-border bg-card p-6 text-xs text-muted-foreground">
              왼쪽 목록에서 판례를 선택하면 법령 정합성 감사, 동일 조문 타 판례 비교, 본문이 여기 표시됩니다.
            </div>
          )}

          {selected && !detailLoading && (
            <>
              {/* Case Header & Audit Summary Stage */}
              <div className="rounded-2xl border border-border bg-card p-4 sm:p-5 space-y-4 min-w-0">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-md border border-primary/30 bg-primary/12 px-2 py-0.5 text-xs font-semibold text-primary">
                        {selected.case_no || selected.law_id}
                      </span>
                      {audit && (
                        <span
                          className={`rounded-md border px-2 py-0.5 text-xs font-semibold ${
                            OUTCOME_STYLE[audit.this_case_outcome]
                          }`}
                        >
                          {audit.this_case_outcome_label}
                        </span>
                      )}
                    </div>
                    <h2 className="text-base sm:text-lg font-semibold text-card-foreground break-words">
                      {selected.case_name || `판례 ${selected.case_no}`}
                    </h2>
                    <div className="text-[11px] font-mono text-muted-foreground break-words">
                      {selected.law_id} · {[selected.court, selected.decided_on, selected.case_type, selected.judgment_type].filter(Boolean).join(" · ")}
                    </div>
                  </div>
                  {audit && (
                    <div
                      className={`rounded-xl border px-3 py-1.5 text-xs font-semibold shrink-0 ${
                        VERDICT_META[audit.overall_verdict].style
                      }`}
                    >
                      {VERDICT_META[audit.overall_verdict].label}
                    </div>
                  )}
                </div>

                {/* Audit Summary Counters */}
                {audit && (
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                    <div className="rounded-xl border border-border bg-secondary/45 p-3 min-w-0">
                      <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                        <CheckCircle2 className="w-3.5 h-3.5 text-[var(--signal-ok)] shrink-0" />
                        <span className="truncate">옳게 사용됨</span>
                      </div>
                      <div className="mt-1 text-base font-semibold font-mono tabular-nums text-card-foreground">
                        {audit.summary_counts.valid_count} / {audit.summary_counts.cited_articles}
                      </div>
                    </div>
                    <div className="rounded-xl border border-border bg-secondary/45 p-3 min-w-0">
                      <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                        <AlertTriangle className="w-3.5 h-3.5 text-rose-500 shrink-0" />
                        <span className="truncate">조문 결함·구법 괴리</span>
                      </div>
                      <div className="mt-1 text-base font-semibold font-mono tabular-nums text-card-foreground">
                        {audit.summary_counts.defect_or_missing_count}건
                      </div>
                    </div>
                    <div className="rounded-xl border border-border bg-secondary/45 p-3 min-w-0">
                      <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                        <Link2 className="w-3.5 h-3.5 text-amber-500 shrink-0" />
                        <span className="truncate">연관 단서·위임 보완</span>
                      </div>
                      <div className="mt-1 text-base font-semibold font-mono tabular-nums text-card-foreground">
                        {audit.summary_counts.omitted_hint_count}건
                      </div>
                    </div>
                    <div className="rounded-xl border border-border bg-secondary/45 p-3 min-w-0">
                      <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                        <GitCompare className="w-3.5 h-3.5 text-primary shrink-0" />
                        <span className="truncate">상반 결론 타 판례</span>
                      </div>
                      <div className="mt-1 text-base font-semibold font-mono tabular-nums text-card-foreground">
                        {audit.summary_counts.divergent_peer_cases}건
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Section 1: Deep Statutory Usage Audit */}
              {audit && audit.statute_checks.length > 0 && (
                <section className="rounded-2xl border border-border bg-card p-4 space-y-3 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-card-foreground flex items-center gap-2 min-w-0">
                      <BookOpen className="w-4 h-4 text-primary shrink-0" />
                      <span className="truncate">인용 법령 정합성 감사 · 실제 조문 대조</span>
                    </h3>
                    <HelpHint text="판례가 인용한 각 조문을 현행 법령 DB 및 Lean 4 검증 발견과 대조해 옳게 사용됨 / 조문 결함·구법 괴리 / 연관 단서·위임 보완 후보를 표시합니다." />
                  </div>

                  <div className="space-y-3">
                    {audit.statute_checks.map((chk, idx) => {
                      const st = CHECK_STATUS_META[chk.status];
                      return (
                        <div
                          key={`${chk.raw_citation}-${idx}`}
                          className="rounded-xl border border-border bg-secondary/35 p-3.5 space-y-3 min-w-0"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                            <div className="flex flex-wrap items-center gap-2 min-w-0">
                              <span
                                className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold shrink-0 ${st.badge}`}
                              >
                                {st.label}
                              </span>
                              <span className="text-sm font-semibold text-card-foreground break-words">
                                {chk.raw_citation}
                              </span>
                            </div>
                            {chk.resolved_law_id && (
                              <span className="text-[11px] font-mono text-muted-foreground shrink-0">
                                {chk.resolved_law_id}
                              </span>
                            )}
                          </div>

                          <p className="text-xs text-muted-foreground leading-relaxed break-words">
                            {chk.status_reason}
                          </p>

                          {/* Side-by-side real statutory text & findings / omitted related */}
                          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                            <div className="rounded-xl border border-border bg-card p-3 space-y-1.5 min-w-0">
                              <div className="text-[11px] font-semibold text-primary truncate">
                                실제 조문 원문 · {chk.law_name} {chk.article_label}
                              </div>
                              <p className="text-xs text-card-foreground leading-relaxed whitespace-pre-wrap break-words">
                                {chk.article_excerpt || "조문 원문을 찾을 수 없습니다."}
                              </p>
                            </div>

                            <div className="space-y-2 min-w-0">
                              {chk.article_findings.length > 0 && (
                                <div className="rounded-xl border border-rose-500/30 bg-rose-500/8 p-3 space-y-1.5 min-w-0">
                                  <div className="text-[11px] font-semibold text-rose-700 dark:text-rose-300 flex items-center gap-1.5">
                                    <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
                                    <span>조문 검증 발견 ({chk.article_findings.length}건)</span>
                                  </div>
                                  {chk.article_findings.map((f) => (
                                    <button
                                      key={String(f.id)}
                                      type="button"
                                      onClick={() => setDetailFinding(f)}
                                      className="block w-full text-left rounded-lg border border-border bg-card/90 p-2 text-xs hover:border-primary/50 transition-colors"
                                    >
                                      <div className="font-semibold text-card-foreground">
                                        등급 {f.grade} · {f.finding_kind}
                                      </div>
                                      <div className="mt-0.5 text-muted-foreground break-words">
                                        {f.summary}
                                      </div>
                                    </button>
                                  ))}
                                </div>
                              )}

                              {chk.omitted_related.length > 0 && (
                                <div className="rounded-xl border border-amber-500/30 bg-amber-500/8 p-3 space-y-1.5 min-w-0">
                                  <div className="text-[11px] font-semibold text-amber-700 dark:text-amber-300 flex items-center gap-1.5">
                                    <Link2 className="w-3.5 h-3.5 shrink-0" />
                                    <span>연관 단서 · 위임 보완 후보 ({chk.omitted_related.length}건)</span>
                                  </div>
                                  {chk.omitted_related.map((om, oi) => (
                                    <div
                                      key={`${om.label}-${oi}`}
                                      className="rounded-lg border border-border bg-card/90 p-2 space-y-1 text-xs"
                                    >
                                      <div className="flex items-center justify-between gap-2 min-w-0">
                                        <span className="font-semibold text-card-foreground truncate">
                                          [{om.kind}] {om.label}
                                        </span>
                                        <span className="text-[10px] font-mono text-muted-foreground shrink-0">
                                          {om.law_id}
                                        </span>
                                      </div>
                                      <p className="text-muted-foreground break-words">{om.reason}</p>
                                      {om.excerpt && (
                                        <p className="text-[11px] text-card-foreground/90 border-l-2 border-amber-500/40 pl-2 break-words">
                                          {om.excerpt}
                                        </p>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              )}

                              {chk.article_findings.length === 0 && chk.omitted_related.length === 0 && (
                                <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/8 p-3 text-xs text-emerald-700 dark:text-emerald-300">
                                  해당 조문에 등록된 결함이나 누락된 연관 단서·위임 후보가 없습니다.
                                </div>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}

              {/* Section 2: Cross-Precedent Outcome Comparison */}
              {audit && audit.peer_comparisons.length > 0 && (
                <section className="rounded-2xl border border-border bg-card p-4 space-y-3 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-card-foreground flex items-center gap-2 min-w-0">
                      <GitCompare className="w-4 h-4 text-primary shrink-0" />
                      <span className="truncate">동일 조문 타 판례 결론 비교</span>
                    </h3>
                    <HelpHint text="같은 법령·조문을 인용한 다른 판례들의 결론을 비교합니다. 현재 판례와 상반되는 결론은 강조 표시되며 클릭 한 번으로 해당 판례로 이동할 수 있습니다." />
                  </div>

                  <div className="space-y-3">
                    {audit.peer_comparisons.map((grp, gi) => (
                      <div
                        key={`${grp.shared_citation}-${gi}`}
                        className="rounded-xl border border-border bg-secondary/35 p-3.5 space-y-2.5 min-w-0"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                          <div className="text-xs font-semibold text-card-foreground truncate">
                            공통 인용: {grp.shared_citation}
                          </div>
                          <div className="flex items-center gap-2 text-[11px] font-mono tabular-nums shrink-0">
                            <span className="text-muted-foreground">
                              동일 결론 {grp.same_outcome_count}
                            </span>
                            <span
                              className={
                                grp.divergent_outcome_count > 0
                                  ? "font-semibold text-rose-600 dark:text-rose-400"
                                  : "text-muted-foreground"
                              }
                            >
                              상반 결론 {grp.divergent_outcome_count}
                            </span>
                          </div>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                          {grp.peers.map((peer) => (
                            <button
                              key={`${grp.shared_citation}-${peer.law_id}`}
                              type="button"
                              onClick={() => openDetail(peer.law_id)}
                              className={`w-full text-left rounded-xl border p-3 space-y-1.5 min-w-0 transition-colors hover:border-primary ${
                                peer.is_divergent
                                  ? "border-rose-500/45 bg-rose-500/8"
                                  : "border-border bg-card"
                              }`}
                            >
                              <div className="flex items-center justify-between gap-2 min-w-0">
                                <div className="flex items-center gap-1.5 min-w-0">
                                  <span className="text-xs font-mono font-semibold text-primary truncate">
                                    {peer.case_no}
                                  </span>
                                  {peer.is_divergent && (
                                    <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0 text-[10px] font-semibold text-rose-700 dark:text-rose-300 shrink-0">
                                      상반 결론
                                    </span>
                                  )}
                                </div>
                                <ArrowUpRight className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
                              </div>
                              <div className="text-xs font-semibold text-card-foreground truncate">
                                {peer.case_name}
                              </div>
                              <div className="flex flex-wrap items-center justify-between gap-1 text-[11px]">
                                <span
                                  className={`rounded border px-1.5 py-0 text-[10px] font-semibold ${
                                    OUTCOME_STYLE[peer.outcome]
                                  }`}
                                >
                                  {peer.outcome_label}
                                </span>
                                <span className="font-mono text-muted-foreground tabular-nums">
                                  {peer.court} · {peer.decided_on ?? ""}
                                </span>
                              </div>
                              {peer.holding_excerpt && (
                                <p className="text-[11px] text-muted-foreground line-clamp-2 break-words">
                                  {peer.holding_excerpt}
                                </p>
                              )}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Section 3: Metadata & Case Body */}
              <div className="rounded-2xl border border-border bg-card p-4 space-y-4 min-w-0">
                <dl className="grid grid-cols-[72px_1fr] gap-x-3 gap-y-1.5 text-xs">
                  {(
                    [
                      ["법원", selected.court],
                      ["선고일", selected.decided_on ?? ""],
                      ["사건종류", selected.case_type],
                      ["판결유형", selected.judgment_type],
                      ["참조조문", selected.cited_statutes],
                      ["참조판례", selected.cited_cases],
                    ] as const
                  )
                    .filter(([, v]) => v)
                    .map(([k, v]) => (
                      <div key={k} className="contents">
                        <dt className="text-muted-foreground">{k}</dt>
                        <dd className="text-card-foreground whitespace-pre-wrap break-words min-w-0">
                          {v}
                        </dd>
                      </div>
                    ))}
                </dl>

                {selected.holding.trim().length > 0 && (
                  <section className="space-y-1.5">
                    <h3 className="text-xs font-semibold text-card-foreground">판시사항</h3>
                    <p className="text-xs text-muted-foreground leading-relaxed whitespace-pre-wrap break-words">
                      {selected.holding}
                    </p>
                  </section>
                )}

                {filterVisibleCaseSections(selected.holding, selected.sections).map((sec, i) => (
                  <section key={`${sec.title}-${i}`} className="space-y-1.5">
                    <h3 className="text-xs font-semibold text-card-foreground">{sec.title}</h3>
                    <p className="text-xs text-muted-foreground leading-relaxed whitespace-pre-wrap break-words">
                      {sec.text}
                    </p>
                  </section>
                ))}

                {selected.cited_laws.length > 0 && (
                  <section className="space-y-1.5">
                    <h3 className="text-xs font-semibold text-card-foreground">
                      인용 법령 ({selected.cited_laws.length})
                    </h3>
                    <ul className="space-y-1 text-xs text-muted-foreground">
                      {selected.cited_laws.map((c) => (
                        <li key={c.law_id} className="flex justify-between gap-2 min-w-0">
                          <span className="truncate text-card-foreground">{c.name}</span>
                          <span className="shrink-0">{c.level}</span>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}

                {selected.findings.length > 0 && (
                  <section className="space-y-1.5">
                    <h3 className="text-xs font-semibold text-card-foreground">
                      연계 검증 발견 ({selected.findings.length})
                    </h3>
                    <div className="space-y-1.5">
                      {selected.findings.map((f) => (
                        <button
                          key={String(f.id)}
                          type="button"
                          onClick={() => setDetailFinding(f)}
                          className="block w-full text-left rounded-xl border border-border bg-secondary/45 hover:border-primary/40 p-2.5 text-xs transition-colors"
                        >
                          <span className="font-semibold text-card-foreground">
                            등급 {f.grade} · {f.finding_kind}
                          </span>
                          <span className="text-muted-foreground"> — {f.summary}</span>
                        </button>
                      ))}
                    </div>
                  </section>
                )}
              </div>
            </>
          )}
        </div>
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
