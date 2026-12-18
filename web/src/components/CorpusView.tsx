import { useEffect, useMemo, useState } from "react";
import { Filter, Search, ShieldAlert } from "lucide-react";
import { listFindings } from "../api/client";
import type { VerifyFinding } from "../types";
import { HelpHint } from "./HelpHint";
import { FindingDetailModal } from "./FindingDetailModal";

const GRADES = ["ALL", "A", "B", "C", "M"] as const;
const PAGE_SIZE = 50;

// 결함 단정이 아닌 기계적 검토 신호. 삭제하지 않고 배지로 분리 표시한다.
const SIGNAL_KINDS = new Set(["paraJump", "itemJump", "delegationUnreceived"]);

const GRADE_META: Record<
  "A" | "B" | "C" | "M",
  { label: string; color: string; badge: string }
> = {
  A: {
    label: "등급 A · 인용/형식 결함",
    color: "#ef4444",
    badge: "bg-rose-500/12 text-rose-700 dark:text-rose-300 border-rose-500/30",
  },
  B: {
    label: "등급 B · 적합 조건 해소",
    color: "#10b981",
    badge: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  },
  C: {
    label: "등급 C · 규범 충돌 후보",
    color: "#f59e0b",
    badge: "bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30",
  },
  M: {
    label: "등급 M · 정의 불일치/기타",
    color: "#0ea5e9",
    badge: "bg-sky-500/12 text-sky-700 dark:text-sky-300 border-sky-500/30",
  },
};

