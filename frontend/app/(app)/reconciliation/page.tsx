"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Card, DemoBadge, Empty, ErrorBox, Field, PageHeader, Pagination, Select, Spinner, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function ReconciliationList() {
  const [page, setPage] = useState(1);
  const [balanced, setBalanced] = useState("");
  const { data, error, loading, reload } = useApi<any>(`/reconciliation${qs({ page, page_size: 25, balanced })}`);
  return (
    <>
      <PageHeader title="Reconciliation" description="Every source record accounted for, and successful writes verified against the live target. Reports are generated automatically when a job finishes, or on demand from a job." />
      <Toolbar>
        <div className="w-40"><Field label="Result" id="rb"><Select id="rb" value={balanced} onChange={(e) => { setBalanced(e.target.value); setPage(1); }}><option value="">All</option><option value="true">Balanced</option><option value="false">Discrepancies</option></Select></Field></div>
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? <Empty title="No reconciliation reports" description="Run a sync job; a report is produced when it finishes." /> : (
          <>
            <Table>
              <thead><tr><Th>Report</Th><Th>Job</Th><Th>Mapping</Th><Th>Source records</Th><Th>Accounted</Th><Th>Target verified</Th><Th>Discrepancies</Th><Th>Result</Th><Th>Generated</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((r: any) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/reconciliation/${r.id}`}>{shortId(r.id)}</Link> <DemoBadge show={!!r.summary?.is_demo} /></Td>
                    <Td><Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${r.job_id}`}>{shortId(r.job_id)}</Link></Td>
                    <Td>{r.summary?.mapping} <span className="text-xs text-slate-400">v{r.summary?.mapping_version}</span></Td>
                    <Td>{r.summary?.source_total}</Td><Td>{r.summary?.accounted}</Td>
                    <Td>{r.summary?.target_matched}/{r.summary?.target_checked}</Td>
                    <Td>{r.discrepancy_count}</Td>
                    <Td>{r.balanced ? <Badge tone="green">balanced</Badge> : <Badge tone="red">discrepancies</Badge>}</Td>
                    <Td className="text-xs">{fmtDate(r.created_at)}</Td>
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
