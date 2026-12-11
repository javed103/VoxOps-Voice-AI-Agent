import type { OpsStateResponse, VoiceTurn } from "../types";

interface LatencyWaterfallProps {
  latestTurn: VoiceTurn | null;
  metrics: OpsStateResponse["metrics"] | null;
}

export default function LatencyWaterfall({ latestTurn, metrics }: LatencyWaterfallProps) {
  const lat = latestTurn?.latency;
  const total = Math.max(1, lat?.total_ms ?? 1);

  const segments = [
    { label: "STT", ms: lat?.stt_ms ?? 0, color: "bg-sky-500" },
    { label: "LLM", ms: lat?.llm_ms ?? 0, color: "bg-indigo-500" },
    { label: "Tool", ms: lat?.tool_ms ?? 0, color: "bg-emerald-500" },
    { label: "TTS", ms: lat?.tts_ms ?? 0, color: "bg-amber-500" },
  ];

  return (
    <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
          Latency Waterfall (Last Turn)
        </h3>
        <span className="text-xs font-semibold text-indigo-300">
          {lat ? `${lat.total_ms} ms total` : "Waiting for turn"}
        </span>
      </div>

      {/* Stacked Horizontal Waterfall Bar */}
      <div className="flex h-3 w-full overflow-hidden rounded-full bg-slate-950 ring-1 ring-slate-800">
        {lat &&
          segments.map((seg) => {
            const pct = Math.max(seg.ms > 0 ? 4 : 0, Math.round((seg.ms / total) * 100));
            if (pct === 0) return null;
            return (
              <div
                key={seg.label}
                style={{ width: `${pct}%` }}
                title={`${seg.label}: ${seg.ms} ms`}
                className={`${seg.color} h-full`}
              />
            );
          })}
      </div>

      <div className="grid grid-cols-4 gap-2 text-[11px]">
        {segments.map((seg) => (
          <div key={seg.label} className="rounded-lg border border-slate-800 bg-slate-950/70 p-2">
            <div className="flex items-center gap-1.5 text-slate-400">
              <span className={`h-2 w-2 rounded-full ${seg.color}`} />
              <span>{seg.label}</span>
            </div>
            <div className="mt-0.5 font-semibold text-slate-100">{seg.ms} ms</div>
          </div>
        ))}
      </div>

      {metrics && (
        <div className="border-t border-slate-800 pt-3 text-[11px] text-slate-400">
          Session Avg ({metrics.total_turns} turns): STT {metrics.avg_stt_ms}ms • LLM{" "}
          {metrics.avg_llm_ms}ms • Tool {metrics.avg_tool_ms}ms • TTS {metrics.avg_tts_ms}ms • Total{" "}
          <strong className="text-slate-200">{metrics.avg_total_ms}ms</strong>
        </div>
      )}
    </div>
  );
}
