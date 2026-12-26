import { useState } from "react";
import {
  CheckCircle2,
  Database,
  FlaskConical,
  PhoneCall,
  PhoneIncoming,
  Play,
  Wrench,
  XCircle,
} from "lucide-react";
import { runVoiceEvals } from "../api";
import type {
  OpsStateResponse,
  TenantInfo,
  ToolExecutionRecord,
  VoiceEvalSummary,
} from "../types";
import TelephonyConnectorsTab from "./TelephonyConnectorsTab";

interface OpsAndEvalsPanelProps {
  opsState: OpsStateResponse | null;
  allTenants: TenantInfo[];
  liveTools: ToolExecutionRecord[];
  onRefreshOps: () => void;
  onSelectTenant: (tenantId: string) => void;
}

export default function OpsAndEvalsPanel({
  opsState,
  allTenants,
  liveTools,
  onRefreshOps,
  onSelectTenant,
}: OpsAndEvalsPanelProps) {
  const [tab, setTab] = useState<"db" | "callbacks" | "telephony" | "tools" | "evals">("db");
  const [evalSummary, setEvalSummary] = useState<VoiceEvalSummary | null>(null);
  const [useLiveLlm, setUseLiveLlm] = useState(false);
  const [runningEval, setRunningEval] = useState(false);
  const [evalError, setEvalError] = useState<string | null>(null);

  const handleRunEvals = async () => {
    setRunningEval(true);
    setEvalError(null);
    try {
      const res = await runVoiceEvals(useLiveLlm);
      setEvalSummary(res);
      onRefreshOps();
    } catch (err) {
      setEvalError(err instanceof Error ? err.message : "Eval failed.");
    } finally {
      setRunningEval(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-slate-800 bg-slate-900/60">
      {/* Tabs */}
      <div className="flex flex-wrap items-center gap-1 border-b border-slate-800 p-2">
        <button
          type="button"
          onClick={() => setTab("db")}
          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition ${
            tab === "db"
              ? "bg-indigo-600 text-white"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          <Database className="h-3.5 w-3.5" />
          Appointments ({opsState?.appointments.length ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setTab("callbacks")}
          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition ${
            tab === "callbacks"
              ? "bg-indigo-600 text-white"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          <PhoneIncoming className="h-3.5 w-3.5" />
          Callbacks ({opsState?.callbacks.length ?? 0})
        </button>
        <button
          type="button"
          onClick={() => setTab("telephony")}
          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition ${
            tab === "telephony"
              ? "bg-indigo-600 text-white"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          <PhoneCall className="h-3.5 w-3.5" />
          Telephony
        </button>
        <button
          type="button"
          onClick={() => setTab("tools")}
          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition ${
            tab === "tools"
              ? "bg-indigo-600 text-white"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          <Wrench className="h-3.5 w-3.5" />
          Tools ({liveTools.length})
        </button>
        <button
          type="button"
          onClick={() => setTab("evals")}
          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-medium transition ${
            tab === "evals"
              ? "bg-indigo-600 text-white"
              : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          }`}
        >
          <FlaskConical className="h-3.5 w-3.5" />
          Evals
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 text-xs">
        {tab === "db" && opsState && (
          <div className="space-y-4">
            {/* Appointments */}
            <div className="space-y-1.5">
              {opsState.appointments.length === 0 ? (
                <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-4 text-center text-slate-500">
                  No appointments for this tenant yet.
                </div>
              ) : (
                opsState.appointments.map((a) => (
                  <div
                    key={a.id}
                    className={`rounded-lg border p-2.5 ${
                      a.status === "cancelled"
                        ? "border-slate-800/60 bg-slate-950/40 opacity-70"
                        : "border-slate-800 bg-slate-950/70"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span className="font-mono font-semibold text-emerald-300">{a.id}</span>
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                            a.status === "confirmed"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : a.status === "rescheduled"
                                ? "bg-indigo-500/20 text-indigo-300"
                                : "bg-rose-500/15 text-rose-300"
                          }`}
                        >
                          {a.status}
                        </span>
                        <span className="text-[10px] text-slate-400">{a.slot}</span>
                      </div>
                    </div>
                    <div className="mt-1 font-medium text-slate-200">
                      {a.customer_name} — {a.topic}
                    </div>
                    {a.phone && (
                      <div className="text-[10px] text-slate-400">Tel: {a.phone}</div>
                    )}
                    {Object.keys(a.details || {}).length > 0 && (
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {Object.entries(a.details).map(([k, v]) => (
                          <span
                            key={k}
                            className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300"
                          >
                            {k}: {String(v)}
                          </span>
                        ))}
                      </div>
                    )}
                    {a.notes && (
                      <div className="mt-1 text-[10px] italic text-slate-500">{a.notes}</div>
                    )}
                  </div>
                ))
              )}
            </div>

            {/* Orders & Tickets (shown for ops_support or when present) */}
            {opsState.orders.length > 0 && (
              <div>
                <div className="mb-1.5 font-semibold text-slate-300">
                  Orders ({opsState.orders.length})
                </div>
                <div className="space-y-1.5">
                  {opsState.orders.map((o) => (
                    <div
                      key={o.order_id}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold text-indigo-300">
                          {o.order_id}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-200">
                          {o.status}
                        </span>
                      </div>
                      <div className="mt-1 text-slate-300">
                        {o.customer_name} • {o.item}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {o.carrier} — {o.eta}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {opsState.support_tickets.length > 0 && (
              <div>
                <div className="mb-1.5 font-semibold text-slate-300">
                  Support Tickets ({opsState.support_tickets.length})
                </div>
                <div className="space-y-1.5">
                  {opsState.support_tickets.map((t) => (
                    <div
                      key={t.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold text-amber-300">{t.id}</span>
                        <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300">
                          {t.priority}
                        </span>
                      </div>
                      <div className="mt-1 text-slate-200">{t.issue_summary}</div>
                      <div className="text-[11px] text-slate-500">Customer: {t.customer_name}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "callbacks" && opsState && (
          <div className="space-y-2">
            {opsState.callbacks.length === 0 ? (
              <div className="py-8 text-center text-slate-500">
                No callback messages logged for this office yet.
              </div>
            ) : (
              opsState.callbacks.map((cb) => (
                <div
                  key={cb.id}
                  className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold text-indigo-300">{cb.id}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                        cb.urgency === "urgent"
                          ? "bg-rose-500/20 text-rose-300"
                          : "bg-slate-800 text-slate-300"
                      }`}
                    >
                      {cb.urgency}
                    </span>
                  </div>
                  <div className="font-medium text-slate-200">
                    {cb.caller_name} • <span className="font-mono text-emerald-300">{cb.phone}</span>
                  </div>
                  <div className="text-[11px] text-slate-400">{cb.summary}</div>
                  <div className="text-[10px] text-slate-500">
                    Dept: {cb.department} • Status: {cb.status}
                  </div>
                </div>
              ))
            )}
          </div>
        )}

        {tab === "telephony" && (
          <TelephonyConnectorsTab
            activeTenant={opsState?.tenant ?? null}
            allTenants={allTenants}
            onSimulatedCall={(matchedId) => {
              if (opsState?.tenant?.id !== matchedId) {
                onSelectTenant(matchedId);
              } else {
                onRefreshOps();
              }
            }}
          />
        )}

        {tab === "tools" && (
          <div className="space-y-2.5">
            {liveTools.length === 0 ? (
              <div className="py-8 text-center text-slate-500">
                No tool calls recorded yet in this session.
              </div>
            ) : (
              liveTools.map((tc, idx) => (
                <div
                  key={`${tc.name}-${idx}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/80 p-3 space-y-1.5"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold text-emerald-300">{tc.name}</span>
                    <span className="text-[11px] text-slate-400">{tc.latency_ms} ms</span>
                  </div>
                  <pre className="overflow-x-auto text-[10px] text-slate-400">
                    args: {JSON.stringify(tc.arguments)}
                  </pre>
                  <pre className="overflow-x-auto text-[10px] text-slate-300">
                    result: {JSON.stringify(tc.result)}
                  </pre>
                </div>
              ))
            )}
          </div>
        )}

        {tab === "evals" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-slate-300">
                <input
                  type="checkbox"
                  checked={useLiveLlm}
                  onChange={(e) => setUseLiveLlm(e.target.checked)}
                  className="accent-indigo-500"
                />
                <span>Use Live Groq LLM</span>
              </label>
              <button
                type="button"
                disabled={runningEval}
                onClick={() => void handleRunEvals()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                {runningEval ? "Running..." : "Run 10-Case Eval"}
              </button>
            </div>

            {evalError && (
              <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-2.5 text-rose-200">
                {evalError}
              </div>
            )}

            {evalSummary && (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-2">
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <div className="text-slate-400">Pass Rate</div>
                    <div className="text-base font-semibold text-emerald-300">
                      {evalSummary.passed_cases}/{evalSummary.total_cases} (
                      {(evalSummary.pass_rate * 100).toFixed(0)}%)
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <div className="text-slate-400">Avg Turn Latency</div>
                    <div className="text-base font-semibold text-indigo-300">
                      {evalSummary.avg_total_ms} ms
                    </div>
                  </div>
                </div>

                <div className="space-y-1.5">
                  {evalSummary.results.map((r) => (
                    <div
                      key={r.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-slate-200">{r.id}</span>
                        {r.passed ? (
                          <span className="inline-flex items-center gap-1 text-emerald-400">
                            <CheckCircle2 className="h-3.5 w-3.5" /> PASS
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-rose-400">
                            <XCircle className="h-3.5 w-3.5" /> FAIL
                          </span>
                        )}
                      </div>
                      <div className="mt-1 text-[10px] text-slate-500">
                        tenant: {r.tenant_id} • tools: {r.called_tools.join(", ") || "none"}
                      </div>
                      <div className="text-[11px] text-slate-400">{r.reason}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
