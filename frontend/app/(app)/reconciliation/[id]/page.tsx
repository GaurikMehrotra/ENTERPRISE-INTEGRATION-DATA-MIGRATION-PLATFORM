"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Button, Card, DemoBadge, Empty, ErrorBox, Notice, PageHeader, Spinner, Stat, Table, Td, Th } from "@/components/ui";
import { download } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const COLORS: Record<string, string> = { created: "#16a34a", updated: "#2563eb", unchanged: "#64748b", duplicate: "#94a3b8", stale: "#a3a3a3", quarantined: "#d97706", dead_lettered: "#dc2626", conflict: "#7c3aed", skipped: "#cbd5e1" };

export default function ReconciliationDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const { data: r, error, loading, reload } = useApi<any>(`/reconciliation/${id}`);
  const [dlErr, setDlErr] = useState<any>(null);
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const s = r.summary || {};
  const disp = Object.entries(s.dispositions || {}).map(([k, v]) => ({ status: k, count: v as number }));
  const exp = async (fmt: string) => { setDlErr(null); try { await download(`/reconciliation/${id}/export?format=${fmt}`, `reconciliation-${r.job_id}.${fmt}`); } catch (e) { setDlErr(e); } };
  return (
    <>
      <PageHeader title={`Reconciliation ${shortId(r.id)}`} badge={<>{r.balanced ? <Badge tone="green">balanced</Badge> : <Badge tone="red">discrepancies</Badge>} <DemoBadge show={!!s.is_demo} /></>}
        description={`Job ${shortId(r.job_id)} (${s.job_status}) · mapping ${s.mapping} v${s.mapping_version} · generated ${fmtDate(r.created_at)}`}
        actions={can("reconciliation.export") && <div className="flex gap-2"><Button variant="secondary" onClick={() => exp("csv")}>Export CSV</Button><Button variant="secondary" onClick={() => exp("json")}>Export JSON</Button></div>} />
      <ErrorBox error={dlErr} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Source records" value={s.source_total} />
        <Stat label="Accounted for" value={s.accounted} tone={s.accounted === s.source_total ? "green" : "red"} />
        <Stat label="Target checked" value={s.target_checked} />
        <Stat label="Target matched" value={s.target_matched} tone={s.target_matched === s.target_checked ? "green" : "red"} />
        <Stat label="Open failures" value={s.open_dead_letters ?? 0} tone={s.open_dead_letters ? "amber" : undefined} href={`/dead-letters?job_id=${r.job_id}`} />
      </div>
      {s.target_verification_error && <div className="mt-3"><Notice tone="amber">Target verification could not complete: {s.target_verification_error}</Notice></div>}
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Record dispositions" description="Final outcome of every source record in this job.">
          {disp.length === 0 ? <Empty title="No records" /> : (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={disp} layout="vertical" margin={{ left: 30 }}>
                  <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                  <XAxis type="number" allowDecimals={false} />
                  <YAxis type="category" dataKey="status" width={100} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#2563eb" radius={[0, 4, 4, 0]} isAnimationActive={false}
                    shape={(p: any) => <rect x={p.x} y={p.y} width={p.width} height={p.height} fill={COLORS[p.payload.status] || "#2563eb"} rx={3} />} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
          <Table className="mt-2"><tbody className="divide-y divide-slate-100">{disp.map((d) => <tr key={d.status}><Td>{d.status}</Td><Td className="text-right">{d.count}</Td></tr>)}</tbody></Table>
        </Card>
        <Card title={`Discrepancies (${r.discrepancies.length})`} description="Unaccounted records and target records that do not match what was written.">
          {r.discrepancies.length === 0 ? <Empty title="No discrepancies" description="Every source record has a disposition and verified target records match." /> : (
            <Table>
              <thead><tr><Th>External ID</Th><Th>Kind</Th><Th>Detail</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {r.discrepancies.map((d: any, i: number) => <tr key={i}><Td className="mono">{d.external_id}</Td><Td><Badge tone="red">{d.kind}</Badge></Td><Td className="text-xs">{d.detail}</Td></tr>)}
              </tbody>
            </Table>
          )}
        </Card>
      </div>
      <p className="mt-4 text-sm"><Link className="text-brand-600 hover:underline" href={`/records?job_id=${r.job_id}`}>Inspect per-record results for this job →</Link></p>
    </>
  );
}
