import type {
  HealthResponse,
  NotificationEvent,
  OpsStateResponse,
  SimulatedCallResponse,
  TenantIndustry,
  TenantInfo,
  TenantIntegration,
  TenantLanguage,
  TtsMode,
  VoiceEvalSummary,
  VoiceTurn,
} from "./types";

async function parseError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (body.detail) return body.detail;
  } catch {
    // Fallback
  }
  return `Request failed with HTTP ${response.status}`;
}

async function fetchWithTimeout(input: string, timeoutMs = 6000): Promise<Response> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(input, { signal: controller.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Backend request timed out (server may be paused)");
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function fetchHealth(): Promise<HealthResponse> {
  const resp = await fetchWithTimeout("/api/health");
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as HealthResponse;
}

export async function fetchTenants(): Promise<TenantInfo[]> {
  const resp = await fetchWithTimeout("/api/tenants");
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as TenantInfo[];
}

export async function createTenant(payload: {
  name: string;
  industry: TenantIndustry;
  phone_number: string;
  language: TenantLanguage;
  business_hours: string;
  custom_instructions?: string;
}): Promise<TenantInfo> {
  const resp = await fetch("/api/tenants", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as TenantInfo;
}

export async function fetchOpsState(tenantId: string): Promise<OpsStateResponse> {
  const resp = await fetch(`/api/ops/state?tenant_id=${encodeURIComponent(tenantId)}`);
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as OpsStateResponse;
}

export async function sendTextVoiceTurn(payload: {
  message: string;
  tenant_id: string;
  session_id: string;
  voice: string;
  tts_mode: TtsMode;
  history: Array<{ role: "user" | "assistant"; content: string }>;
}): Promise<VoiceTurn> {
  const resp = await fetch("/api/voice/turn", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as VoiceTurn;
}

export async function runVoiceEvals(useLiveLlm: boolean): Promise<VoiceEvalSummary> {
  const resp = await fetch(`/api/evals/run?use_live_llm=${useLiveLlm}`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as VoiceEvalSummary;
}

export async function updateTenantPhone(tenantId: string, phoneNumber: string): Promise<TenantInfo> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/phone`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ phone_number: phoneNumber }),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as TenantInfo;
}

export async function fetchIntegrations(tenantId: string): Promise<TenantIntegration> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/integrations`);
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as TenantIntegration;
}

export async function updateIntegrations(
  tenantId: string,
  payload: Omit<TenantIntegration, "tenant_id" | "updated_at">,
): Promise<TenantIntegration> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/integrations`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as TenantIntegration;
}

export async function sendTestEmail(tenantId: string): Promise<NotificationEvent> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/test-email`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as NotificationEvent;
}

export async function sendTestSms(tenantId: string, toNumber: string): Promise<NotificationEvent> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/test-sms`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to_number: toNumber }),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as NotificationEvent;
}

export async function fetchNotifications(tenantId: string): Promise<NotificationEvent[]> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/notifications?limit=25`);
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as NotificationEvent[];
}

export async function fetchTenantGreetingAudio(tenantId: string): Promise<{
  tenant_id: string;
  text: string;
  audio_base64: string | null;
  audio_mime_type: string | null;
  tts_engine: string;
}> {
  const resp = await fetch(`/api/tenants/${encodeURIComponent(tenantId)}/greeting-audio`);
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as {
    tenant_id: string;
    text: string;
    audio_base64: string | null;
    audio_mime_type: string | null;
    tts_engine: string;
  };
}

export async function sendAudioVoiceTurn(formData: FormData): Promise<VoiceTurn> {
  const resp = await fetch("/api/voice/audio", {
    method: "POST",
    body: formData,
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as VoiceTurn;
}

export async function simulateInboundCall(payload: {
  to_number: string;
  from_number: string;
  utterance: string;
  tts_mode?: TtsMode;
}): Promise<SimulatedCallResponse> {
  const resp = await fetch("/api/telephony/simulate-call", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as SimulatedCallResponse;
}