export function CorpusView() {
  const [grade, setGrade] = useState<string>("ALL");
  const [query, setQuery] = useState<string>("");
  const [visibleCount, setVisibleCount] = useState<number>(PAGE_SIZE);
  const [allFindings, setAllFindings] = useState<VerifyFinding[]>([]);
  const [selected, setSelected] = useState<VerifyFinding | null>(null);

  useEffect(() => {
    void listFindings(undefined, "ALL").then(setAllFindings);
  }, []);

  useEffect(() => {
    setVisibleCount(PAGE_SIZE);
  }, [grade, query]);

  const gradeCounts = useMemo(() => {
    const counts = { A: 0, B: 0, C: 0, M: 0 };
    for (const f of allFindings) {
      if (f.grade in counts) counts[f.grade] += 1;
    }
    return counts;
  }, [allFindings]);

  const totalCount = Math.max(1, allFindings.length);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return allFindings.filter((f) => {
      if (grade !== "ALL" && f.grade !== grade) return false;
      if (!q) return true;
      return (
        (f.law_name ?? "").toLowerCase().includes(q) ||
        f.law_id.toLowerCase().includes(q) ||
        f.summary.toLowerCase().includes(q) ||
        f.finding_kind.toLowerCase().includes(q) ||
        f.lean_theorem.toLowerCase().includes(q)
      );
    });
  }, [allFindings, grade, query]);

  const visibleFindings = useMemo(
    () => filtered.slice(0, visibleCount),
    [filtered, visibleCount]
  );
  const remaining = Math.max(0, filtered.length - visibleFindings.length);

  return (
    <div className="space-y-4">
      {/* Header + Filter */}
      <div className="rounded-2xl border border-border bg-card p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-card-foreground">
            <ShieldAlert className="w-4 h-4 text-primary shrink-0" />
            <span>코퍼스 검증 발견 탐색 (등급 A·B·C·M)</span>
            <HelpHint text="A는 인용·형식 결함, B는 적합 조건 해소(증명 완료), C는 규범 충돌 후보, M은 정의 불일치 및 기타 검토 대상을 의미합니다." />
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Filter className="w-3.5 h-3.5 text-muted-foreground mr-1" />
            {GRADES.map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => setGrade(g)}
                className={`rounded-xl px-3 py-1 text-xs font-semibold border transition-colors ${
                  grade === g
                    ? "border-primary bg-primary text-primary-foreground"
                    : "border-border bg-secondary/70 text-muted-foreground hover:text-foreground"
                }`}
              >
                {g === "ALL" ? `전체 (${allFindings.length})` : `등급 ${g} (${gradeCounts[g]})`}
              </button>
            ))}
          </div>
        </div>

        {/* Keyword Search */}
        <div className="relative">
          <Search className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="법령명, law_id, 발견 요약, Lean 4 정리명 검색..."
            aria-label="코퍼스 발견 키워드 검색"
            className="w-full rounded-xl border border-input bg-secondary/70 pl-9 pr-3 py-2 text-xs sm:text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
          />
        </div>

        {/* Grade Distribution Stacked Bar */}
        <div className="space-y-2">
          <div className="h-3.5 w-full rounded-full bg-secondary overflow-hidden flex border border-border">
            {(["A", "B", "C", "M"] as const).map((g) => {
              const cnt = gradeCounts[g];
              if (cnt === 0) return null;
              const pct = (cnt / totalCount) * 100;
              return (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGrade((prev) => (prev === g ? "ALL" : g))}
                  aria-label={`${GRADE_META[g].label} ${cnt}건`}
                  style={{
                    width: `${pct}%`,
                    backgroundColor: GRADE_META[g].color,
                  }}
                  className="h-full transition-opacity hover:opacity-85"
                />
              );
            })}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
            <div className="flex flex-wrap items-center gap-3">
              {(["A", "B", "C", "M"] as const).map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGrade((prev) => (prev === g ? "ALL" : g))}
                  className="inline-flex items-center gap-1.5 hover:text-foreground"
                >
                  <span
                    className="w-2.5 h-2.5 rounded-full shrink-0"
                    style={{ backgroundColor: GRADE_META[g].color }}
                  />
                  <span>{GRADE_META[g].label}</span>
                  <span className="font-mono font-semibold tabular-nums text-card-foreground">
                    {gradeCounts[g]}
                  </span>
                </button>
              ))}
            </div>
            <span className="font-mono tabular-nums">
              표시 {visibleFindings.length.toLocaleString()} / 필터 {filtered.length.toLocaleString()}건 (전체{" "}
              {allFindings.length.toLocaleString()}건)
            </span>
          </div>
        </div>
      </div>

      {/* Findings Grid */}
      {visibleFindings.length === 0 ? (
        <div className="rounded-2xl border border-border bg-card p-8 text-center text-xs text-muted-foreground">
          검색 조건에 해당하는 발견이 없습니다.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {visibleFindings.map((f) => (
            <button
              key={String(f.id)}
              type="button"
              onClick={() => setSelected(f)}
              aria-label={`${f.law_name ?? f.law_id} 발견 상세 보기`}
              className="rounded-2xl border border-border bg-card p-4 space-y-2 min-w-0 text-left cursor-pointer transition-colors hover:border-primary/40 focus-visible:outline-2 focus-visible:outline-primary"
            >
              <div className="flex items-center justify-between gap-2 min-w-0">
                <span
                  className={`rounded-md border px-2 py-0.5 text-xs font-semibold truncate ${
                    GRADE_META[f.grade]?.badge ?? "bg-primary/15 text-primary border-primary/30"
                  }`}
                >
                  등급 {f.grade} · {f.finding_kind}
                  {SIGNAL_KINDS.has(f.finding_kind) ? " · 기계적 신호" : ""}
                </span>
                <span className="text-[11px] font-mono text-muted-foreground shrink-0">
                  {f.law_id}
                </span>
              </div>
              <div className="text-sm font-semibold text-card-foreground truncate">
                {f.law_name ?? f.law_id}
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed break-words">
                {f.summary}
                {(f.merged_count ?? 1) > 1 ? ` · 동일 발견 ${f.merged_count}건 합침` : ""}
              </p>
              <div className="pt-1 text-[11px] font-mono text-muted-foreground flex items-center justify-between gap-2 min-w-0">
                <span className="truncate">{f.lean_theorem}</span>
                <span className="shrink-0 tabular-nums">{f.snap_date}</span>
              </div>
            </button>
          ))}
        </div>
      )}

      {remaining > 0 && (
        <div className="flex justify-center pt-1">
          <button
            type="button"
            onClick={() => setVisibleCount((prev) => prev + PAGE_SIZE)}
            className="rounded-xl border border-border bg-card hover:border-primary/50 px-5 py-2 text-xs font-semibold text-card-foreground transition-colors"
          >
            더 보기 ({Math.min(PAGE_SIZE, remaining).toLocaleString()}건 추가 · 남은 {remaining.toLocaleString()}건)
          </button>
        </div>
      )}

      {selected && (
        <FindingDetailModal finding={selected} onClose={() => setSelected(null)} />
      )}
    </div>
  );
}
