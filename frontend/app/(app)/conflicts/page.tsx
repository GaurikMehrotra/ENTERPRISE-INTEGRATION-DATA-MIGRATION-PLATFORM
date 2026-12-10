"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Card, Empty, ErrorBox, Field, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

function Conflicts() {
  const sp = useSearchParams();
  const jobId = sp.get("job_id") || "";
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("open");
  const { data, error, loading, reload } = useApi<any>(`/conflicts${qs({ page, page_size: 25, status, job_id: jobId })}`);
  return (
    <>
      <PageHeader title="Conflicts" description="Records where the source and the target both changed the same fields since the last sync. Nothing is overwritten until an explicit policy or an operator decides." />
      <Toolbar>
        <div className="w-36"><Field label="Status" id="cs"><Select id="cs" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>{["open", "resolved", "dismissed", "all"].map((s) => <option key={s}>{s}</option>)}</Select></Field></div>
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? <Empty title="No conflicts" description="Mappings with the 'manual' policy, or 'newest wins' without trustworthy timestamps, send conflicting records here." /> : (
          <>
            <Table>
              <thead><tr><Th>External ID</Th><Th>Target key</Th><Th>Conflicting fields</Th><Th>Policy</Th><Th>Status</Th><Th>Job</Th><Th>Detected</Th><Th /></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((c: any) => (
                  <tr key={c.id} className="hover:bg-slate-50">
                    <Td className="mono">{c.external_id}</Td><Td className="mono text-xs">{c.target_key}</Td>
                    <Td className="text-xs">{c.field_conflicts.map((f: any) => f.field).join(", ")}</Td>
                    <Td>{c.policy}</Td><Td><StatusBadge status={c.status} /></Td>
                    <Td><Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${c.job_id}`}>{shortId(c.job_id)}</Link></Td>
                    <Td className="text-xs">{fmtDate(c.created_at)}</Td>
                    <Td><Link className="text-sm text-brand-600 hover:underline" href={`/conflicts/${c.id}`}>{c.status === "open" ? "Resolve" : "View"}</Link></Td>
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

export default function ConflictsPage() {
  return <Suspense fallback={<Spinner />}><Conflicts /></Suspense>;
}
