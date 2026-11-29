"use client";

import { useRouter } from "next/navigation";
import { LogOut, Plus, Settings } from "lucide-react";
import Link from "next/link";

import { clearAccessToken } from "@/services/auth-storage";
import { logout } from "@/services/auth";
import { ProfileAvatar } from "@/components/layout/ProfileAvatar";
import { ThemeControl } from "@/components/theme/ThemeControl";
import { ApprovalCenter } from "@/components/workflows/ApprovalCenter";

type HeaderProps = {
  userName: string;
  title?: string;
};

export function Header({ userName, title = "Dashboard" }: HeaderProps) {
  const router = useRouter();

  async function handleLogout() {
    try {
      await logout();
    } catch {
      // Local logout must still complete if the API cannot be reached.
    } finally {
      clearAccessToken();
      router.replace("/login");
    }
  }

  return (
    <header className="aura-glass relative z-30 mx-2 mt-2 flex h-16 items-center justify-between rounded-2xl px-4 sm:px-6 md:mx-3 md:mt-3 md:h-20 md:px-8">
      <h1 className="min-w-0 flex-1 truncate text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">{title}</h1>

      <div className="flex items-center gap-2 sm:gap-3">
        <Link href="/goals" aria-label="Create goal" title="Create goal" className="aura-focus hidden items-center gap-1.5 rounded-xl bg-teal-800 px-3 py-2 text-sm font-semibold text-white transition hover:bg-teal-900 lg:inline-flex dark:bg-teal-300 dark:text-slate-950 dark:hover:bg-teal-200"><Plus className="size-4" />Create goal</Link>
        <ApprovalCenter />
        <ThemeControl compact />
        <div className="flex min-w-0 items-center gap-2 rounded-xl py-1 pl-1 pr-2 sm:gap-3 sm:pr-3">
          <ProfileAvatar />

          <span className="hidden max-w-40 truncate text-sm font-medium text-slate-700 xl:inline">
            {userName}
          </span>
        </div>

        <Link href="/settings" aria-label="Settings" title="Settings" className="aura-focus inline-flex size-9 shrink-0 items-center justify-center rounded-xl text-slate-600 transition hover:bg-white/60 dark:text-slate-300 dark:hover:bg-white/10">
          <Settings aria-hidden="true" className="size-4" />
        </Link>

        <button
          type="button"
          onClick={handleLogout}
          aria-label="Log out"
          title="Log out"
          className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-slate-200 px-2.5 py-2 text-sm font-medium text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600 focus-visible:ring-offset-2 sm:px-3"
        >
          <LogOut aria-hidden="true" className="size-4" />
          <span className="hidden xl:inline">Log out</span>
        </button>
      </div>
    </header>
  );
}
