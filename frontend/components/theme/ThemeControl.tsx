"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme } from "@/components/theme/ThemeProvider";
import { getAccessToken } from "@/services/auth-storage";
import { fetchAppearancePreferences, saveAppearancePreferences } from "@/services/profile";
import * as React from "react";

const options = [
  { value: "light", label: "Light theme", Icon: Sun },
  { value: "dark", label: "Dark theme", Icon: Moon },
  { value: "system", label: "Use system theme", Icon: Monitor },
] as const;

export function ThemeControl({ compact = false }: { compact?: boolean }) {
  const { theme, setThemePreference } = useTheme();
  const [error, setError] = React.useState("");
  async function choose(value: typeof options[number]["value"]) {
    setThemePreference(value); setError("");
    if (!getAccessToken()) return;
    try { const current = await fetchAppearancePreferences(); await saveAppearancePreferences({ ...current, theme: value }); }
    catch { setError("Theme changed on this device, but the account preference could not be saved."); }
  }
  return <div>
  <div role="group" aria-label="Color theme" className="inline-flex items-center gap-1 rounded-xl bg-white/55 p-1 ring-1 ring-slate-900/5 dark:bg-slate-900/40 dark:ring-white/10">
    {options.map(({ value, label, Icon }) => <button key={value} type="button" aria-label={label} aria-pressed={theme === value} title={label}
      onClick={() => void choose(value)} className={`aura-focus inline-flex size-9 items-center justify-center rounded-[10px] transition-colors ${theme === value ? "bg-teal-700 text-white shadow-sm dark:bg-teal-300 dark:text-slate-950" : "text-slate-600 hover:bg-white/70 dark:text-slate-300 dark:hover:bg-white/10"}`}>
      <Icon aria-hidden="true" className="size-4" />{!compact && <span className="sr-only">{label}</span>}
    </button>)}
  </div>{error&&<span role="status" className="sr-only">{error}</span>}</div>;
}
