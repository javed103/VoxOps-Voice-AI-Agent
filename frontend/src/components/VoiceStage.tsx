import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  Bot,
  Clock,
  Mic,
  Phone,
  Send,
  Square,
  User,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  Wrench,
} from "lucide-react";
import { sendTextVoiceTurn } from "../api";
import type { TenantInfo, ToolExecutionRecord, TtsMode, VoiceTurn } from "../types";

interface VoiceStageProps {
  tenant: TenantInfo | null;
  voices: string[];
  onTurnComplete: (turn: VoiceTurn) => void;
  onLiveToolEvent: (tool: ToolExecutionRecord) => void;
}

function detectGermanSpeech(text: string): boolean {
  const lower = text.toLowerCase();
  const hints = [
    "termin",
    "morgen",
    "guten",
    "storniert",
    "verschoben",
    "gebucht",
    "rückruf",
    "bitte",
    "praxis",
    "freie",
    "bestätigt",
    "nicht gefunden",
  ];
  return hints.some((h) => lower.includes(h));
}

export default function VoiceStage({
  tenant,
  voices,
  onTurnComplete,
  onLiveToolEvent,
}: VoiceStageProps) {
  const [sessionId, setSessionId] = useState(
    () => `sess_${Math.random().toString(36).slice(2, 8)}`,
  );
  const [voice, setVoice] = useState<string>(voices[0] || "troy");
  const [ttsMode, setTtsMode] = useState<TtsMode>("auto");

  const [wsConnected, setWsConnected] = useState(false);
  const [stageLabel, setStageLabel] = useState<string>("Ready");
  const [turns, setTurns] = useState<VoiceTurn[]>([]);
  const [textInput, setTextInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ttsNotice, setTtsNotice] = useState<string | null>(null);
  const [bars, setBars] = useState<number[]>(() => Array(24).fill(12));

  const wsRef = useRef<WebSocket | null>(null);
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const rafRef = useRef<number | null>(null);

  const stopPlayback = useCallback(() => {
    if (audioElRef.current) {
      audioElRef.current.pause();
      audioElRef.current.currentTime = 0;
      audioElRef.current = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setSpeaking(false);
  }, []);

  // Reset conversation transcript cleanly when switching customer tenants
  useEffect(() => {
    stopPlayback();
    setTurns([]);
    setError(null);
    setBusy(false);
    setStageLabel("Ready");
    setSessionId(`sess_${Math.random().toString(36).slice(2, 8)}`);
  }, [tenant?.id, stopPlayback]);

  const playTurnAudio = useCallback(
    (turn: VoiceTurn) => {
      stopPlayback();
      if (turn.tts_fallback_reason) {
        setTtsNotice(turn.tts_fallback_reason);
      }

      if (turn.audio_base64 && turn.audio_mime_type) {
        const audio = new Audio(`data:${turn.audio_mime_type};base64,${turn.audio_base64}`);
        audioElRef.current = audio;
        setSpeaking(true);
        setStageLabel(
          turn.tts_engine === "edge_tts"
            ? "Speaking (Edge Neural TTS)..."
            : "Speaking (Orpheus TTS)...",
        );
        audio.onended = () => {
          setSpeaking(false);
          setStageLabel("Ready");
        };
        audio.onerror = () => {
          setSpeaking(false);
          setStageLabel("Ready");
        };
        void audio.play().catch(() => {
          setSpeaking(false);
          setStageLabel("Ready");
        });
        return;
      }

      if (turn.tts_engine === "browser_fallback" && "speechSynthesis" in window) {
        const utter = new SpeechSynthesisUtterance(turn.reply);
        utter.lang = detectGermanSpeech(turn.reply) ? "de-DE" : "en-US";
        utter.rate = 1.03;
        setSpeaking(true);
        setStageLabel(`Speaking (${utter.lang} Browser TTS)...`);
        utter.onend = () => {
          setSpeaking(false);
          setStageLabel("Ready");
        };
        utter.onerror = () => {
          setSpeaking(false);
          setStageLabel("Ready");
        };
        window.speechSynthesis.speak(utter);
      } else {
        setStageLabel("Ready");
      }
    },
    [stopPlayback],
  );

  const handleTurnResult = useCallback(
    (turn: VoiceTurn) => {
      setTurns((prev) => [...prev, turn]);
      setBusy(false);
      onTurnComplete(turn);
      playTurnAudio(turn);
    },
    [onTurnComplete, playTurnAudio],
  );

  const handleTurnResultRef = useRef(handleTurnResult);
  const onLiveToolEventRef = useRef(onLiveToolEvent);
  handleTurnResultRef.current = handleTurnResult;
  onLiveToolEventRef.current = onLiveToolEvent;

  // Connect WebSocket with automatic reconnect & cleanup
  useEffect(() => {
    let closedByCleanup = false;
    let reconnectTimer: number | null = null;
    let activeWs: WebSocket | null = null;

    const connect = () => {
      if (closedByCleanup) return;
      const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${wsProto}//${window.location.host}/ws/voice`;
      const ws = new WebSocket(wsUrl);
      activeWs = ws;
      wsRef.current = ws;

      ws.onopen = () => {
        setWsConnected(true);
        setError(null);
      };

      ws.onclose = () => {
        setWsConnected(false);
        if (!closedByCleanup) {
          reconnectTimer = window.setTimeout(connect, 2500);
        }
      };

      ws.onerror = () => {
        setWsConnected(false);
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(String(event.data)) as Record<string, unknown>;
          if (msg.type === "stage_update") {
            setStageLabel(String(msg.label || msg.stage || "Processing..."));
          } else if (msg.type === "tool_event" && msg.tool) {
            onLiveToolEventRef.current(msg.tool as ToolExecutionRecord);
          } else if (msg.type === "turn_complete" && msg.turn) {
            handleTurnResultRef.current(msg.turn as VoiceTurn);
          } else if (msg.type === "interrupted") {
            setStageLabel("Interrupted (Barge-In)");
          } else if (msg.type === "error") {
            setError(String(msg.detail || "Voice pipeline error."));
            setBusy(false);
            setStageLabel("Ready");
          }
        } catch {
          // Ignore malformed frame
        }
      };
    };

    connect();

    return () => {
      closedByCleanup = true;
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (activeWs) {
        activeWs.close();
      }
      stopPlayback();
    };
  }, [stopPlayback]);

  useEffect(() => {
    if (!speaking) {
      if (!recording) {
        setBars(Array(24).fill(12));
      }
      return;
    }
    const timer = window.setInterval(() => {
      setBars(Array.from({ length: 24 }, () => 18 + Math.floor(Math.random() * 72)));
    }, 90);
    return () => window.clearInterval(timer);
  }, [speaking, recording]);

  const handleInterrupt = () => {
    stopPlayback();
    setStageLabel("Interrupted");
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: "interrupt",
          tenant_id: tenant?.id || "praxis-dr-weber",
          session_id: sessionId,
        }),
      );
    }
  };

  const sendTextTurn = async (text: string) => {
    const clean = text.trim();
    if (!clean || busy || !tenant) return;
    stopPlayback();
    setError(null);
    setBusy(true);
    setTextInput("");
    setStageLabel("Sending voice turn...");

    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(
        JSON.stringify({
          type: "text_turn",
          text: clean,
          tenant_id: tenant.id,
          session_id: sessionId,
          voice,
          tts_mode: ttsMode,
        }),
      );
      return;
    }

    try {
      const history = turns.flatMap((t) => [
        { role: "user" as const, content: t.transcript },
        { role: "assistant" as const, content: t.reply },
      ]);
      const turn = await sendTextVoiceTurn({
        message: clean,
        tenant_id: tenant.id,
        session_id: sessionId,
        voice,
        tts_mode: ttsMode,
        history,
      });
      handleTurnResult(turn);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run voice turn.");
      setBusy(false);
      setStageLabel("Ready");
    }
  };

  const stopRecording = () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
    if (audioCtxRef.current) {
      void audioCtxRef.current.close();
      audioCtxRef.current = null;
    }
    setRecording(false);
    setBars(Array(24).fill(12));
  };

  const startRecording = async () => {
    if (busy || recording || !tenant) return;
    stopPlayback();
    setError(null);

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;

      const audioCtx = new AudioContext();
      audioCtxRef.current = audioCtx;
      const source = audioCtx.createMediaStreamSource(stream);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 64;
      source.connect(analyser);
      const dataArray = new Uint8Array(analyser.frequencyBinCount);

      const renderWave = () => {
        analyser.getByteFrequencyData(dataArray);
        const nextBars = Array.from({ length: 24 }, (_, idx) => {
          const val = dataArray[idx % dataArray.length] || 0;
          return Math.max(10, Math.min(96, Math.round((val / 255) * 96)));
        });
        setBars(nextBars);
        rafRef.current = requestAnimationFrame(renderWave);
      };
      renderWave();

      const chunks: BlobPart[] = [];
      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunks.push(ev.data);
      };

      recorder.onstop = () => {
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        if (blob.size < 200) {
          setStageLabel("Ready");
          return;
        }
        setBusy(true);
        setStageLabel("Streaming audio to Whisper...");
        const reader = new FileReader();
        reader.onloadend = () => {
          const dataUrl = String(reader.result || "");
          const base64Audio = dataUrl.split(",")[1] || "";
          if (!base64Audio) {
            setBusy(false);
            setStageLabel("Ready");
            return;
          }
          if (wsRef.current?.readyState === WebSocket.OPEN) {
            wsRef.current.send(
              JSON.stringify({
                type: "audio_turn",
                audio_base64: base64Audio,
                mime_type: blob.type || "audio/webm",
                tenant_id: tenant.id,
                session_id: sessionId,
                voice,
                tts_mode: ttsMode,
              }),
            );
          } else {
            setError("WebSocket disconnected. Reconnect backend to stream microphone audio.");
            setBusy(false);
            setStageLabel("Ready");
          }
        };
        reader.readAsDataURL(blob);
      };

      recorder.start();
      setRecording(true);
      setStageLabel("Listening to microphone...");
    } catch {
      setError("Microphone access denied or unavailable. You can still type a voice turn below.");
      setRecording(false);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendTextTurn(textInput);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Voice Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 bg-slate-900/50 px-5 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
              wsConnected
                ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                : "border border-amber-500/30 bg-amber-500/10 text-amber-300"
            }`}
          >
            {wsConnected ? <Wifi className="h-3 w-3" /> : <WifiOff className="h-3 w-3" />}
            {wsConnected ? "WS Connected" : "REST Fallback"}
          </span>
          <span className="text-xs font-medium text-indigo-300">{stageLabel}</span>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={voice}
            onChange={(e) => setVoice(e.target.value)}
            className="rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            {voices.map((v) => (
              <option key={v} value={v}>
                Voice: {v}
              </option>
            ))}
          </select>

          <select
            value={ttsMode}
            onChange={(e) => setTtsMode(e.target.value as TtsMode)}
            className="rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="auto">TTS: Auto (Orpheus → Browser)</option>
            <option value="browser">TTS: Browser Speech (DE/EN)</option>
            <option value="none">TTS: Text Only</option>
          </select>
        </div>
      </div>

      {/* Active Tenant Receptionist Profile Card */}
      {tenant && (
        <div className="border-b border-slate-800/80 bg-indigo-950/20 px-5 py-2.5 text-[11px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-white">{tenant.name}</span>
              <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] text-indigo-300">
                {tenant.industry}
              </span>
              <span className="inline-flex items-center gap-1 font-mono text-emerald-300">
                <Phone className="h-3 w-3" /> {tenant.phone_number}
              </span>
              <span className="inline-flex items-center gap-1 text-slate-400">
                <Clock className="h-3 w-3" /> {tenant.business_hours}
              </span>
            </div>
            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-300">
              {tenant.language}
            </span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
            <span>Intake:</span>
            {tenant.intake_fields.map((f) => (
              <span
                key={f}
                className="rounded border border-slate-800 bg-slate-950/80 px-1.5 py-0.5 text-slate-300"
              >
                {f}
              </span>
            ))}
          </div>
        </div>
      )}

      {ttsNotice && (
        <div className="flex items-center justify-between gap-2 border-b border-amber-500/20 bg-amber-500/5 px-5 py-1.5 text-[11px] text-amber-200">
          <span>{ttsNotice}</span>
          <button
            type="button"
            onClick={() => setTtsNotice(null)}
            className="text-amber-300 hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Waveform & Primary Mic Stage */}
      <div className="border-b border-slate-800/80 bg-slate-900/30 px-5 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            {!recording ? (
              <button
                type="button"
                disabled={busy || !tenant}
                onClick={() => void startRecording()}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-medium text-white shadow-lg shadow-indigo-500/20 transition hover:bg-indigo-500 disabled:opacity-50"
              >
                <Mic className="h-4 w-4" />
                <span>Start Mic</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={stopRecording}
                className="inline-flex items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-xs font-medium text-white shadow-lg shadow-rose-500/20 transition hover:bg-rose-500"
              >
                <Square className="h-4 w-4" />
                <span>Stop & Send</span>
              </button>
            )}

            <button
              type="button"
              disabled={!speaking}
              onClick={handleInterrupt}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs font-medium text-amber-300 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {speaking ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
              <span>Barge-In</span>
            </button>
          </div>

          <div className="flex h-10 flex-1 min-w-[180px] items-center justify-center gap-1 rounded-xl border border-slate-800/80 bg-slate-950/70 px-3">
            {bars.map((height, idx) => (
              <div
                key={idx}
                style={{ height: `${height}%` }}
                className={`w-1.5 rounded-full transition-all duration-75 ${
                  recording
                    ? "bg-rose-400"
                    : speaking
                      ? "bg-emerald-400"
                      : "bg-indigo-500/40"
                }`}
              />
            ))}
          </div>
        </div>
      </div>

      {/* Transcript Feed */}
      <div className="flex-1 overflow-y-auto px-5 py-4">
        {turns.length === 0 ? (
          <div className="mx-auto max-w-2xl pt-3 text-center">
            <div className="text-xs italic text-indigo-300/90">
              Greeting: "{tenant?.greeting}"
            </div>
            <h2 className="mt-2 text-sm font-semibold text-white">
              Try a Live Bilingual Receptionist Call
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Book, reschedule, cancel appointments, or leave a callback message — scoped strictly to{" "}
              <strong className="text-slate-200">{tenant?.name}</strong>.
            </p>
            <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
              {(tenant?.demo_prompts ?? []).map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => void sendTextTurn(prompt)}
                  className="rounded-xl border border-slate-800 bg-slate-900/60 p-3 text-left text-xs text-slate-300 transition hover:border-indigo-500/40 hover:bg-slate-900"
                >
                  "{prompt}"
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            {turns.map((turn) => (
              <div key={turn.turn_id} className="space-y-2.5">
                <div className="flex justify-end gap-2.5">
                  <div className="max-w-[82%] rounded-2xl bg-indigo-600 px-3.5 py-2.5 text-xs text-white">
                    <div className="mb-0.5 text-[10px] uppercase tracking-wider text-indigo-200">
                      {turn.input_mode === "audio" ? "Caller Audio" : "Caller"}
                    </div>
                    {turn.transcript}
                  </div>
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-800 text-slate-300">
                    <User className="h-3.5 w-3.5" />
                  </div>
                </div>

                <div className="flex justify-start gap-2.5">
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-400 ring-1 ring-indigo-500/30">
                    <Bot className="h-3.5 w-3.5" />
                  </div>
                  <div className="max-w-[85%] rounded-2xl border border-slate-800 bg-slate-900/80 px-4 py-3 text-xs leading-relaxed text-slate-200">
                    <div>{turn.reply}</div>
                    {turn.tool_calls.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {turn.tool_calls.map((tc, idx) => (
                          <span
                            key={`${tc.name}-${idx}`}
                            className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300"
                          >
                            <Wrench className="h-3 w-3" />
                            {tc.name} ({tc.latency_ms}ms)
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-800 pt-1.5 text-[10px] text-slate-400">
                      <span>STT {turn.latency.stt_ms}ms</span>
                      <span>LLM {turn.latency.llm_ms}ms</span>
                      <span>Tool {turn.latency.tool_ms}ms</span>
                      <span>TTS {turn.latency.tts_ms}ms</span>
                      <span className="font-semibold text-indigo-300">
                        Total {turn.latency.total_ms}ms
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5">{turn.tts_engine}</span>
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Text Turn Input */}
      <div className="border-t border-slate-800/80 bg-slate-900/40 px-5 py-3">
        {error && (
          <div className="mb-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-200">
            {error}
          </div>
        )}
        <form onSubmit={handleSubmit} className="flex items-center gap-2.5">
          <input
            type="text"
            value={textInput}
            onChange={(e) => setTextInput(e.target.value)}
            placeholder={
              tenant
                ? `Speak or type in German/English for ${tenant.name}...`
                : "Select a customer office first..."
            }
            disabled={busy || !tenant}
            className="flex-1 rounded-xl border border-slate-800 bg-slate-950 px-4 py-2.5 text-xs text-slate-100 placeholder-slate-500 focus:border-indigo-500 focus:outline-none disabled:opacity-60"
          />
          <button
            type="submit"
            disabled={busy || !textInput.trim() || !tenant}
            className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            <span>Send</span>
          </button>
        </form>
      </div>
    </div>
  );
}
