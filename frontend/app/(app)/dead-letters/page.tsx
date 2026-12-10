"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Badge, Card, ConfirmButton, Empty, ErrorBox, Field, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function DeadLetters() {
  const sp = useSearchParams();
  const router = useRouter();
  const { can } = useSession();
  const jobId = sp.get("job_id") || "";
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("open");
  const [eligible, setEligible] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const { data, error, loading, reload } = useApi<any>(`/dead-letters${qs({ page, page_size: 25, status, job_id: jobId, eligible })}`, { poll: 5000 });
  const items = data?.items || [];
  const selectable = items.filter((x: any) => x.status === "open" && x.replay_eligible);
  const toggle = (id: string) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  return (
    <>
      <PageHeader title="Failed records (dead-letter queue)" description="Records whose write failed permanently or after the bounded retry budget was exhausted. Eligible failures can be replayed safely: records already written are never duplicated." />
      <Toolbar>
        <div className="w-36"><Field label="Status" id="ds"><Select id="ds" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); setSel(new Set()); }}>{["open", "replaying", "replayed", "discarded", "all"].map((s) => <option key={s}>{s}</option>)}</Select></Field></div>
        <div className="w-40"><Field label="Replay eligibility" id="de"><Select id="de" value={eligible} onChange={(e) => { setEligible(e.target.value); setPage(1); }}><option value="">Any</option><option value="true">Eligible</option><option value="false">Not eligible</option></Select></Field></div>
        <div className="ml-auto flex gap-2">
          {can("dlq.replay") && (
            <ConfirmButton disabled={sel.size === 0} title={`Replay ${sel.size} failed record(s)?`} confirmLabel="Replay now"
              message={<>A replay job re-sends the stored source records through the original mapping version with the same idempotency keys. Make sure the cause (for example a target outage) is resolved first.</>}
              onConfirm={async () => { const r = await api("/dead-letters/replay", { method: "POST", body: { ids: [...sel] } }); setSel(new Set()); router.push(`/jobs/${r.jobs[0]}`); }}>
              Replay selected ({sel.size})
            </ConfirmButton>
          )}
          {can("dlq.discard") && (
            <ConfirmButton variant="destructive" requireReason disabled={sel.size === 0} title="Discard failed records?" confirmLabel="Discard"
              message="Discarded failures are closed without being written. This is audited."
              onConfirm={async (reason) => { await api("/dead-letters/discard", { method: "POST", body: { ids: [...sel], reason } }); setSel(new Set()); reload(); }}>
              Discard
            </ConfirmButton>
          )}
        </div>
      </Toolbar>
      {jobId && <p className="mb-2 text-sm text-slate-500">Job <Link className="mono text-brand-600 hover:underline" href={`/jobs/${jobId}`}>{shortId(jobId)}</Link> · <Link className="text-brand-600 hover:underline" href="/dead-letters">show all</Link></p>}
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : items.length === 0 ? <Empty title="No failed records" description="Permanently failed writes will appear here." /> : (
          <>
            <Table>
              <thead><tr>
                <Th><input type="checkbox" aria-label="Select all eligible" checked={selectable.length > 0 && selectable.every((x: any) => sel.has(x.id))} onChange={(e) => setSel(e.target.checked ? new Set(selectable.map((x: any) => x.id)) : new Set())} /></Th>
                <Th>External ID</Th><Th>Category</Th><Th>Reason</Th><Th>Attempts</Th><Th>Replay</Th><Th>Status</Th><Th>Job</Th><Th>Failed</Th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((r: any) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <Td><input type="checkbox" aria-label={`Select ${r.external_id}`} disabled={!(r.status === "open" && r.replay_eligible)} checked={sel.has(r.id)} onChange={() => toggle(r.id)} /></Td>
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/records/${r.record_result_id}`}>{r.external_id}</Link><div className="mono text-[11px] text-slate-400">{r.source_ref}</div></Td>
                    <Td><Badge tone={["transient", "rate_limited", "timeout"].includes(r.error_category) ? "amber" : "red"}>{r.error_category}</Badge></Td>
                    <Td className="max-w-sm text-xs">{r.reason}</Td>
                    <Td>{r.attempts}</Td>
                    <Td className="text-xs">{r.replay_eligible ? <Badge tone="green">eligible</Badge> : <Badge tone="gray">not eligible</Badge>}<div className="text-slate-400">{r.eligibility_reason !== "eligible" && r.eligibility_reason}{r.replay_count > 0 && ` · replayed ${r.replay_count}×`}</div></Td>
                    <Td><StatusBadge status={r.status} />{r.replay_job_id && <div><Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${r.replay_job_id}`}>replay {shortId(r.replay_job_id)}</Link></div>}</Td>
                    <Td><Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${r.job_id}`}>{shortId(r.job_id)}</Link></Td>
                    <Td className="whitespace-nowrap text-xs">{fmtDate(r.created_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={25} total={data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

export default function DeadLettersPage() {
  return <Suspense fallback={<Spinner />}><DeadLetters /></Suspense>;
}
