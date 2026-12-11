import { useCallback, useEffect, useState } from "react";
import { AudioWaveform, RefreshCw, ShieldAlert } from "lucide-react";
import { fetchHealth, fetchOpsState } from "./api";
import LatencyWaterfall from "./components/LatencyWaterfall";
import OpsAndEvalsPanel from "./components/OpsAndEvalsPanel";
import VoiceStage from "./components/VoiceStage";
import type {
  HealthResponse,
  OpsStateResponse,
  ToolExecutionRecord,
  VoiceTurn,
} from "./types";

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [opsState, setOpsState] = useState<OpsStateResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [latestTurn, setLatestTurn] = useState<VoiceTurn | null>(null);
  const [liveTools, setLiveTools] = useState<ToolExecutionRecord[]>([]);

  const loadAll = useCallback(async () => {
    setHealthError(null);
    try {
      const [h, ops] = await Promise.all([fetchHealth(), fetchOpsState()]);
      setHealth(h);
      setOpsState(ops);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Backend unreachable");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleTurnComplete = useCallback(
    (turn: VoiceTurn) => {
      setLatestTurn(turn);
      void loadAll();
    },
    [loadAll],
  );

  const handleLiveToolEvent = useCallback((tool: ToolExecutionRecord) => {
    setLiveTools((prev) => [tool, ...prev].slice(0, 30));
  }, []);

  return (
    <div className="flex h-screen w-full flex-col bg-slate-950 text-slate-100">
      {/* Top Header */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 bg-slate-900/60 px-6 py-3">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-500/20 text-indigo-400 ring-1 ring-indigo-500/30">
            <AudioWaveform className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight text-white">
              VoxOps — Real-Time Streaming Voice AI Agent
            </div>
            <div className="text-[11px] text-slate-400">
              {health
                ? `${health.stt_model} (STT) → ${health.llm_model} (Tools) → ${health.tts_model} / Browser (TTS)`
                : "WebSocket Streaming Voice Ops Platform"}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          {healthError ? (
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/10 px-3 py-1 text-xs font-medium text-rose-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                Backend Offline
              </span>
              <button
                type="button"
                onClick={() => void loadAll()}
                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
              >
                <RefreshCw className="h-3 w-3" />
                Retry
              </button>
            </div>
          ) : health?.is_mock ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-1 text-xs font-medium text-amber-300">
              <span className="h-2 w-2 rounded-full bg-amber-400" />
              Mock Mode
            </span>
          ) : health ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-300">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              GROQ Voice Live
            </span>
          ) : null}
        </div>
      </header>

      {/* Main Split Console */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-12">
        <section className="flex min-h-0 flex-col border-b border-slate-800/80 lg:col-span-7 lg:border-b-0 lg:border-r">
          <VoiceStage
            voices={health?.voices ?? ["troy", "diana", "hannah", "autumn", "daniel", "austin"]}
            onTurnComplete={handleTurnComplete}
            onLiveToolEvent={handleLiveToolEvent}
          />
        </section>

        <aside className="flex min-h-0 flex-col gap-4 bg-slate-950/60 p-4 lg:col-span-5">
          <LatencyWaterfall latestTurn={latestTurn} metrics={opsState?.metrics ?? null} />
          <OpsAndEvalsPanel
            opsState={opsState}
            liveTools={liveTools}
            onRefreshOps={() => void loadAll()}
          />
        </aside>
      </div>
    </div>
  );
}
