"use client";

import Link from "next/link";
import { useState } from "react";
import { NewJobDialog } from "@/components/new-job-dialog";
import { Badge, Button, Card, ConfirmButton, DemoBadge, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className="flex h-7 w-7 flex-none items-center justify-center rounded-full bg-brand-600 text-sm font-semibold text-white">{n}</span>
      <div className="pb-4"><p className="font-medium">{title}</p><div className="mt-1 text-sm text-slate-600">{children}</div></div>
    </li>
  );
}

export default function DemoPage() {
  const { org, can, refreshOrgs } = useSession();
  const isDemo = !!org?.is_demo;
  const maps = useApi<any>(isDemo ? "/mappings?q=[DEMO]&page_size=50" : null);
  const crmConn = useApi<any>(isDemo ? "/connectors?role=target&q=[DEMO]&page_size=5" : null);
  const chaos = useApi<any>(isDemo ? "/org/demo/target" : null);
  const [err, setErr] = useState<any>(null);
  const [jobFor, setJobFor] = useState<string | null>(null);
  const [edit, setEdit] = useState({ key: "CUST-003", field: "phone", value: "+1 555 0100" });
  const [editMsg, setEditMsg] = useState("");
  const manage = can("demo.manage");
  const csv = maps.data?.items.find((m: any) => m.name.includes("CSV"));
  const crm = crmConn.data?.items[0];
  const setChaos = async (b: any) => { setErr(null); try { await api("/org/demo/target", { method: "POST", body: b }); chaos.reload(); } catch (e) { setErr(e); } };

  if (!isDemo) {
    return (
      <>
        <PageHeader title="Demo workspace" />
        <Card>
          <p className="text-sm text-slate-600">The demo workspace adds clearly labelled <DemoBadge /> connectors, credentials, a canonical customer entity and four mappings to this organization: a deliberately messy customer CSV, a legacy SQLite ERP database, an OAuth2-protected legacy REST API, a signed webhook source, and a simulated CRM target that really persists data and can simulate rate limits and outages.</p>
          <ErrorBox error={err} />
          {manage ? (
            <div className="mt-4"><ConfirmButton title="Create demo workspace in this organization?" confirmLabel="Create demo data"
              message="All created objects are prefixed [DEMO] and flagged as demo data. This organization will be marked as a demo workspace."
              onConfirm={async () => { await api("/org/demo", { method: "POST" }); await refreshOrgs(); }}>Create demo workspace</ConfirmButton></div>
          ) : <Notice tone="amber">Only owners and admins can create the demo workspace.</Notice>}
        </Card>
      </>
    );
  }
  return (
    <>
      <PageHeader title="Guided demo: messy customer migration" badge={<DemoBadge />} description="Every number you will see comes from real processing of the sample data. The simulated CRM is a separate local service (port 8100) with real storage." />
      <ErrorBox error={err} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2" title="Walkthrough">
          {maps.loading ? <Spinner /> : (
            <ol>
              <Step n={1} title="Inspect the source">The CSV contains 32 rows with invalid emails, impossible dates, unknown countries, a missing column, an empty ID, a duplicate and a newer revision of one customer. <Link className="text-brand-600 hover:underline" href="/connectors">Open connectors</Link> → “[DEMO] Messy customer CSV” → Entities &amp; sample.</Step>
              <Step n={2} title="Review mapping and preview">{csv ? <Link className="text-brand-600 hover:underline" href={`/mappings/${csv.id}`}>Open “{csv.name}”</Link> : "CSV mapping"}: trims, normalizes case, parses dates, maps booleans. Click “Preview on live sample” to see original vs transformed values and validation errors before anything is written.</Step>
              <Step n={3} title="Turn on target instability">In the panel on the right, enable the outage (records with “flaky” emails get HTTP 503) and keep rate limiting on (HTTP 429 with Retry-After).</Step>
              <Step n={4} title="Run the import">{csv && can("jobs.create") ? <Button size="sm" className="mt-1" onClick={() => setJobFor(csv.id)}>Run CSV → CRM job</Button> : "Run a job from the mapping."} Watch the job page: batches, retries with backoff, honoured rate limits. The job ends <Badge tone="amber">partially_completed</Badge>.</Step>
              <Step n={5} title="Review quarantine">Invalid records are <Link className="text-brand-600 hover:underline" href="/quarantine">quarantined</Link> with field-level reasons and are never sent to the CRM.</Step>
              <Step n={6} title="Review failed writes">Records that exhausted the bounded retry budget are in the <Link className="text-brand-600 hover:underline" href="/dead-letters">dead-letter queue</Link>, marked replay-eligible.</Step>
              <Step n={7} title="Fix the target and replay">Disable the outage, then select the failures and replay them. Only the failed records are re-sent.</Step>
              <Step n={8} title="Prove there are no duplicates">Run the same job again: unchanged records are skipped via record-state hashes and idempotency keys. Compare the CRM record count under <Link className="text-brand-600 hover:underline" href={crm ? `/connectors/${crm.id}` : "/connectors"}>Simulated CRM → Target records</Link>.</Step>
              <Step n={9} title="Reconcile">Open the <Link className="text-brand-600 hover:underline" href="/reconciliation">reconciliation report</Link>: every source row accounted for and written records verified against the live CRM. Export as CSV or JSON.</Step>
              <Step n={10} title="Create a conflict (optional)">Simulate a CRM user editing a synced record (right), change the same field in the source (or run the ERP/API mappings), and re-run: with the “manual” policy the record goes to <Link className="text-brand-600 hover:underline" href="/conflicts">Conflicts</Link> instead of being overwritten.</Step>
              <Step n={11} title="Webhooks and other sources">Send a signed test event from <Link className="text-brand-600 hover:underline" href="/webhooks">Webhooks</Link>, and run the legacy ERP (SQL) and OAuth2 contacts API mappings from <Link className="text-brand-600 hover:underline" href="/mappings">Mappings</Link>. Re-runs read incrementally from the saved cursor.</Step>
            </ol>
          )}
        </Card>
        <div className="space-y-4">
          <Card title="Simulated CRM behaviour" description="Applies to the shared local demo CRM service.">
            {chaos.error ? <ErrorBox error={chaos.error} onRetry={chaos.reload} /> : !chaos.data ? <Spinner /> : (
              <div className="space-y-3 text-sm">
                <div className="flex items-center justify-between"><span>Outage for “flaky” records (HTTP 503)</span><Badge tone={chaos.data.flaky_outage ? "red" : "green"}>{chaos.data.flaky_outage ? "on" : "off"}</Badge></div>
                {manage && <Button size="sm" variant="secondary" onClick={() => setChaos({ flaky_outage: !chaos.data.flaky_outage })}>{chaos.data.flaky_outage ? "End outage" : "Start outage"}</Button>}
                <Field label="Rate limit: every Nth write returns 429 (0 = off)" id="rl">
                  <Select id="rl" disabled={!manage} value={chaos.data.rate_limit_every} onChange={(e) => setChaos({ rate_limit_every: Number(e.target.value) })}>{[0, 3, 5, 7, 10, 20].map((n) => <option key={n} value={n}>{n}</option>)}</Select>
                </Field>
                <Field label="Retry-After seconds" id="ra">
                  <Select id="ra" disabled={!manage} value={chaos.data.retry_after_seconds} onChange={(e) => setChaos({ retry_after_seconds: Number(e.target.value) })}>{[0, 1, 2, 5].map((n) => <option key={n} value={n}>{n}</option>)}</Select>
                </Field>
              </div>
            )}
          </Card>
          {manage && (
            <Card title="Simulate a CRM user edit" description="Changes a record directly in the CRM, as a user of that system would.">
              <div className="space-y-2">
                <Field label="Record key" id="ek"><Input id="ek" value={edit.key} onChange={(e) => setEdit({ ...edit, key: e.target.value })} /></Field>
                <Field label="Field" id="ef"><Input id="ef" value={edit.field} onChange={(e) => setEdit({ ...edit, field: e.target.value })} /></Field>
                <Field label="New value" id="ev"><Input id="ev" value={edit.value} onChange={(e) => setEdit({ ...edit, value: e.target.value })} /></Field>
                {editMsg && <Notice tone="green">{editMsg}</Notice>}
                <Button size="sm" variant="secondary" onClick={async () => {
                  setErr(null); setEditMsg("");
                  try { await api("/org/demo/target/edit", { method: "POST", body: { key: edit.key, changes: { [edit.field]: edit.value } } }); setEditMsg(`Updated ${edit.field} on ${edit.key} in the CRM.`); } catch (e) { setErr(e); }
                }}>Apply edit in CRM</Button>
              </div>
            </Card>
          )}
        </div>
      </div>
      {jobFor && <NewJobDialog open onClose={() => setJobFor(null)} mappingId={jobFor} />}
    </>
  );
}
