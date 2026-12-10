"use client";

import Link from "next/link";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Badge, Card, DemoBadge, Empty, ErrorBox, PageHeader, Spinner, Stat, StatusBadge, Table, Td, Th } from "@/components/ui";
import { fmtRelative, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function Dashboard() {
  const { org } = useSession();
  const { data, error, loading, reload } = useApi<any>("/ops/overview?days=14", { poll: 10000 });
  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const d = data!;
  const recs = d.records_by_status || {};
  const ok = ["created", "updated", "unchanged", "duplicate", "stale"].reduce((a, k) => a + (recs[k] || 0), 0);
  const totalRecs = Object.values(recs).reduce((a: number, b: any) => a + b, 0) as number;
  const unhealthy = d.connectors.filter((c: any) => c.health_status === "unhealthy").length;
  return (
    <>
      <PageHeader
        title="Operations dashboard"
        description={`Last ${d.window_days} days for ${org?.name}. Figures are computed live from job, record and event history.`}
        badge={org?.is_demo ? <DemoBadge /> : undefined}
      />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Records synced" value={ok.toLocaleString()} hint={`${totalRecs.toLocaleString()} processed`} tone="green" href="/records" />
        <Stat label="Open quarantine" value={d.open_quarantine} tone={d.open_quarantine ? "amber" : undefined} href="/quarantine" hint="Invalid records awaiting a fix" />
        <Stat label="Failed (DLQ)" value={d.open_dead_letters} tone={d.open_dead_letters ? "red" : undefined} href="/dead-letters" hint={`${d.replay_eligible} eligible for replay`} />
        <Stat label="Open conflicts" value={d.open_conflicts} tone={d.open_conflicts ? "amber" : undefined} href="/conflicts" hint="Need an operator decision" />
        <Stat label="Rate-limit events" value={d.rate_limit_events} hint="HTTP 429 from remote systems" href="/health" />
        <Stat label="Retries" value={d.retries} hint="Bounded, with backoff + jitter" />
        <Stat label="Unbalanced reconciliations" value={d.unbalanced_reports} tone={d.unbalanced_reports ? "red" : undefined} href="/reconciliation" />
        <Stat label="Unhealthy connectors" value={unhealthy} tone={unhealthy ? "red" : undefined} href="/health" hint={`${d.connectors.length} configured`} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2" title="Record outcomes per day">
          {d.daily.length === 0 ? (
            <Empty title="No records processed yet" description="Run a synchronization job to see throughput here." action={<Link className="text-sm text-brand-600 hover:underline" href="/jobs">Go to jobs</Link>} />
          ) : (
            <div className="h-64" role="img" aria-label="Stacked bar chart of record outcomes per day">
              <ResponsiveContainer>
                <BarChart data={d.daily}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="day" tick={{ fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="ok" name="Synced" stackId="a" fill="#10b981" />
                  <Bar dataKey="quarantined" name="Quarantined" stackId="a" fill="#f59e0b" />
                  <Bar dataKey="dead_lettered" name="Failed" stackId="a" fill="#ef4444" />
                  <Bar dataKey="conflicts" name="Conflicts" stackId="a" fill="#8b5cf6" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>
        <Card title="Connector health" actions={<Link href="/health" className="text-xs text-brand-600 hover:underline">Details</Link>}>
          {d.connectors.length === 0 ? (
            <Empty title="No connectors" action={<Link className="text-sm text-brand-600 hover:underline" href="/connectors/new">Add a connector</Link>} />
          ) : (
            <ul className="divide-y divide-slate-100">
              {d.connectors.map((c: any) => (
                <li key={c.id} className="flex items-center justify-between py-2 text-sm">
                  <Link href={`/connectors/${c.id}`} className="truncate hover:underline">{c.name}</Link>
                  <span className="flex items-center gap-2">
                    <span className="text-xs text-slate-400">{fmtRelative(c.last_health_at)}</span>
                    <StatusBadge status={c.health_status} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Job duration & throughput (recent)">
          {d.job_durations.length === 0 ? <Empty title="No finished jobs yet" /> : (
            <div className="h-56" role="img" aria-label="Bar chart of recent job durations">
              <ResponsiveContainer>
                <BarChart data={[...d.job_durations].reverse().map((j: any) => ({ ...j, label: shortId(j.job_id) }))}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tick={{ fontSize: 10 }} />
                  <YAxis yAxisId="l" tick={{ fontSize: 11 }} />
                  <YAxis yAxisId="r" orientation="right" tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar yAxisId="l" dataKey="seconds" name="Duration (s)" fill="#3b6cf6" />
                  <Bar yAxisId="r" dataKey="throughput" name="Records/s" fill="#94a3b8" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Card>
        <Card title="Recent jobs" actions={<Link href="/jobs" className="text-xs text-brand-600 hover:underline">All jobs</Link>}>
          {d.recent_jobs.length === 0 ? <Empty title="No jobs yet" /> : (
            <Table>
              <thead><tr><Th>Job</Th><Th>Trigger</Th><Th>Status</Th><Th>Records</Th><Th>Finished</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {d.recent_jobs.map((j: any) => (
                  <tr key={j.id}>
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/jobs/${j.id}`}>{shortId(j.id)}</Link> {j.is_demo && <Badge tone="violet">demo</Badge>}</Td>
                    <Td>{j.trigger}</Td>
                    <Td><StatusBadge status={j.status} /></Td>
                    <Td>{j.stats?.total ?? 0}</Td>
                    <Td className="text-xs">{fmtRelative(j.finished_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      </div>
      <p className="mt-4 text-xs text-slate-400">Data refreshes every 10 seconds.</p>
    </>
  );
}
