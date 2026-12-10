"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Card, Empty, ErrorBox, Field, Input, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const STATUSES = ["created", "updated", "unchanged", "duplicate", "stale", "quarantined", "dead_lettered", "conflict"];

function Records() {
  const sp = useSearchParams();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState(sp.get("status") || "");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const jobId = sp.get("job_id") || "";
  const { data, error, loading, reload } = useApi<any>(`/records${qs({ page, page_size: 25, status, q: search, job_id: jobId })}`);
  return (
    <>
      <PageHeader title="Record explorer" description="Every source record processed, with its source data, normalized envelope, mapped payload and target status." />
      <Toolbar>
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setSearch(q); setPage(1); }}>
          <div className="w-64"><Field label="Search external ID / source ref" id="rq"><Input id="rq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. CUST-010" /></Field></div>
        </form>
        <div className="w-48"><Field label="Status" id="rs"><Select id="rs" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}><option value="">All</option>{STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}</Select></Field></div>
        {jobId && <p className="pb-2 text-sm text-slate-500">Filtered to job <Link className="mono text-brand-600 hover:underline" href={`/jobs/${jobId}`}>{shortId(jobId)}</Link> · <Link className="text-brand-600 hover:underline" href="/records">clear</Link></p>}
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? <Empty title="No records found" /> : (
          <>
            <Table>
              <thead><tr><Th>External ID</Th><Th>Status</Th><Th>Source reference</Th><Th>Target key</Th><Th>Error</Th><Th>Job</Th><Th>When</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((r: any) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/records/${r.id}`}>{r.external_id}</Link></Td>
                    <Td><StatusBadge status={r.status} /></Td>
                    <Td className="mono text-xs">{r.source_ref}</Td>
                    <Td className="mono text-xs">{r.target_key || "—"}</Td>
                    <Td className="max-w-xs text-xs">{r.error_message || "—"}</Td>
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

export default function RecordsPage() {
  return <Suspense fallback={<Spinner />}><Records /></Suspense>;
}
