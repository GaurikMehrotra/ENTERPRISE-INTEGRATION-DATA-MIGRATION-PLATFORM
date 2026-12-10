"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, DemoBadge, Empty, ErrorBox, Field, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { fmtDate, fmtRelative, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function HealthPage() {
  const { can } = useSession();
  const health = useApi<any[]>("/ops/connector-health", { poll: 15000 });
  const [page, setPage] = useState(1);
  const [kind, setKind] = useState("");
  const events = useApi<any>(`/ops/events${qs({ page, page_size: 20, kind })}`, { poll: 10000 });
  const [testing, setTesting] = useState<string | null>(null);
  const [testErr, setTestErr] = useState<any>(null);
  const test = async (id: string) => {
    setTesting(id); setTestErr(null);
    try { await api(`/connectors/${id}/test`, { method: "POST" }); health.reload(); } catch (e) { setTestErr(e); } finally { setTesting(null); }
  };
  const names = Object.fromEntries((health.data || []).map((c) => [c.id, c.name]));
  return (
    <>
      <PageHeader title="Integration health" description="Live connection checks, sync recency and rate-limit pressure per connector. Values come from real health checks and job history." />
      <ErrorBox error={testErr} />
      <Card className="p-0">
        {health.error ? <ErrorBox error={health.error} onRetry={health.reload} /> : !health.data ? <Spinner /> : health.data.length === 0 ? <Empty title="No connectors configured" action={<Link href="/connectors/new"><Button>Add connector</Button></Link>} /> : (
          <Table>
            <thead><tr><Th>Connector</Th><Th>Role</Th><Th>Health</Th><Th>Latency</Th><Th>Checked</Th><Th>Last success</Th><Th>Last failure</Th><Th>Running</Th><Th>429s (24h)</Th><Th /></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {health.data.map((c) => (
                <tr key={c.id}>
                  <Td><Link className="font-medium text-brand-600 hover:underline" href={`/connectors/${c.id}`}>{c.name}</Link> <DemoBadge show={c.is_demo} /><div className="mono text-[11px] text-slate-400">{c.type}</div></Td>
                  <Td>{c.role}</Td>
                  <Td><StatusBadge status={c.is_active ? c.health_status : "disabled"} />{c.health_message && <div className="max-w-xs text-xs text-slate-500">{c.health_message}</div>}</Td>
                  <Td>{c.latency_ms != null ? `${c.latency_ms} ms` : "—"}</Td>
                  <Td className="text-xs">{fmtRelative(c.last_health_at)}</Td>
                  <Td className="text-xs">{fmtRelative(c.last_successful_sync)}</Td>
                  <Td className="text-xs">{fmtRelative(c.last_failed_sync)}</Td>
                  <Td>{c.running_jobs}</Td>
                  <Td>{c.rate_limit_events_24h > 0 ? <Badge tone="amber">{c.rate_limit_events_24h}</Badge> : 0}</Td>
                  <Td>{can("connectors.test") && <Button size="sm" variant="secondary" disabled={testing === c.id} onClick={() => test(c.id)}>{testing === c.id ? "Testing…" : "Test now"}</Button>}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <h2 className="mb-2 mt-6 text-lg font-semibold">Operational events</h2>
      <Toolbar>
        <div className="w-48"><Field label="Kind" id="ek"><Select id="ek" value={kind} onChange={(e) => { setKind(e.target.value); setPage(1); }}><option value="">All</option>{["rate_limited", "retry", "auth_refreshed", "health_check", "error"].map((k) => <option key={k}>{k}</option>)}</Select></Field></div>
      </Toolbar>
      <Card className="p-0">
        {events.error ? <ErrorBox error={events.error} onRetry={events.reload} /> : !events.data ? <Spinner /> : events.data.items.length === 0 ? <Empty title="No events recorded" /> : (
          <>
            <Table>
              <thead><tr><Th>When</Th><Th>Kind</Th><Th>Connector</Th><Th>Job</Th><Th>Detail</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {events.data.items.map((e: any) => (
                  <tr key={e.id}>
                    <Td className="whitespace-nowrap text-xs">{fmtDate(e.created_at)}</Td>
                    <Td><Badge tone={e.kind === "rate_limited" ? "amber" : e.kind === "error" ? "red" : "gray"}>{e.kind}</Badge></Td>
                    <Td className="text-xs">{e.connector_id ? names[e.connector_id] || shortId(e.connector_id) : "—"}</Td>
                    <Td>{e.job_id ? <Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${e.job_id}`}>{shortId(e.job_id)}</Link> : "—"}</Td>
                    <Td className="mono max-w-lg truncate text-xs">{JSON.stringify(e.detail)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={20} total={events.data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
