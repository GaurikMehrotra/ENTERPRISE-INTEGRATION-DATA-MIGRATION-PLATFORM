"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Card, ErrorBox, JsonView, PageHeader, Spinner, StatusBadge, Table, Td, Th } from "@/components/ui";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function BatchDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: b, error, loading, reload } = useApi<any>(`/batches/${id}`);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  return (
    <>
      <PageHeader title={`Batch ${b.seq}`} badge={<StatusBadge status={b.status} />}
        description={`Job ${shortId(b.job_id)} · started ${fmtDate(b.started_at)} · finished ${fmtDate(b.finished_at)}`}
        actions={<Link className="text-sm text-brand-600 hover:underline" href={`/jobs/${b.job_id}`}>← Back to job</Link>} />
      <div className="mb-4 grid gap-4 md:grid-cols-3">
        <Card title="Checkpoint before"><JsonView value={b.cursor_before} className="max-h-40" /></Card>
        <Card title="Checkpoint after (committed)"><JsonView value={b.cursor_after} className="max-h-40" /></Card>
        <Card title="Batch statistics"><JsonView value={b.stats} className="max-h-40" /></Card>
      </div>
      <Card title={`Records (${b.records.length})`}>
        <Table>
          <thead><tr><Th>External ID</Th><Th>Source reference</Th><Th>Status</Th><Th>Attempts</Th><Th>Reason</Th></tr></thead>
          <tbody className="divide-y divide-slate-100">
            {b.records.map((r: any) => (
              <tr key={r.id} className="hover:bg-slate-50">
                <Td><Link className="mono text-brand-600 hover:underline" href={`/records/${r.id}`}>{r.external_id}</Link></Td>
                <Td className="mono text-xs">{r.source_ref}</Td>
                <Td><StatusBadge status={r.status} /></Td>
                <Td>{r.attempts}</Td>
                <Td className="text-xs">{r.error_message || "—"}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      </Card>
    </>
  );
}
