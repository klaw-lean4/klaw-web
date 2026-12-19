import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Hammer,
  Loader2,
  XCircle,
} from "lucide-react";
import { getBuildsStatus } from "../api/client";
import type { BuildJob, BuildsStatus } from "../types";
import { HelpHint } from "./HelpHint";

function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec)) return "미상";
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}초`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}분 ${s % 60}초`;
  const h = Math.floor(m / 60);
  return `${h}시간 ${m % 60}분`;
}

function fmtClock(epochSec: number | null | undefined): string {
  if (!epochSec) return "미상";
  return new Date(epochSec * 1000).toLocaleTimeString("ko-KR", { hour12: false });
}

function stageIcon(state: string) {
  if (state === "done") return <CheckCircle2 className="w-3.5 h-3.5 text-[var(--signal-ok)] shrink-0" />;
  if (state === "running") return <Loader2 className="w-3.5 h-3.5 text-primary animate-spin shrink-0" />;
  if (state === "failed") return <XCircle className="w-3.5 h-3.5 text-destructive shrink-0" />;
  return <Clock className="w-3.5 h-3.5 text-muted-foreground shrink-0" />;
}

function BuildCard({ build }: { build: BuildJob }) {
  const [logOpen, setLogOpen] = useState(false);
  const pct = build.progress_pct == null ? null : Math.min(100, Math.max(0, build.progress_pct));
  const doneCount = build.stages.filter((s) => s.state === "done").length;
  return (
    <div className="rounded-2xl border border-border bg-card p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Hammer className="w-4 h-4 text-primary shrink-0" />
          <span className="text-sm font-semibold truncate">{build.name}</span>
          <span className="rounded-full bg-secondary px-2 py-0.5 text-[11px] font-mono shrink-0">
            {build.state}
          </span>
          {build.snap && (
            <span className="text-[11px] font-mono text-muted-foreground shrink-0">
              스냅샷 {build.snap}
            </span>
          )}
        </div>
        <span className="text-[11px] font-mono text-muted-foreground tabular-nums">
          시작 {fmtClock(build.started_at)} · 경과 {fmtDuration(build.elapsed_sec)}
          {build.eta_sec != null && (
            <>
              {build.started_at != null
                ? <> · 예상 완료 {fmtClock(build.started_at + build.elapsed_sec + build.eta_sec)} (남은 {fmtDuration(build.eta_sec)})</>
                : <> · 남은 {fmtDuration(build.eta_sec)}</>}
            </>
          )}
        </span>
      </div>

      <div className="space-y-1.5">
        <div className="h-2.5 rounded-full bg-secondary overflow-hidden" role="progressbar"
          aria-valuenow={pct ?? undefined} aria-valuemin={0} aria-valuemax={100}>
          <div
            className={`h-full rounded-full ${build.state === "failed" ? "bg-destructive" : "bg-primary"} ${pct == null ? "w-1/3 animate-pulse" : ""}`}
            style={pct == null ? undefined : { width: `${pct}%` }}
          />
        </div>
        <div className="flex justify-between text-[11px] font-mono text-muted-foreground tabular-nums">
          <span>
            {pct == null
              ? build.stages.length === 0
                ? "진행률 미상 (단계 기록 없음)"
                : "진행률 미상 (예상 시간 없음)"
              : `${pct.toFixed(1)}%`}
          </span>
          <span>단계 {doneCount}/{build.stages.length} 완료</span>
        </div>
      </div>

      {build.failures.length > 0 && (
        <div className="rounded-xl border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 space-y-1">
          {build.failures.map((f) => (
            <div key={f.stage} className="flex items-start gap-2 text-xs">
              <AlertTriangle className="w-3.5 h-3.5 text-destructive shrink-0 mt-0.5" />
              <span className="min-w-0 break-words">
                <span className="font-mono font-semibold">{f.stage}</span> 실패 (rc {f.rc})
                {f.detail && <span className="text-muted-foreground"> — {f.detail}</span>}
              </span>
            </div>
          ))}
        </div>
      )}

      {build.stages.length > 0 ? (
        <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-4 gap-y-1.5 text-xs">
          {build.stages.map((s) => (
            <li key={s.name} className="flex items-center gap-2 min-w-0">
              {stageIcon(s.state)}
              <span className="font-mono truncate">{s.name}</span>
              <span className="ml-auto font-mono text-[11px] text-muted-foreground tabular-nums shrink-0">
                {s.state === "failed" ? `rc ${s.rc}` : fmtDuration(s.seconds)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">기록된 단계가 없습니다. 빌드가 아직 첫 단계를 마치지 않았거나 상태 파일이 없습니다.</p>
      )}

      {build.log_tail && (
        <div>
          <button type="button" onClick={() => setLogOpen((v) => !v)}
            className="inline-flex items-center gap-1 text-xs font-medium text-primary">
            {logOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            빌드 로그 (최근)
          </button>
          {logOpen && (
            <pre className="mt-2 rounded-xl bg-[#0d1113] border border-white/10 p-3.5 text-[11px] font-mono leading-relaxed max-h-64 overflow-y-auto whitespace-pre-wrap break-all text-[#c5d0cd]">
              {build.log_tail}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

export function BuildProgressView() {
  const [data, setData] = useState<BuildsStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let closed = false;
    const load = async () => {
      const live = await getBuildsStatus();
      if (closed) return;
      if (live) {
        setData(live);
        setError(null);
      } else {
        setError("빌드 상태 API에 닿지 못했습니다. 오프라인이거나 운영 프록시가 꺼져 있습니다.");
      }
    };
    void load();
    const id = window.setInterval(() => void load(), 5000);
    return () => {
      closed = true;
      window.clearInterval(id);
    };
  }, []);

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Hammer className="w-4 h-4 text-primary shrink-0" />
          <h2 className="font-display text-base sm:text-lg font-normal">현재 빌드 과정</h2>
          <HelpHint text="코퍼스 빌드의 단계별 진행, 경과·예상 완료, 실패 원인, 최근 로그와 자원 큐 대기열을 5초마다 갱신합니다." />
        </div>
        {data && (
          <span className="text-[11px] font-mono text-muted-foreground tabular-nums">
            갱신 {fmtClock(data.updated_at)}
          </span>
        )}
      </div>

      {error && (
        <div className="rounded-2xl border border-destructive/40 bg-destructive/10 p-5 text-sm">
          {error}
          {data && <> 마지막으로 받은 상태를 그대로 표시하고 있습니다 (갱신 {fmtClock(data.updated_at)}).</>}
        </div>
      )}
      {!data && !error && (
        <div className="rounded-2xl border border-border bg-card p-8 text-sm text-muted-foreground">
          빌드 상태 불러오는 중...
        </div>
      )}
      {data && data.builds.length === 0 && (
        <div className="rounded-2xl border border-border bg-card p-5 text-sm text-muted-foreground">
          현재 기록된 빌드가 없습니다.
        </div>
      )}
      {data?.builds.map((b) => <BuildCard key={b.name} build={b} />)}

      {data && data.queue.available === false && (
        <div className="rounded-2xl border border-border bg-card p-5 text-xs text-muted-foreground">
          자원 큐 상태를 불러오지 못했습니다 (큐 상태 명령이 없거나 응답하지 않음).
        </div>
      )}

      {data && (data.queue.running.length > 0 || data.queue.waiting.length > 0) && (
        <div className="rounded-2xl border border-border bg-card p-5 space-y-2 text-xs">
          <div className="text-sm font-semibold">자원 큐</div>
          {data.queue.running.map((j) => (
            <div key={j.name} className="flex flex-wrap gap-x-3 font-mono">
              <span className="text-[var(--signal-ok)]">실행 중</span>
              <span className="truncate">{j.name}</span>
              <span className="text-muted-foreground tabular-nums">
                시작 {fmtClock(j.started_at)}
                {j.mem_used_gb != null && <> · 메모리 {j.mem_used_gb}/{j.mem_limit_gb ?? "?"}GB</>}
                {j.cores != null && <> · {j.cores}코어</>}
              </span>
            </div>
          ))}
          {data.queue.waiting.map((j) => (
            <div key={j.name} className="flex flex-wrap gap-x-3 font-mono">
              <span className="text-muted-foreground">대기 중</span>
              <span className="truncate">{j.name}</span>
              {j.eta_sec != null && (
                <span className="text-muted-foreground tabular-nums">예상 시작 {fmtDuration(j.eta_sec)} 후</span>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
