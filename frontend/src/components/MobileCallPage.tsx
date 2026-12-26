import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  CalendarCheck,
  Mic,
  Phone,
  PhoneOff,
  Send,
  Square,
  Volume2,
} from "lucide-react";
import {
  fetchTenantGreetingAudio,
  fetchTenants,
  sendAudioVoiceTurn,
  sendTextVoiceTurn,
} from "../api";
import type { TenantInfo, VoiceTurn } from "../types";

interface MobileCallPageProps {
  initialTenantId: string;
}

interface CallCaption {
  id: string;
  role: "caller" | "assistant";
  text: string;
  bookingId?: string;
  slot?: string;
}

function formatTimer(totalSeconds: number): string {
  const mm = String(Math.floor(totalSeconds / 60)).padStart(2, "0");
  const ss = String(totalSeconds % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

function detectGerman(text: string): boolean {
  const lower = text.toLowerCase();
  return (
    /[äöüß]/.test(lower) ||
    ["termin", "morgen", "guten", "bitte", "praxis", "storniert", "bestätigt"].some((k) =>
      lower.includes(k),
    )
  );
}

export default function MobileCallPage({ initialTenantId }: MobileCallPageProps) {
  const [tenants, setTenants] = useState<TenantInfo[]>([]);
  const [activeTenantId, setActiveTenantId] = useState<string>(initialTenantId || "praxis-dr-weber");
  const [callState, setCallState] = useState<"idle" | "connecting" | "active" | "ended">("idle");
  const [statusText, setStatusText] = useState("Tap Call to connect");
  const [seconds, setSeconds] = useState(0);
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [captions, setCaptions] = useState<CallCaption[]>([]);
  const [textInput, setTextInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState(() => `webcall_${Math.random().toString(36).slice(2, 8)}`);

  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const historyRef = useRef<Array<{ role: "user" | "assistant"; content: string }>>([]);
  const endScrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    void fetchTenants()
      .then((list) => {
        setTenants(list);
        if (list.length > 0 && !list.some((t) => t.id === initialTenantId)) {
          setActiveTenantId(list[0].id);
        }
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Could not load offices.");
      });
  }, [initialTenantId]);

  useEffect(() => {
    if (callState !== "active") return;
    const id = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [callState]);

  useEffect(() => {
    endScrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [captions, busy]);

  const stopAudio = useCallback(() => {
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

  const stopMicStream = useCallback(() => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((t) => t.stop());
      mediaStreamRef.current = null;
    }
    setRecording(false);
  }, []);

  useEffect(() => {
    return () => {
      stopAudio();
      stopMicStream();
    };
  }, [stopAudio, stopMicStream]);

  const playSpeech = useCallback(
    (text: string, audioBase64: string | null, mimeType: string | null) => {
      stopAudio();
      if (audioBase64 && mimeType) {
        const audio = new Audio(`data:${mimeType};base64,${audioBase64}`);
        audioElRef.current = audio;
        setSpeaking(true);
        setStatusText("Speaking...");
        audio.onended = () => {
          setSpeaking(false);
          setStatusText("Tap mic to speak");
        };
        audio.onerror = () => {
          setSpeaking(false);
          setStatusText("Tap mic to speak");
        };
        void audio.play().catch(() => {
          setSpeaking(false);
          setStatusText("Tap mic to speak");
        });
        return;
      }
      if ("speechSynthesis" in window && text.trim()) {
        const utter = new SpeechSynthesisUtterance(text);
        utter.lang = detectGerman(text) ? "de-DE" : "en-US";
        setSpeaking(true);
        setStatusText("Speaking...");
        utter.onend = () => {
          setSpeaking(false);
          setStatusText("Tap mic to speak");
        };
        utter.onerror = () => {
          setSpeaking(false);
          setStatusText("Tap mic to speak");
        };
        window.speechSynthesis.speak(utter);
      } else {
        setStatusText("Tap mic to speak");
      }
    },
    [stopAudio],
  );

  const handleTurnResult = useCallback(
    (turn: VoiceTurn) => {
      historyRef.current = [
        ...historyRef.current,
        { role: "user" as const, content: turn.transcript },
        { role: "assistant" as const, content: turn.reply },
      ].slice(-12);

      const bookingTool = turn.tool_calls.find(
        (tc) =>
          (tc.name === "book_appointment" && tc.result.booked) ||
          (tc.name === "reschedule_appointment" && tc.result.rescheduled),
      );
      setCaptions((prev) => [
        ...prev,
        { id: `${turn.turn_id}-u`, role: "caller", text: turn.transcript },
        {
          id: `${turn.turn_id}-a`,
          role: "assistant",
          text: turn.reply,
          bookingId: bookingTool ? String(bookingTool.result.id || "") : undefined,
          slot: bookingTool ? String(bookingTool.result.slot || "") : undefined,
        },
      ]);
      setBusy(false);
      playSpeech(turn.reply, turn.audio_base64, turn.audio_mime_type);
    },
    [playSpeech],
  );

  const startCall = async () => {
    setError(null);
    setCaptions([]);
    historyRef.current = [];
    setSeconds(0);
    setSessionId(`webcall_${Math.random().toString(36).slice(2, 8)}`);
    setCallState("connecting");
    setStatusText("Connecting...");
    try {
      const greeting = await fetchTenantGreetingAudio(activeTenantId);
      setCallState("active");
      setCaptions([{ id: `greet-${Date.now()}`, role: "assistant", text: greeting.text }]);
      historyRef.current = [{ role: "assistant", content: greeting.text }];
      playSpeech(greeting.text, greeting.audio_base64, greeting.audio_mime_type);
    } catch (err) {
      setCallState("idle");
      setStatusText("Tap Call to connect");
      setError(err instanceof Error ? err.message : "Could not connect to receptionist.");
    }
  };

  const endCall = () => {
    stopAudio();
    stopMicStream();
    setBusy(false);
    setCallState("ended");
    setStatusText("Call ended");
  };

  const toggleRecording = async () => {
    if (recording) {
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        mediaRecorderRef.current.stop();
      }
      setRecording(false);
      return;
    }
    stopAudio();
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const preferredMime = MediaRecorder.isTypeSupported("audio/webm")
        ? "audio/webm"
        : MediaRecorder.isTypeSupported("audio/mp4")
          ? "audio/mp4"
          : "";
      const recorder = preferredMime
        ? new MediaRecorder(stream, { mimeType: preferredMime })
        : new MediaRecorder(stream);
      chunksRef.current = [];
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
        const mimeType = recorder.mimeType || "audio/webm";
        const ext = mimeType.includes("mp4") ? "m4a" : "webm";
        const blob = new Blob(chunksRef.current, { type: mimeType });
        if (blob.size < 400) {
          setStatusText("Too short — tap mic again");
          return;
        }
        setBusy(true);
        setStatusText("Listening & thinking...");
        const form = new FormData();
        form.append("file", blob, `speech.${ext}`);
        form.append("tenant_id", activeTenantId);
        form.append("session_id", sessionId);
        form.append("voice", "diana");
        form.append("tts_mode", "auto");
        form.append("history_json", JSON.stringify(historyRef.current.slice(-8)));

        void sendAudioVoiceTurn(form)
          .then(handleTurnResult)
          .catch((err) => {
            setBusy(false);
            setStatusText("Tap mic to retry");
            setError(err instanceof Error ? err.message : "Audio turn failed.");
          });
      };

      recorder.start();
      setRecording(true);
      setStatusText("Listening... tap stop when done");
    } catch {
      setError("Microphone access denied. Allow microphone permission or type below.");
    }
  };

  const handleTextSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = textInput.trim();
    if (!trimmed || busy) return;
    setTextInput("");
    setError(null);
    stopAudio();
    setBusy(true);
    setStatusText("Thinking...");
    try {
      const turn = await sendTextVoiceTurn({
        message: trimmed,
        tenant_id: activeTenantId,
        session_id: sessionId,
        voice: "diana",
        tts_mode: "auto",
        history: historyRef.current.slice(-8),
      });
      handleTurnResult(turn);
    } catch (err) {
      setBusy(false);
      setStatusText("Tap mic to speak");
      setError(err instanceof Error ? err.message : "Message failed.");
    }
  };

  const activeTenant = tenants.find((t) => t.id === activeTenantId) ?? null;

  return (
    <div className="min-h-screen w-full bg-slate-950 text-slate-100 flex items-center justify-center p-3">
      <div className="w-full max-w-md rounded-3xl border border-slate-800 bg-gradient-to-b from-slate-900 via-slate-950 to-slate-950 shadow-2xl overflow-hidden flex flex-col min-h-[88vh]">
        {/* Top bar */}
        <div className="flex items-center justify-between border-b border-slate-800/80 px-4 py-3">
          <a
            href="/"
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-slate-200"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Console
          </a>
          <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-medium text-emerald-300">
            Free Unlimited Web Call
          </span>
        </div>

        {/* Office selector */}
        <div className="px-4 pt-3">
          <select
            value={activeTenantId}
            disabled={callState === "active" || callState === "connecting"}
            onChange={(e) => {
              const nextId = e.target.value;
              setActiveTenantId(nextId);
              window.history.replaceState({}, "", `/call/${encodeURIComponent(nextId)}`);
              setCaptions([]);
              setCallState("idle");
              setStatusText("Tap Call to connect");
            }}
            className="w-full rounded-xl border border-slate-800 bg-slate-900/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none disabled:opacity-60"
          >
            {tenants.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </div>

        {/* Caller identity & timer */}
        <div className="px-6 pt-5 pb-3 text-center">
          <div className="mx-auto mb-3 flex h-16 w-16 items-center justify-center rounded-full bg-indigo-500/20 ring-2 ring-indigo-500/40">
            {speaking ? (
              <Volume2 className="h-8 w-8 animate-pulse text-emerald-400" />
            ) : recording ? (
              <Mic className="h-8 w-8 animate-pulse text-rose-400" />
            ) : (
              <Phone className="h-7 w-7 text-indigo-300" />
            )}
          </div>
          <h1 className="text-lg font-semibold text-white">
            {activeTenant?.name.split("—")[0].trim() || "AI Receptionist"}
          </h1>
          <div className="mt-0.5 font-mono text-xs text-slate-400">
            {activeTenant?.phone_number} • {activeTenant?.business_hours}
          </div>
          <div className="mt-2 inline-flex items-center gap-2 rounded-full bg-slate-900 px-3 py-1 text-xs text-slate-300">
            {callState === "active" && (
              <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
            )}
            <span>{callState === "active" ? formatTimer(seconds) : statusText}</span>
            {callState === "active" && <span className="text-slate-500">• {statusText}</span>}
          </div>
        </div>

        {error && (
          <div className="mx-4 mb-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        {/* Live captions */}
        <div className="flex-1 overflow-y-auto px-4 py-2 space-y-2.5">
          {captions.length === 0 && callState === "idle" && (
            <div className="rounded-2xl border border-slate-800/80 bg-slate-900/50 p-4 text-center text-xs text-slate-400">
              Speak naturally in <strong className="text-slate-200">German or English</strong>.
              No 2-minute limit, no phone fees — powered by Groq Whisper, LLM &amp; free Edge Neural TTS.
            </div>
          )}
          {captions.map((c) => (
            <div key={c.id} className={`flex ${c.role === "caller" ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-xs leading-relaxed ${
                  c.role === "caller"
                    ? "bg-indigo-600 text-white"
                    : "border border-slate-800 bg-slate-900 text-slate-100"
                }`}
              >
                <div>{c.text}</div>
                {c.bookingId && (
                  <div className="mt-1.5 inline-flex items-center gap-1 rounded-lg bg-emerald-500/20 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                    <CalendarCheck className="h-3 w-3" />
                    Confirmed {c.bookingId} {c.slot ? `• ${c.slot}` : ""}
                  </div>
                )}
              </div>
            </div>
          ))}
          {busy && (
            <div className="flex justify-start">
              <div className="rounded-2xl border border-slate-800 bg-slate-900 px-3.5 py-2 text-xs text-slate-400 animate-pulse">
                Thinking...
              </div>
            </div>
          )}
          <div ref={endScrollRef} />
        </div>

        {/* Bottom controls */}
        <div className="border-t border-slate-800/80 bg-slate-950/90 px-4 pt-3 pb-5 space-y-3">
          {callState === "active" && (
            <form onSubmit={handleTextSubmit} className="flex gap-2">
              <input
                type="text"
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                placeholder="Or type message (DE / EN)..."
                className="flex-1 rounded-full border border-slate-800 bg-slate-900 px-3.5 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={busy || !textInput.trim()}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-white hover:bg-indigo-500 disabled:opacity-40"
              >
                <Send className="h-4 w-4" />
              </button>
            </form>
          )}

          <div className="flex items-center justify-center gap-6">
            {callState === "idle" || callState === "ended" ? (
              <button
                type="button"
                onClick={() => void startCall()}
                className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-600 text-white shadow-lg shadow-emerald-900/50 hover:bg-emerald-500 transition"
                title={callState === "ended" ? "Call Again" : "Start Call"}
              >
                <Phone className="h-7 w-7" />
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => void toggleRecording()}
                  disabled={busy || callState === "connecting"}
                  className={`flex h-16 w-16 items-center justify-center rounded-full text-white shadow-lg transition disabled:opacity-40 ${
                    recording
                      ? "bg-amber-500 hover:bg-amber-400 animate-pulse"
                      : "bg-indigo-600 hover:bg-indigo-500"
                  }`}
                  title={recording ? "Stop & Send" : "Tap to Speak"}
                >
                  {recording ? <Square className="h-6 w-6" /> : <Mic className="h-7 w-7" />}
                </button>
                <button
                  type="button"
                  onClick={endCall}
                  className="flex h-14 w-14 items-center justify-center rounded-full bg-rose-600 text-white shadow-lg shadow-rose-900/50 hover:bg-rose-500 transition"
                  title="End Call"
                >
                  <PhoneOff className="h-6 w-6" />
                </button>
              </>
            )}
          </div>
          {callState === "ended" && (
            <div className="text-center text-[11px] text-slate-400">
              Call ended ({formatTimer(seconds)}). Tap the green button to call again.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
