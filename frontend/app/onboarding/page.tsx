"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, ErrorBox, Field, Input, Notice } from "@/components/ui";
import { AuthShell } from "@/components/auth-shell";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Onboarding() {
  const { ready, user, orgs, refreshOrgs, switchOrg } = useSession();
  const router = useRouter();
  const [name, setName] = useState("");
  const [demo, setDemo] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);

  useEffect(() => {
    if (ready && !user) router.replace("/login");
  }, [ready, user, router]);

  return (
    <AuthShell title="Set up your organization" subtitle="Organizations isolate connectors, credentials, jobs and data.">
      {orgs.length > 0 && (
        <div className="mb-4">
          <Notice>
            You already belong to {orgs.length} organization(s).{" "}
            <button className="font-medium underline" onClick={() => router.push("/dashboard")}>Go to dashboard</button>
          </Notice>
        </div>
      )}
      <form
        className="space-y-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr(null);
          try {
            const org = await api("/orgs", { method: "POST", body: { name, load_demo: demo }, org: false });
            await refreshOrgs();
            switchOrg(org.id);
            router.replace(demo ? "/demo" : "/dashboard");
          } catch (x) {
            setErr(x);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field label="Organization name" id="org"><Input id="org" required minLength={2} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <label className="flex items-start gap-3 rounded-md border border-slate-200 p-3 text-sm">
          <input type="checkbox" className="mt-1" checked={demo} onChange={(e) => setDemo(e.target.checked)} />
          <span>
            <span className="font-medium">Load the demo workspace</span>
            <span className="block text-slate-500">
              Adds clearly-labelled DEMO connectors (messy customer CSV, legacy SQL database, OAuth2 REST API, webhook) and
              a simulated CRM target, with ready-made mappings. Requires the demo systems service to be running.
            </span>
          </span>
        </label>
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" loading={busy}>Create organization</Button>
      </form>
    </AuthShell>
  );
}
