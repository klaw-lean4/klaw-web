import { useEffect, useState } from "react";
import {
  CheckCircle2,
  KeyRound,
  RefreshCw,
  Rocket,
  RotateCcw,
  Server,
  ShieldCheck,
  Terminal,
  X,
  XCircle,
} from "lucide-react";

interface ReleaseItem {
  sha: string;
  active: boolean;
  mtime: number;
}

interface HostingComp {
  active_sha: string;
  service_active: boolean;
  releases: ReleaseItem[];
}

interface RepoSyncItem {
  name: string;
  develop_sha: string;
  main_sha: string;
}

interface OpsStatusResponse {
  hosting: {
    serve: HostingComp;
    portal: HostingComp;
  };
  repos: RepoSyncItem[];
  synced_at: number;
  job: {
    state: string;
    action: string;
    detail: string;
    rc: number | null;
    updated_at: number;
  };
  log_tail: string;
  scheduled_build: {
    state: string;
    snap: string;
    job_name: string;
    detail: string;
    rc: number | null;
  } | null;
}

export function OpsDeployModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [status, setStatus] = useState<OpsStatusResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [apiKey, setApiKey] = useState<string>(() =>
    typeof window !== "undefined" ? sessionStorage.getItem("klaw_ops_key") ?? "" : "",
  );
  const [authed, setAuthed] = useState(false);
  const [authMsg, setAuthMsg] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [rollbackSha, setRollbackSha] = useState<{ serve: string; portal: string }>({
    serve: "",
    portal: "",
  });

  async function fetchStatus() {
    setLoading(true);
    try {
      const r = await fetch("/v1/ops/status", { cache: "no-store" });
      if (r.ok) {
        const d = (await r.json()) as OpsStatusResponse;
        setStatus(d);
        setRollbackSha((prev) => ({
          serve: prev.serve || d.hosting.serve.releases.find((x) => !x.active)?.sha || "",
          portal: prev.portal || d.hosting.portal.releases.find((x) => !x.active)?.sha || "",
        }));
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    void fetchStatus();
    const id = window.setInterval(() => void fetchStatus(), 5000);
    return () => window.clearInterval(id);
  }, [open]);

  async function handleAuthCheck() {
    setAuthMsg(null);
    const trimmed = apiKey.trim();
    if (!trimmed) {
      setAuthMsg("포털 인증 키를 입력하세요.");
      return;
    }
    const r = await fetch("/v1/ops/auth-check", {
      method: "POST",
      headers: { Authorization: `Bearer ${trimmed}` },
    });
    if (r.ok) {
      sessionStorage.setItem("klaw_ops_key", trimmed);
      setAuthed(true);
      setAuthMsg("인증 완료 — 원클릭 재배포 및 롤백이 활성화되었습니다.");
    } else {
      setAuthed(false);
      setAuthMsg("인증 실패 (401) — 포털 키를 다시 확인하세요.");
    }
  }

  async function triggerRedeploy(target: "portal" | "serve" | "all-hosting" | "sync-develop") {
    if (busy) return;
    setBusy(true);
    setActionMsg(null);
    try {
      const r = await fetch("/v1/ops/redeploy", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey.trim()}`,
        },
        body: JSON.stringify({ target }),
      });
      if (r.ok) {
        setActionMsg(`요청 접수됨: ${target} — 아래 로그에서 진행 상황을 확인하세요.`);
        window.setTimeout(() => void fetchStatus(), 1200);
      } else {
        setActionMsg(`요청 실패 (HTTP ${r.status}) — 포털 키 인증을 확인하세요.`);
      }
    } finally {
      setBusy(false);
    }
  }

  async function triggerRollback(component: "serve" | "portal") {
    const sha = rollbackSha[component];
    if (!sha || busy) return;
    setBusy(true);
    setActionMsg(null);
    try {
      const r = await fetch("/v1/ops/rollback", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey.trim()}`,
        },
        body: JSON.stringify({ component, sha }),
      });
      if (r.ok) {
        setActionMsg(`롤백 요청됨: ${component}@${sha.slice(0, 8)}`);
        window.setTimeout(() => void fetchStatus(), 1500);
      } else {
        setActionMsg(`롤백 실패 (HTTP ${r.status})`);
      }
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="ops-deploy-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-4xl max-h-[86vh] overflow-y-auto rounded-[20px] border border-border bg-card text-foreground shadow-2xl p-5 sm:p-6 space-y-5"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-xl bg-primary/15 border border-primary/35 flex items-center justify-center shrink-0">
              <Rocket className="w-4 h-4 text-primary" />
            </div>
            <div className="min-w-0">
              <h2 id="ops-deploy-title" className="font-display text-base font-normal tracking-tight truncate">
                서버 배포 · 자동 동기화 운영 패널
              </h2>
              <p className="text-xs text-muted-foreground truncate">
                develop 머지 시 툴체인·미러 자동 갱신 · main 머지 시 무승인 즉시 프로덕션 재배포
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => void fetchStatus()}
              className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary px-3 py-1.5 text-xs font-medium hover:bg-secondary/80"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              새로고침
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="운영 패널 닫기"
              className="rounded-full border border-border bg-secondary p-1.5 hover:bg-secondary/80"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Auth bar */}
        <div className="rounded-2xl border border-border bg-secondary/45 p-3.5 flex flex-col sm:flex-row sm:items-center gap-2.5">
          <div className="flex items-center gap-2 text-xs font-medium shrink-0">
            <KeyRound className="w-4 h-4 text-primary" />
            <span>포털 인증 키</span>
          </div>
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="Bearer 포털 키 입력 (재배포·롤백 실행 시 필요)"
            className="flex-1 min-w-0 rounded-xl border border-border bg-background px-3 py-1.5 text-xs font-mono"
          />
          <button
            type="button"
            onClick={() => void handleAuthCheck()}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-primary px-3.5 py-1.5 text-xs font-medium text-white shrink-0"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            {authed ? "인증됨" : "키 확인"}
          </button>
        </div>
        {authMsg && <p className="text-xs text-muted-foreground">{authMsg}</p>}

        {/* Active Hosting + Quick Redeploy */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {(["portal", "serve"] as const).map((comp) => {
            const info = status?.hosting[comp];
            const label = comp === "portal" ? "웹 포털 (klaw-web)" : "백엔드 API (klaw-serve)";
            const rollbackCandidates = info?.releases.filter((r) => !r.active) ?? [];
            return (
              <div key={comp} className="rounded-2xl border border-border bg-secondary/35 p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <Server className="w-4 h-4 text-primary shrink-0" />
                    <span className="text-xs font-semibold truncate">{label}</span>
                  </div>
                  <span className="inline-flex items-center gap-1 text-[11px] font-mono">
                    {info?.service_active ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-[var(--signal-ok)]" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-destructive" />
                    )}
                    {info?.active_sha ? info.active_sha.slice(0, 8) : "미상"}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={!authed || busy}
                    onClick={() => void triggerRedeploy(comp)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-primary/40 bg-primary/15 px-3 py-1.5 text-xs font-medium text-primary disabled:opacity-40"
                  >
                    <Rocket className="w-3.5 h-3.5" />
                    즉시 재배포
                  </button>
                  {rollbackCandidates.length > 0 && (
                    <div className="flex items-center gap-1.5">
                      <select
                        value={rollbackSha[comp]}
                        onChange={(e) => setRollbackSha((p) => ({ ...p, [comp]: e.target.value }))}
                        className="rounded-lg border border-border bg-background px-2 py-1 text-[11px] font-mono"
                      >
                        {rollbackCandidates.map((r) => (
                          <option key={r.sha} value={r.sha}>
                            {r.sha.slice(0, 8)}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        disabled={!authed || busy}
                        onClick={() => void triggerRollback(comp)}
                        className="inline-flex items-center gap-1 rounded-xl border border-border bg-secondary px-2.5 py-1 text-[11px] font-medium disabled:opacity-40"
                      >
                        <RotateCcw className="w-3 h-3" />
                        롤백
                      </button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* Global Actions */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={!authed || busy}
            onClick={() => void triggerRedeploy("all-hosting")}
            className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-3.5 py-2 text-xs font-medium text-white disabled:opacity-40"
          >
            <Rocket className="w-3.5 h-3.5" />
            전체 호스팅(API + 포털) 일괄 재배포
          </button>
          <button
            type="button"
            disabled={!authed || busy}
            onClick={() => void triggerRedeploy("sync-develop")}
            className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-secondary px-3.5 py-2 text-xs font-medium disabled:opacity-40"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            8개 레포 develop 미러 즉시 동기화
          </button>
          {status?.scheduled_build && (
            <span className="ml-auto text-[11px] font-mono text-muted-foreground">
              예약 코퍼스 빌드: {status.scheduled_build.state} ({status.scheduled_build.snap})
            </span>
          )}
        </div>
        {actionMsg && <p className="text-xs font-medium text-primary">{actionMsg}</p>}

        {/* 8-Repo Sync Grid */}
        {status?.repos && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            {status.repos.map((r) => (
              <div key={r.name} className="rounded-xl border border-border bg-secondary/30 px-3 py-2 min-w-0">
                <div className="text-xs font-semibold truncate">{r.name}</div>
                <div className="text-[11px] font-mono text-muted-foreground truncate">
                  dev: {r.develop_sha ? r.develop_sha.slice(0, 7) : "–"} · main:{" "}
                  {r.main_sha ? r.main_sha.slice(0, 7) : "–"}
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Recessed OLED Deploy Log */}
        <div className="rounded-[18px] bg-[#0d1113] border border-white/10 p-4 text-[#e6ecea] space-y-2">
          <div className="flex items-center justify-between text-[11px] font-mono text-[#8a9599]">
            <span className="inline-flex items-center gap-1.5">
              <Terminal className="w-3.5 h-3.5 text-primary" />
              최근 배포 · 동기화 로그 ({status?.job.state ?? "idle"})
            </span>
            <span>{status?.job.detail || "대기 중"}</span>
          </div>
          <pre className="text-[11px] font-mono leading-relaxed max-h-44 overflow-y-auto whitespace-pre-wrap break-all text-[#c5d0cd]">
            {status?.log_tail || "기록된 배포 로그가 없습니다."}
          </pre>
        </div>
      </div>
    </div>
  );
}
