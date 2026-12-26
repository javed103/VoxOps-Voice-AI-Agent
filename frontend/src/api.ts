import type {
  HealthResponse,
  OpsStateResponse,
  TenantIndustry,
  TenantInfo,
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

export async function fetchHealth(): Promise<HealthResponse> {
  const resp = await fetch("/api/health");
  if (!resp.ok) throw new Error(await parseError(resp));
  return (await resp.json()) as HealthResponse;
}

export async function fetchTenants(): Promise<TenantInfo[]> {
  const resp = await fetch("/api/tenants");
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
