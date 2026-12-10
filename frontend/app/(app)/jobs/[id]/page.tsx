"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { Badge, Button, Card, ConfirmButton, DemoBadge, ErrorBox, JsonView, PageHeader, Pagination, Spinner, Stat, StatusBadge, Table, Td, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, fmtDuration, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const ACTIVE = ["queued", "running", "retry_waiting"];

export default function JobDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { can } = useSession();
  const [bpage, setBpage] = useState(1);
  const { data: j, error, loading, reload } = useApi<any>(`/jobs/${id}`, { poll: 3000 });
  const { data: batches, reload: reloadB } = useApi<any>(`/jobs/${id}/batches?page=${bpage}&page_size=20`, { poll: j && ACTIVE.includes(j.status) ? 3000 : 0 });
  const [actionErr, setActionErr] = useState<any>(null);
  if (loading && !j) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const s = j.stats || {};
  const active = ACTIVE.includes(j.status);
  return (
    <>
      <PageHeader
        title={`Job ${shortId(j.id)}`}
        badge={<><StatusBadge status={j.status} />{j.is_demo && <DemoBadge />}</>}
        description={`${j.mapping_name} · mapping v${j.mapping_version} · ${j.trigger} · ${j.mode} · batch size ${j.batch_size}`}
        actions={<>
          {active && can("jobs.cancel") && !j.cancel_requested && (
            <ConfirmButton variant="destructive" title="Cancel this job?" confirmLabel="Cancel job"
              message="The job stops after the current batch. Completed batches remain committed and are reflected in reconciliation."
              onConfirm={async () => { await api(`/jobs/${id}/cancel`, { method: "POST" }); reload(); }}>Cancel job</ConfirmButton>
          )}
          {!active && j.trigger === "manual" && can("jobs.create") && (
            <ConfirmButton variant="secondary" title="Re-run with the same mapping version?" confirmLabel="Re-run"
              message="Records already synced with identical content are skipped (no duplicates are written). Changed records are updated; invalid ones are quarantined again."
              onConfirm={async () => { const n = await api(`/jobs/${id}/rerun`, { method: "POST" }); router.push(`/jobs/${n.id}`); }}>Re-run job</ConfirmButton>
          )}
          {!active && can("reconciliation.create") && (
            <Button variant="secondary" onClick={async () => {
              try { const r = await api(`/jobs/${id}/reconciliation`, { method: "POST" }); router.push(`/reconciliation/${r.id}`); } catch (e) { setActionErr(e); }
            }}>Generate reconciliation</Button>
          )}
          {j.latest_report_id && <Link href={`/reconciliation/${j.latest_report_id}`}><Button variant="secondary">View reconciliation</Button></Link>}
        </>}
      />
      <ErrorBox error={actionErr} />
      {j.cancel_requested && active && <p className="mb-3 text-sm text-amber-700">Cancellation requested — the job will stop after the current batch.</p>}
      {j.error_summary && <p className="mb-3 rounded-md bg-slate-100 p-2 text-sm text-slate-700">{j.error_summary}</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-6">
        <Stat label="Read from source" value={s.total ?? 0} />
        <Stat label="Created" value={s.created ?? 0} tone="green" />
        <Stat label="Updated" value={s.updated ?? 0} tone="green" />
        <Stat label="Unchanged / dup / stale" value={(s.unchanged ?? 0) + (s.duplicates ?? 0) + (s.stale ?? 0)} hint="skipped idempotently" />
        <Stat label="Quarantined" value={s.quarantined ?? 0} tone={s.quarantined ? "amber" : undefined} href={`/quarantine?job_id=${id}`} />
        <Stat label="Failed (DLQ)" value={s.dead_lettered ?? 0} tone={s.dead_lettered ? "red" : undefined} href={`/dead-letters?job_id=${id}`} />
        <Stat label="Conflicts" value={s.conflicts ?? 0} tone={s.conflicts ? "amber" : undefined} href={`/conflicts?job_id=${id}`} />
        <Stat label="Retries" value={s.retries ?? 0} />
        <Stat label="Rate limited" value={s.rate_limited ?? 0} hint="429 responses honoured" />
        <Stat label="Duration" value={fmtDuration(j.duration_seconds)} />
        <Stat label="Throughput" value={j.throughput_per_second ? `${j.throughput_per_second}/s` : "—"} />
        <Stat label="Job attempts" value={`${j.attempts}/${j.max_attempts}`} hint={j.next_retry_at ? `next retry ${fmtDate(j.next_retry_at)}` : undefined} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2" title="Batches" description="Each batch commits its results and checkpoint atomically; a restarted worker resumes after the last completed batch.">
          {!batches ? <Spinner /> : batches.items.length === 0 ? <p className="text-sm text-slate-500">{active ? "Waiting for the first batch…" : "No batches."}</p> : (
            <>
              <Table>
                <thead><tr><Th>#</Th><Th>Status</Th><Th>Records</Th><Th>Synced</Th><Th>Quarantined</Th><Th>Failed</Th><Th>Retries</Th><Th>Checkpoint</Th><Th>Finished</Th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {batches.items.map((b: any) => (
                    <tr key={b.id} className="hover:bg-slate-50">
                      <Td><Link className="text-brand-600 hover:underline" href={`/batches/${b.id}`}>Batch {b.seq}</Link></Td>
                      <Td><StatusBadge status={b.status} /></Td>
                      <Td>{b.stats?.total ?? 0}</Td><Td>{b.stats?.succeeded ?? 0}</Td><Td>{b.stats?.quarantined ?? 0}</Td>
                      <Td>{b.stats?.dead_lettered ?? 0}</Td><Td>{b.stats?.retries ?? 0}</Td>
                      <Td className="mono text-xs">{b.cursor_after ? JSON.stringify(b.cursor_after.value ?? b.cursor_after.high_watermark) : "—"}</Td>
                      <Td className="text-xs">{fmtDate(b.finished_at)}</Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              <Pagination page={bpage} pageSize={20} total={batches.total} onPage={(p) => { setBpage(p); reloadB(); }} />
            </>
          )}
        </Card>
        <div className="space-y-4">
          <Card title="Record outcomes">
            <ul className="space-y-1 text-sm">
              {Object.entries(j.record_counts || {}).map(([k, v]) => (
                <li key={k} className="flex justify-between"><Link className="hover:underline" href={`/records?job_id=${id}&status=${k}`}><StatusBadge status={k} /></Link><span>{v as number}</span></li>
              ))}
              {Object.keys(j.record_counts || {}).length === 0 && <li className="text-slate-500">No records yet.</li>}
            </ul>
          </Card>
          <Card title="Open issues from this job">
            <ul className="space-y-1 text-sm">
              <li className="flex justify-between"><Link className="text-brand-600 hover:underline" href={`/quarantine?job_id=${id}`}>Quarantined</Link><span>{j.open_issues.quarantined}</span></li>
              <li className="flex justify-between"><Link className="text-brand-600 hover:underline" href={`/dead-letters?job_id=${id}`}>Dead letters</Link><span>{j.open_issues.dead_letters}</span></li>
              <li className="flex justify-between"><Link className="text-brand-600 hover:underline" href={`/conflicts?job_id=${id}`}>Conflicts</Link><span>{j.open_issues.conflicts}</span></li>
            </ul>
          </Card>
          {(j.parent_job_id || j.child_jobs.length > 0) && (
            <Card title="Related jobs">
              {j.parent_job_id && <p className="text-sm">Parent: <Link className="mono text-brand-600 hover:underline" href={`/jobs/${j.parent_job_id}`}>{shortId(j.parent_job_id)}</Link></p>}
              {j.child_jobs.map((c: any) => <p key={c.id} className="text-sm">{c.trigger}: <Link className="mono text-brand-600 hover:underline" href={`/jobs/${c.id}`}>{shortId(c.id)}</Link> <StatusBadge status={c.status} /></p>)}
            </Card>
          )}
        </div>
      </div>
      <Card className="mt-4" title="Operational events" description="Rate limits, retries and authentication refreshes recorded while this job ran.">
        {j.events.length === 0 ? <p className="text-sm text-slate-500">No events.</p> : (
          <Table>
            <thead><tr><Th>When</Th><Th>Kind</Th><Th>Detail</Th></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {j.events.map((e: any) => (
                <tr key={e.id}><Td className="whitespace-nowrap text-xs">{fmtDate(e.created_at)}</Td><Td><Badge tone={e.kind === "rate_limited" ? "amber" : "gray"}>{e.kind}</Badge></Td>
                  <Td>{e.kind === "retry" ? (
                    <ul className="text-xs">{(e.detail.retries || []).map((r: any, i: number) => <li key={i}>attempt {r.attempt}: {r.category} — waited {r.delay_s}s — {r.message}</li>)}</ul>
                  ) : <JsonView value={e.detail} className="max-h-32" />}</Td></tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Card className="mt-4" title="Retry policy"><JsonView value={j.retry_policy} className="max-h-40" /></Card>
    </>
  );
}
