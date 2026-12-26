import { FormEvent, useState } from "react";
import { Building2, X } from "lucide-react";
import { createTenant } from "../api";
import type { TenantIndustry, TenantInfo, TenantLanguage } from "../types";

interface OnboardTenantModalProps {
  onClose: () => void;
  onCreated: (tenant: TenantInfo) => void;
}

export default function OnboardTenantModal({ onClose, onCreated }: OnboardTenantModalProps) {
  const [name, setName] = useState("");
  const [industry, setIndustry] = useState<TenantIndustry>("medical");
  const [phoneNumber, setPhoneNumber] = useState("+49 241 900500");
  const [language, setLanguage] = useState<TenantLanguage>("bilingual");
  const [businessHours, setBusinessHours] = useState("Mo–Fr 08:00–18:00");
  const [instructions, setInstructions] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const created = await createTenant({
        name: name.trim(),
        industry,
        phone_number: phoneNumber.trim(),
        language,
        business_hours: businessHours.trim(),
        custom_instructions: instructions.trim(),
      });
      onCreated(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to onboard customer.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <div className="w-full max-w-lg rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Building2 className="h-4 w-4 text-indigo-400" />
            <span>Onboard New Customer Office (Tenant)</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3 text-xs">
          {error && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-rose-200">
              {error}
            </div>
          )}

          <div>
            <label className="mb-1 block text-slate-400">Business / Practice Name</label>
            <input
              type="text"
              required
              placeholder="e.g. Zahnarztpraxis Dr. Klein Köln"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-slate-400">Industry Template</label>
              <select
                value={industry}
                onChange={(e) => setIndustry(e.target.value as TenantIndustry)}
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="medical">Medical / Doctor (Praxis)</option>
                <option value="agency">Agency / Recruiting</option>
                <option value="legal_tax">Tax / Legal Office (Kanzlei)</option>
                <option value="ops_support">Ops / Hardware Support</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Language Mode</label>
              <select
                value={language}
                onChange={(e) => setLanguage(e.target.value as TenantLanguage)}
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="bilingual">Bilingual (DE / EN Auto)</option>
                <option value="de">German Only (Sie-Form)</option>
                <option value="en">English Only</option>
              </select>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-slate-400">Assigned Phone (DID)</label>
              <input
                type="text"
                required
                value={phoneNumber}
                onChange={(e) => setPhoneNumber(e.target.value)}
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 font-mono text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Business Hours</label>
              <input
                type="text"
                required
                value={businessHours}
                onChange={(e) => setBusinessHours(e.target.value)}
                className="w-full rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-slate-400">Custom Instructions (optional)</label>
            <textarea
              rows={3}
              placeholder="Override triage rules, insurance questions, or greeting policy..."
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              className="w-full rounded-lg border border-slate-800 bg-slate-950 p-2.5 text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-slate-200 hover:bg-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-indigo-600 px-4 py-2 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {saving ? "Onboarding..." : "Create Tenant"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
