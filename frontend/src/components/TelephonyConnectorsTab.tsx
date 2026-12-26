import { FormEvent, useCallback, useEffect, useState } from "react";
import { Bell, Calendar, Code, PhoneCall, Save } from "lucide-react";
import {
  fetchIntegrations,
  fetchNotifications,
  sendTestEmail,
  sendTestSms,
  simulateInboundCall,
  updateIntegrations,
  updateTenantPhone,
} from "../api";
import type {
  NotificationEvent,
  SimulatedCallResponse,
  TenantInfo,
  TenantIntegration,
} from "../types";

interface TelephonyConnectorsTabProps {
  activeTenant: TenantInfo | null;
  allTenants: TenantInfo[];
  onSimulatedCall: (matchedTenantId: string) => void;
}

export default function TelephonyConnectorsTab({
  activeTenant,
  allTenants,
  onSimulatedCall,
}: TelephonyConnectorsTabProps) {
  const [integration, setIntegration] = useState<TenantIntegration | null>(null);
  const [notifications, setNotifications] = useState<NotificationEvent[]>([]);
  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Inbound call simulator state
  const [toNumber, setToNumber] = useState<string>(activeTenant?.phone_number || "+49 241 900100");
  const [fromNumber, setFromNumber] = useState("+49 176 88990011");
  const [utterance, setUtterance] = useState(
    "Ich möchte morgen um 10:30 AM einen Termin für Julia Weber buchen, GKV, Neupatient, Tel 0176 88990011",
  );
  const [simulating, setSimulating] = useState(false);
  const [simResult, setSimResult] = useState<SimulatedCallResponse | null>(null);
  const [showTwiml, setShowTwiml] = useState(false);

  // Live Twilio DID binding state
  const [livePhoneInput, setLivePhoneInput] = useState<string>(activeTenant?.phone_number || "");
  const [savingPhone, setSavingPhone] = useState(false);
  const [phoneNotice, setPhoneNotice] = useState<string | null>(null);
  const [sendingEmail, setSendingEmail] = useState(false);
  const [emailNotice, setEmailNotice] = useState<string | null>(null);
  const [testSmsNumber, setTestSmsNumber] = useState("+4917677880390");
  const [sendingSms, setSendingSms] = useState(false);
  const [smsNotice, setSmsNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!activeTenant) return;
    setError(null);
    try {
      const [intData, notifList] = await Promise.all([
        fetchIntegrations(activeTenant.id),
        fetchNotifications(activeTenant.id),
      ]);
      setIntegration(intData);
      setNotifications(notifList);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load connector settings.");
    }
  }, [activeTenant]);

  useEffect(() => {
    if (activeTenant) {
      setToNumber(activeTenant.phone_number);
      setLivePhoneInput(activeTenant.phone_number);
      setPhoneNotice(null);
      setSaveNotice(null);
      void load();
    }
  }, [activeTenant, load]);

  const handleSavePhone = async () => {
    if (!activeTenant || livePhoneInput.trim().length < 4) return;
    setSavingPhone(true);
    setPhoneNotice(null);
    setError(null);
    try {
      const updated = await updateTenantPhone(activeTenant.id, livePhoneInput.trim());
      setToNumber(updated.phone_number);
      setLivePhoneInput(updated.phone_number);
      setPhoneNotice(`Bound ${updated.phone_number}`);
      onSimulatedCall(updated.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update tenant phone number.");
    } finally {
      setSavingPhone(false);
    }
  };

  const handleSimulate = async (e: FormEvent) => {
    e.preventDefault();
    if (!utterance.trim()) return;
    setSimulating(true);
    setError(null);
    try {
      const res = await simulateInboundCall({
        to_number: toNumber,
        from_number: fromNumber,
        utterance,
        tts_mode: "none",
      });
      setSimResult(res);
      setNotifications(res.notifications);
      onSimulatedCall(res.matched_tenant.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Inbound call simulation failed.");
    } finally {
      setSimulating(false);
    }
  };

  const handleSaveIntegration = async (e: FormEvent) => {
    e.preventDefault();
    if (!activeTenant || !integration) return;
    setSaving(true);
    setSaveNotice(null);
    setError(null);
    try {
      const updated = await updateIntegrations(activeTenant.id, {
        telephony_provider: integration.telephony_provider,
        calendar_provider: integration.calendar_provider,
        calendar_webhook_url: integration.calendar_webhook_url,
        calendar_id: integration.calendar_id,
        sms_confirmations: integration.sms_confirmations,
        email_confirmations: integration.email_confirmations,
        notification_email: integration.notification_email,
        fallback_transfer_number: integration.fallback_transfer_number,
        dsgvo_disclosure: integration.dsgvo_disclosure,
      });
      setIntegration(updated);
      setSaveNotice("Connector settings saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  };

  const handleSendTestEmail = async () => {
    if (!activeTenant || !integration) return;
    setSendingEmail(true);
    setEmailNotice(null);
    setError(null);
    try {
      const updated = await updateIntegrations(activeTenant.id, {
        telephony_provider: integration.telephony_provider,
        calendar_provider: integration.calendar_provider,
        calendar_webhook_url: integration.calendar_webhook_url,
        calendar_id: integration.calendar_id,
        sms_confirmations: integration.sms_confirmations,
        email_confirmations: integration.email_confirmations,
        notification_email: integration.notification_email,
        fallback_transfer_number: integration.fallback_transfer_number,
        dsgvo_disclosure: integration.dsgvo_disclosure,
      });
      setIntegration(updated);
      const evt = await sendTestEmail(activeTenant.id);
      setNotifications((prev) => [evt, ...prev].slice(0, 25));
      setEmailNotice(
        evt.status === "sent_smtp"
          ? `Sent real email to ${evt.recipient}`
          : evt.status === "smtp_email_failed"
            ? `Email failed: ${String(evt.payload.error ?? "check SMTP settings")}`
            : `Logged simulated email (add SMTP_* to .env to send live)`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send test email.");
    } finally {
      setSendingEmail(false);
    }
  };

  const handleSendTestSms = async () => {
    if (!activeTenant || testSmsNumber.trim().length < 6) return;
    setSendingSms(true);
    setSmsNotice(null);
    setError(null);
    try {
      const evt = await sendTestSms(activeTenant.id, testSmsNumber.trim());
      setNotifications((prev) => [evt, ...prev].slice(0, 25));
      setSmsNotice(
        evt.status === "sent_twilio"
          ? `Sent real SMS to ${evt.recipient}`
          : evt.status === "twilio_sms_failed"
            ? `SMS failed: ${String(evt.payload.error ?? "check Twilio settings")}`
            : `Logged simulated SMS (add TWILIO_* to .env to send live)`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send test SMS.");
    } finally {
      setSendingSms(false);
    }
  };

  return (
    <div className="space-y-4 text-xs">
      {error && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-rose-200">
          {error}
        </div>
      )}

      {/* A. Inbound Twilio / Sipgate PSTN Call Simulator */}
      <form
        onSubmit={handleSimulate}
        className="space-y-2.5 rounded-xl border border-indigo-500/30 bg-indigo-950/20 p-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-indigo-200">
            <PhoneCall className="h-3.5 w-3.5 text-indigo-400" />
            Inbound PSTN Call Simulator (DID → Tenant)
          </span>
          <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
            /incoming → /gather
          </span>
        </div>
        <div className="text-[10px] text-slate-400">
          Live webhooks: <span className="font-mono text-slate-300">POST /api/telephony/twilio/incoming</span> &amp;{" "}
          <span className="font-mono text-slate-300">POST /api/telephony/twilio/gather</span>
        </div>

        <div className="grid gap-2 sm:grid-cols-2">
          <select
            value={toNumber}
            onChange={(e) => setToNumber(e.target.value)}
            className="rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            {allTenants.map((t) => (
              <option key={t.id} value={t.phone_number}>
                To: {t.phone_number} ({t.name.split("—")[0].trim()})
              </option>
            ))}
          </select>
          <input
            type="text"
            value={fromNumber}
            onChange={(e) => setFromNumber(e.target.value)}
            placeholder="Caller ID (+49 ...)"
            className="rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
          />
        </div>

        <input
          type="text"
          value={utterance}
          onChange={(e) => setUtterance(e.target.value)}
          placeholder="What does the caller say?"
          className="w-full rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
        />

        <div className="flex items-center justify-between gap-2">
          {simResult ? (
            <button
              type="button"
              onClick={() => setShowTwiml((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] text-indigo-300 hover:underline"
            >
              <Code className="h-3 w-3" />
              {showTwiml ? "Hide TwiML XML" : "Show TwiML XML"}
            </button>
          ) : (
            <span className="text-[10px] text-slate-400">
              Tests real DID lookup, TwiML greeting &amp; post-call SMS/Calendar dispatch
            </span>
          )}
          <button
            type="submit"
            disabled={simulating}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {simulating ? "Routing Call..." : "Simulate Inbound Call"}
          </button>
        </div>

        {simResult && (
          <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/80 p-2.5 text-[11px]">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="text-emerald-300">
                Matched Tenant: <strong>{simResult.matched_tenant.id}</strong>
              </span>
              <span className="text-slate-400">
                Tools: {simResult.voice_turn.tool_calls.map((t) => t.name).join(", ") || "none"}
              </span>
            </div>
            <div className="text-slate-200">{simResult.voice_turn.reply}</div>
            {showTwiml && (
              <pre className="overflow-x-auto rounded border border-slate-800 bg-slate-900 p-2 text-[10px] text-sky-300">
                {simResult.twiml_preview}
              </pre>
            )}
          </div>
        )}
      </form>

      {/* B. Per-Tenant Connector & DSGVO Settings */}
      {integration && (
        <form
          onSubmit={handleSaveIntegration}
          className="space-y-2.5 rounded-xl border border-slate-800 bg-slate-950/60 p-3"
        >
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-semibold text-slate-200">
              <Calendar className="h-3.5 w-3.5 text-emerald-400" />
              Connector &amp; DSGVO Settings ({activeTenant?.id})
            </span>
            {saveNotice && <span className="text-[10px] text-emerald-300">{saveNotice}</span>}
          </div>

          <div className="space-y-1 rounded-lg border border-indigo-500/20 bg-slate-900/70 p-2">
            <div className="flex items-center justify-between gap-2">
              <label className="text-[10px] font-medium text-indigo-200">
                Live Twilio Phone Number (DID)
              </label>
              {phoneNotice && <span className="text-[10px] text-emerald-300">{phoneNotice}</span>}
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={livePhoneInput}
                onChange={(e) => setLivePhoneInput(e.target.value)}
                placeholder="+49 176 ... or +1 ..."
                className="flex-1 rounded-lg border border-slate-800 bg-slate-950 px-2 py-1.5 font-mono text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleSavePhone()}
                disabled={savingPhone || livePhoneInput.trim().length < 4}
                className="shrink-0 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {savingPhone ? "Saving..." : "Save Number"}
              </button>
            </div>
            <div className="text-[10px] text-slate-500">
              Paste your Twilio trial number (or forwarded German line) to route live phone calls to this office.
            </div>
          </div>

          <div className="grid gap-2 sm:grid-cols-2">
            <div>
              <label className="mb-0.5 block text-[10px] text-slate-400">Telephony Provider</label>
              <select
                value={integration.telephony_provider}
                onChange={(e) =>
                  setIntegration({
                    ...integration,
                    telephony_provider: e.target.value as "twilio" | "sipgate",
                  })
                }
                className="w-full rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 text-[11px] text-slate-100"
              >
                <option value="twilio">Twilio Germany</option>
                <option value="sipgate">Sipgate Team / Trunk</option>
              </select>
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-slate-400">Calendar Connector</label>
              <select
                value={integration.calendar_provider}
                onChange={(e) =>
                  setIntegration({
                    ...integration,
                    calendar_provider: e.target.value as TenantIntegration["calendar_provider"],
                  })
                }
                className="w-full rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 text-[11px] text-slate-100"
              >
                <option value="google_calendar">Google Calendar (OAuth)</option>
                <option value="outlook">Microsoft Outlook / 365</option>
                <option value="calcom">Cal.com API</option>
                <option value="webhook">Custom PVS Webhook</option>
                <option value="internal">Built-in SQLite Only</option>
              </select>
            </div>
          </div>

          <div className="grid gap-2 sm:grid-cols-2">
            <div>
              <label className="mb-0.5 block text-[10px] text-slate-400">Calendar ID / Webhook</label>
              <input
                type="text"
                value={integration.calendar_id}
                onChange={(e) => setIntegration({ ...integration, calendar_id: e.target.value })}
                className="w-full rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 font-mono text-[11px] text-slate-100"
              />
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-slate-400">Fallback MFA / Transfer</label>
              <input
                type="text"
                value={integration.fallback_transfer_number}
                onChange={(e) =>
                  setIntegration({ ...integration, fallback_transfer_number: e.target.value })
                }
                placeholder="+49 241 900199"
                className="w-full rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 font-mono text-[11px] text-slate-100"
              />
            </div>
          </div>

          <div>
            <div className="mb-0.5 flex items-center justify-between gap-2">
              <label className="text-[10px] text-slate-400">Confirmation Email Address</label>
              {emailNotice && <span className="text-[10px] text-emerald-300">{emailNotice}</span>}
            </div>
            <div className="flex gap-2">
              <input
                type="email"
                value={integration.notification_email}
                onChange={(e) =>
                  setIntegration({ ...integration, notification_email: e.target.value })
                }
                placeholder="your.email@gmail.com"
                className="flex-1 rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 font-mono text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleSendTestEmail()}
                disabled={sendingEmail}
                className="shrink-0 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1.5 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25 disabled:opacity-50"
              >
                {sendingEmail ? "Sending..." : "Send Test Email"}
              </button>
            </div>
          </div>

          <div>
            <div className="mb-0.5 flex items-center justify-between gap-2">
              <label className="text-[10px] text-slate-400">Test Confirmation SMS</label>
              {smsNotice && <span className="text-[10px] text-emerald-300">{smsNotice}</span>}
            </div>
            <div className="flex gap-2">
              <input
                type="text"
                value={testSmsNumber}
                onChange={(e) => setTestSmsNumber(e.target.value)}
                placeholder="+4917677880390"
                className="flex-1 rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 font-mono text-[11px] text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleSendTestSms()}
                disabled={sendingSms || testSmsNumber.trim().length < 6}
                className="shrink-0 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1.5 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
              >
                {sendingSms ? "Sending..." : "Send Test SMS"}
              </button>
            </div>
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-slate-400">DSGVO Call Disclosure</label>
            <input
              type="text"
              value={integration.dsgvo_disclosure}
              onChange={(e) => setIntegration({ ...integration, dsgvo_disclosure: e.target.value })}
              className="w-full rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 text-[11px] text-slate-100"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex items-center gap-3 text-[11px] text-slate-300">
              <label className="inline-flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={integration.sms_confirmations}
                  onChange={(e) =>
                    setIntegration({ ...integration, sms_confirmations: e.target.checked })
                  }
                  className="accent-indigo-500"
                />
                <span>SMS Confirmations</span>
              </label>
              <label className="inline-flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={integration.email_confirmations}
                  onChange={(e) =>
                    setIntegration({ ...integration, email_confirmations: e.target.checked })
                  }
                  className="accent-indigo-500"
                />
                <span>Staff Email Alerts</span>
              </label>
            </div>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-[11px] font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <Save className="h-3 w-3" />
              {saving ? "Saving..." : "Save Connectors"}
            </button>
          </div>
        </form>
      )}

      {/* C. Outbound Calendar / SMS / Email Dispatch Log */}
      <div className="space-y-1.5">
        <div className="flex items-center gap-1.5 font-semibold text-slate-300">
          <Bell className="h-3.5 w-3.5 text-amber-400" />
          <span>Inbound Calls &amp; Dispatch Log ({notifications.length})</span>
        </div>
        {notifications.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-3 text-center text-[11px] text-slate-500">
            Book an appointment or simulate a call to see Calendar Sync &amp; SMS confirmations.
          </div>
        ) : (
          notifications.map((evt) => (
            <div
              key={evt.id}
              className="rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-2 text-[11px]"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-indigo-300">
                  {evt.channel}
                </span>
                <span className="text-[10px] text-emerald-300">{evt.status}</span>
              </div>
              <div className="mt-1 text-slate-200">{evt.summary}</div>
              <div className="text-[10px] text-slate-500">→ {evt.recipient}</div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
