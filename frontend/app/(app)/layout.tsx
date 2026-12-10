"use client";

import {
  Activity, AlertOctagon, Archive, BarChart3, Boxes, ClipboardList, FileSearch, GitCompare, GitMerge, HeartPulse,
  KeyRound, LayoutDashboard, LogOut, PlayCircle, Plug, RotateCcw, Scale, Settings, ShieldCheck, Sparkles, Users, Webhook,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { Badge, Select, Spinner } from "@/components/ui";
import { cn } from "@/lib/format";
import { useSession } from "@/lib/session";

const NAV: { section: string; items: { href: string; label: string; icon: any; perm?: string }[] }[] = [
  { section: "Operate", items: [
    { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
    { href: "/jobs", label: "Sync jobs", icon: PlayCircle },
    { href: "/records", label: "Record explorer", icon: FileSearch },
    { href: "/health", label: "System health", icon: HeartPulse, perm: "ops.read" },
  ]},
  { section: "Exceptions", items: [
    { href: "/quarantine", label: "Quarantine", icon: Archive },
    { href: "/dead-letters", label: "Failed records (DLQ)", icon: AlertOctagon },
    { href: "/replay", label: "Replay", icon: RotateCcw },
    { href: "/conflicts", label: "Conflicts", icon: GitCompare },
    { href: "/reconciliation", label: "Reconciliation", icon: Scale },
  ]},
  { section: "Configure", items: [
    { href: "/connectors", label: "Connectors", icon: Plug },
    { href: "/mappings", label: "Mappings", icon: GitMerge },
    { href: "/entities", label: "Entity schemas", icon: Boxes },
    { href: "/webhooks", label: "Webhooks", icon: Webhook },
    { href: "/credentials", label: "Credentials", icon: KeyRound, perm: "credentials.read" },
  ]},
  { section: "Administer", items: [
    { href: "/audit", label: "Audit history", icon: ClipboardList, perm: "audit.read" },
    { href: "/members", label: "Users & roles", icon: Users, perm: "members.read" },
    { href: "/settings", label: "Organization", icon: Settings },
    { href: "/demo", label: "Demo guide", icon: Sparkles },
  ]},
];

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { ready, user, org, orgs, switchOrg, logout, can } = useSession();
  const router = useRouter();
  const path = usePathname();

  useEffect(() => {
    if (!ready) return;
    if (!user) router.replace("/login");
    else if (orgs.length === 0) router.replace("/onboarding");
  }, [ready, user, orgs, router]);

  if (!ready || !user || !org) return <Spinner label="Loading workspace…" />;

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex items-center gap-2 border-b border-slate-100 px-4 py-4">
          <Workflow className="h-5 w-5 text-brand-600" aria-hidden />
          <span className="text-sm font-semibold leading-tight">Integration &amp; Migration</span>
        </div>
        <nav aria-label="Main" className="flex-1 overflow-y-auto px-2 py-3">
          {NAV.map((s) => (
            <div key={s.section} className="mb-4">
              <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{s.section}</p>
              {s.items.filter((i) => !i.perm || can(i.perm)).map((i) => {
                const active = path === i.href || path.startsWith(i.href + "/");
                const Icon = i.icon;
                return (
                  <Link
                    key={i.href}
                    href={i.href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm",
                      active ? "bg-brand-50 font-medium text-brand-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
                    )}
                  >
                    <Icon className="h-4 w-4" aria-hidden /> {i.label}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
        <div className="border-t border-slate-100 p-3 text-xs text-slate-500">
          <div className="flex items-center gap-1"><ShieldCheck className="h-3.5 w-3.5" aria-hidden /> {org.role}</div>
          <div className="truncate" title={user.email}>{user.email}</div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-200 bg-white/90 px-4 py-2 backdrop-blur md:px-8">
          <div className="flex items-center gap-2">
            <label htmlFor="org-switch" className="sr-only">Organization</label>
            <Select id="org-switch" className="w-56" value={org.id} onChange={(e) => { switchOrg(e.target.value); router.push("/dashboard"); }}>
              {orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </Select>
            {org.is_demo && <Badge tone="violet">Demo workspace</Badge>}
            <Link href="/onboarding" className="text-xs text-brand-600 hover:underline">+ New organization</Link>
          </div>
          <div className="flex items-center gap-3">
            <Link href="/health" className="hidden items-center gap-1 text-xs text-slate-500 hover:text-slate-800 sm:flex">
              <Activity className="h-3.5 w-3.5" aria-hidden /> Status
            </Link>
            <button
              onClick={async () => { await logout(); router.replace("/login"); }}
              className="flex items-center gap-1 rounded px-2 py-1 text-sm text-slate-600 hover:bg-slate-100"
            >
              <LogOut className="h-4 w-4" aria-hidden /> Sign out
            </button>
          </div>
        </header>
        <nav aria-label="Mobile" className="flex gap-1 overflow-x-auto border-b border-slate-200 bg-white px-2 py-1 md:hidden">
          {NAV.flatMap((s) => s.items).filter((i) => !i.perm || can(i.perm)).map((i) => (
            <Link key={i.href} href={i.href} className={cn("whitespace-nowrap rounded px-2 py-1 text-xs", path.startsWith(i.href) ? "bg-brand-50 text-brand-700" : "text-slate-600")}>
              {i.label}
            </Link>
          ))}
        </nav>
        <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 md:px-8">
          {children}
        </main>
        <footer className="px-8 pb-4 text-xs text-slate-400"><BarChart3 className="mr-1 inline h-3 w-3" aria-hidden />Correlation IDs are attached to every request for support.</footer>
      </div>
    </div>
  );
}
