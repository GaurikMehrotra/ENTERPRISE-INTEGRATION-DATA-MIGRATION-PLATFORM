"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { TraceTable } from "@/components/trace-table";
import { Card, ErrorBox, JsonView, PageHeader, Spinner, StatusBadge, Table, Tabs, Td, Th } from "@/components/ui";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function RecordDetail() {
  const { id } = useParams<{ id: string }>();
  const [tab, setTab] = useState("trace");
  const { data: r, error, loading, reload } = useApi<any>(`/records/${id}`);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  return (
    <>
      <PageHeader title={`Record ${r.external_id}`} badge={<StatusBadge status={r.status} />}
        description={`${r.source_ref} · job ${shortId(r.job_id)} · ${fmtDate(r.created_at)}`}
        actions={<><Link className="text-sm text-brand-600 hover:underline" href={`/batches/${r.batch_id}`}>Batch</Link><Link className="text-sm text-brand-600 hover:underline" href={`/jobs/${r.job_id}`}>Job</Link></>} />
      {r.error_message && (
        <div className="mb-4 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm">
          <p className="font-medium">{r.error_category}: {r.error_message}</p>
          {r.issues?.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-xs">
              {r.issues.map((i: any, n: number) => <li key={n}><span className="mono">{i.path || "record"}</span> — {i.message} <span className="text-slate-500">({i.code}{i.value_preview ? `, value “${i.value_preview}”` : ""}; {i.validator})</span></li>)}
            </ul>
          )}
        </div>
      )}
      <div className="mb-4 grid gap-3 text-sm md:grid-cols-4">
        <Card title="Attempts">{r.attempts}</Card>
        <Card title="Target key"><span className="mono">{r.target_key || "—"}</span></Card>
        <Card title="Idempotency key"><span className="mono break-all text-xs">{r.idempotency_key || "—"}</span></Card>
        <Card title="Content hash"><span className="mono break-all text-xs">{r.content_hash || "—"}</span></Card>
      </div>
      <Tabs active={tab} onChange={setTab} tabs={[{ id: "trace", label: "Field trace" }, { id: "source", label: "Source data" }, { id: "canonical", label: "Canonical envelope" }, { id: "mapped", label: "Target payload" }, { id: "history", label: "History" }]} />
      {tab === "trace" && <Card><TraceTable traces={r.traces} /></Card>}
      {tab === "source" && <Card description="As read from the source system (sensitive keys masked)."><JsonView value={r.source_data} /></Card>}
      {tab === "canonical" && <Card description="Normalized envelope with provenance, schema version and tenant."><JsonView value={r.canonical} /></Card>}
      {tab === "mapped" && <Card description="Payload sent to (or intended for) the target."><JsonView value={r.mapped} /></Card>}
      {tab === "history" && (
        <Card>
          <Table>
            <thead><tr><Th>When</Th><Th>Job</Th><Th>Status</Th><Th>Error</Th></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {r.history.map((h: any) => (
                <tr key={h.id}><Td className="text-xs">{fmtDate(h.created_at)}</Td><Td><Link className="mono text-brand-600 hover:underline" href={`/records/${h.id}`}>{shortId(h.job_id)}</Link></Td><Td><StatusBadge status={h.status} /></Td><Td className="text-xs">{h.error_category || "—"}</Td></tr>
              ))}
            </tbody>
          </Table>
        </Card>
      )}
    </>
  );
}
