import { useCallback, useEffect, useRef, useState } from "react";
import { AudioWaveform, Building2, PhoneCall, Plus, RefreshCw, ShieldAlert } from "lucide-react";
import { fetchHealth, fetchOpsState, fetchTenants } from "./api";
import LatencyWaterfall from "./components/LatencyWaterfall";
import MobileCallPage from "./components/MobileCallPage";
import OnboardTenantModal from "./components/OnboardTenantModal";
import OpsAndEvalsPanel from "./components/OpsAndEvalsPanel";
import VoiceStage from "./components/VoiceStage";
import type {
  HealthResponse,
  OpsStateResponse,
  TenantInfo,
  ToolExecutionRecord,
  VoiceTurn,
} from "./types";

export default function App() {
  const pathname = typeof window !== "undefined" ? window.location.pathname : "/";
  if (pathname.startsWith("/call/")) {
    const slug = decodeURIComponent(pathname.slice("/call/".length).split("/")[0] || "praxis-dr-weber");
    return <MobileCallPage initialTenantId={slug} />;
  }
  return <OperatorConsole />;
}

function OperatorConsole() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [tenants, setTenants] = useState<TenantInfo[]>([]);
  const [activeTenantId, setActiveTenantId] = useState<string>("praxis-dr-weber");
  const [opsState, setOpsState] = useState<OpsStateResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [latestTurn, setLatestTurn] = useState<VoiceTurn | null>(null);
  const [liveTools, setLiveTools] = useState<ToolExecutionRecord[]>([]);
  const [showOnboard, setShowOnboard] = useState(false);

  const loadingMetaRef = useRef(false);

  const loadMeta = useCallback(async (preferredTenantId?: string, clearError = true) => {
    if (loadingMetaRef.current) return;
    loadingMetaRef.current = true;
    if (clearError) {
      setHealthError(null);
    }
    try {
      const [h, tList] = await Promise.all([fetchHealth(), fetchTenants()]);
      setHealthError(null);
      setHealth(h);
      setTenants(tList);
      const chosen =
        preferredTenantId && tList.some((t) => t.id === preferredTenantId)
          ? preferredTenantId
          : tList.some((t) => t.id === activeTenantId)
            ? activeTenantId
            : tList[0]?.id ?? "praxis-dr-weber";
      if (chosen !== activeTenantId) {
        setActiveTenantId(chosen);
      }
      const ops = await fetchOpsState(chosen);
      setOpsState(ops);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Backend unreachable");
    } finally {
      loadingMetaRef.current = false;
    }
  }, [activeTenantId]);

  const loadOpsForTenant = useCallback(async (tenantId: string) => {
    try {
      const [ops, tList] = await Promise.all([fetchOpsState(tenantId), fetchTenants()]);
      setOpsState(ops);
      setTenants(tList);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Backend unreachable");
    }
  }, []);

  useEffect(() => {
    void loadMeta();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (health && tenants.length > 0) return;
    const timer = window.setInterval(() => {
      void loadMeta(undefined, false);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [health, tenants.length, loadMeta]);

  const handleSelectTenant = (tenantId: string) => {
    setActiveTenantId(tenantId);
    setLiveTools([]);
    setLatestTurn(null);
    void loadOpsForTenant(tenantId);
  };

  const handleTurnComplete = useCallback(
    (turn: VoiceTurn) => {
      setLatestTurn(turn);
      void loadOpsForTenant(turn.tenant_id);
    },
    [loadOpsForTenant],
  );

  const handleLiveToolEvent = useCallback((tool: ToolExecutionRecord) => {
    setLiveTools((prev) => [tool, ...prev].slice(0, 30));
  }, []);

  const handleTenantCreated = (created: TenantInfo) => {
    setShowOnboard(false);
    setTenants((prev) => [...prev, created]);
    handleSelectTenant(created.id);
  };

  const activeTenant = tenants.find((t) => t.id === activeTenantId) ?? opsState?.tenant ?? null;

  return (
    <div className="flex h-screen w-full flex-col bg-slate-950 text-slate-100">
      {/* Top Header */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 bg-slate-900/70 px-5 py-2.5">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-400 ring-1 ring-indigo-500/30">
            <AudioWaveform className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-white">
              VoxOps — Multi-Tenant AI Phone Receptionist
            </div>
            <div className="text-[11px] text-slate-400">
              {health
                ? `${health.total_tenants} Customer Offices • ${health.stt_model} → ${health.llm_model} → ${health.tts_model}`
                : "Doctors, Agencies, Tax Offices & Ops Support"}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <a
            href={`/call/${encodeURIComponent(activeTenantId)}`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25"
          >
            <PhoneCall className="h-3.5 w-3.5" />
            Free Web Call
          </a>
          <button
            type="button"
            onClick={() => setShowOnboard(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
          >
            <Plus className="h-3.5 w-3.5" />
            Onboard Customer
          </button>

          {healthError ? (
            <button
              type="button"
              onClick={() => void loadMeta()}
              className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/10 px-3 py-1 text-xs text-rose-300"
            >
              <ShieldAlert className="h-3.5 w-3.5" />
              Offline (Retry)
              <RefreshCw className="h-3 w-3" />
            </button>
          ) : health?.is_mock ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-1 text-xs text-amber-300">
              <span className="h-2 w-2 rounded-full bg-amber-400" />
              Mock Mode
            </span>
          ) : health ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs text-emerald-300">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              GROQ Voice Live
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-800/70 px-3 py-1 text-xs text-slate-300">
              <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
              Connecting...
            </span>
          )}
        </div>
      </header>

      {/* Customer Tenant Switcher Bar */}
      <div className="flex items-center gap-2 overflow-x-auto border-b border-slate-800/80 bg-slate-900/40 px-5 py-2">
        <div className="flex shrink-0 items-center gap-1.5 pr-1 text-[11px] font-medium text-slate-400">
          <Building2 className="h-3.5 w-3.5 text-indigo-400" />
          <span>Customer Line:</span>
        </div>
        {tenants.length === 0 ? (
          <span className="text-xs text-slate-400">
            {healthError
              ? "Backend paused/offline — waiting to reconnect…"
              : "Connecting to backend on port 8001…"}
          </span>
        ) : (
          tenants.map((t) => {
            const isActive = t.id === activeTenantId;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => handleSelectTenant(t.id)}
                className={`flex shrink-0 items-center gap-2 rounded-lg border px-2.5 py-1 text-xs transition ${
                  isActive
                    ? "border-indigo-500/50 bg-indigo-600/20 font-medium text-white"
                    : "border-slate-800 bg-slate-950/60 text-slate-400 hover:text-slate-200"
                }`}
              >
                <span>{t.name.split("—")[0].trim()}</span>
                <span className="font-mono text-[10px] text-emerald-300/90">{t.phone_number}</span>
                {t.active_appointments > 0 && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                    {t.active_appointments} apt
                  </span>
                )}
              </button>
            );
          })
        )}
      </div>

      {/* Main Split Console */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12">
        <section className="flex min-h-0 flex-col border-b border-slate-800/80 lg:col-span-7 lg:border-b-0 lg:border-r">
          <VoiceStage
            tenant={activeTenant}
            voices={health?.voices ?? ["troy", "diana", "hannah", "autumn", "daniel", "austin"]}
            onTurnComplete={handleTurnComplete}
            onLiveToolEvent={handleLiveToolEvent}
          />
        </section>

        <aside className="flex min-h-0 flex-col gap-4 bg-slate-950/60 p-4 lg:col-span-5">
          <LatencyWaterfall latestTurn={latestTurn} metrics={opsState?.metrics ?? null} />
          <OpsAndEvalsPanel
            opsState={opsState}
            allTenants={tenants}
            liveTools={liveTools}
            onRefreshOps={() => void loadOpsForTenant(activeTenantId)}
            onSelectTenant={handleSelectTenant}
          />
        </aside>
      </div>

      {showOnboard && (
        <OnboardTenantModal
          onClose={() => setShowOnboard(false)}
          onCreated={handleTenantCreated}
        />
      )}
    </div>
  );
}
