"use client";

import { useEffect, useState } from "react";
import { Button, Card, ErrorBox, Field, Input, Notice, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function SettingsPage() {
  const { can, user, logout, refreshOrgs } = useSession();
  const { data: org, error, loading, reload } = useApi<any>("/org");
  const [s, setS] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const [pw, setPw] = useState({ current_password: "", new_password: "", confirm: "" });
  const [pwErr, setPwErr] = useState<any>(null);
  const [busy, setBusy] = useState("");
  useEffect(() => { if (org) setS({ name: org.name, max_concurrent_jobs: org.settings.max_concurrent_jobs ?? 3, default_batch_size: org.settings.default_batch_size ?? 50, default_max_attempts: org.settings.default_max_attempts ?? 4 }); }, [org]);
  if (loading || !s) return error ? <ErrorBox error={error} onRetry={reload} /> : <Spinner />;
  const edit = can("org.settings");
  const num = (k: string) => (e: any) => setS({ ...s, [k]: Number(e.target.value) });
  return (
    <>
      <PageHeader title="Settings" />
      <Card title="Organization" description={`Slug ${org.slug} · your role: ${org.role}`}>
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="Name" id="on"><Input id="on" value={s.name} disabled={!edit} onChange={(e) => setS({ ...s, name: e.target.value })} /></Field>
          <Field label="Max concurrent jobs" hint="1–20, enforced by the worker per organization" id="mc"><Input id="mc" type="number" min={1} max={20} value={s.max_concurrent_jobs} disabled={!edit} onChange={num("max_concurrent_jobs")} /></Field>
          <Field label="Default batch size" hint="Records per checkpointed batch (1–1000)" id="bs"><Input id="bs" type="number" min={1} max={1000} value={s.default_batch_size} disabled={!edit} onChange={num("default_batch_size")} /></Field>
          <Field label="Default max write attempts" hint="Bounded retry budget per record (1–10)" id="ma"><Input id="ma" type="number" min={1} max={10} value={s.default_max_attempts} disabled={!edit} onChange={num("default_max_attempts")} /></Field>
        </div>
        {msg && <div className="mt-3"><Notice tone="green">{msg}</Notice></div>}
        <ErrorBox error={err} />
        {edit && <Button className="mt-3" loading={busy === "org"} onClick={async () => {
          setBusy("org"); setErr(null); setMsg("");
          try { await api("/org", { method: "PATCH", body: s }); setMsg("Settings saved."); reload(); refreshOrgs(); } catch (e) { setErr(e); } finally { setBusy(""); }
        }}>Save organization settings</Button>}
      </Card>
      <Card className="mt-4" title="Your account" description={user?.email}>
        <form className="grid max-w-md gap-3" onSubmit={async (e) => {
          e.preventDefault(); setPwErr(null);
          if (pw.new_password !== pw.confirm) { setPwErr({ message: "New passwords do not match" }); return; }
          setBusy("pw");
          try { await api("/auth/change-password", { method: "POST", org: false, body: { current_password: pw.current_password, new_password: pw.new_password } }); await logout(); }
          catch (x) { setPwErr(x); setBusy(""); }
        }}>
          <Field label="Current password" id="cp"><Input id="cp" type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
          <Field label="New password" hint="At least 10 characters with upper- and lower-case letters and a digit" id="np"><Input id="np" type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
          <Field label="Confirm new password" id="np2"><Input id="np2" type="password" autoComplete="new-password" value={pw.confirm} onChange={(e) => setPw({ ...pw, confirm: e.target.value })} /></Field>
          <ErrorBox error={pwErr} />
          <Button type="submit" loading={busy === "pw"} disabled={!pw.current_password || !pw.new_password}>Change password</Button>
          <p className="text-xs text-slate-500">Changing your password signs out all your sessions.</p>
        </form>
      </Card>
    </>
  );
}
