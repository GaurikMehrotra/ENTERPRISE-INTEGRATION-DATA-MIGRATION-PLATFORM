"use client";

import Link from "next/link";
import { useState } from "react";
import { NewJobDialog } from "@/components/new-job-dialog";
import { Badge, Button, Card, Empty, ErrorBox, Field, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate, fmtDuration, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const STATUSES = ["queued", "running", "retry_waiting", "partially_completed", "completed", "failed", "cancelled"];

export default function JobsPage() {
  const { can } = useSession();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [trigger, setTrigger] = useState("");
  const [open, setOpen] = useState(false);
  const { data, error, loading, reload } = useApi<any>(`/jobs${qs({ page, page_size: 20, status, trigger })}`, { poll: 4000 });
  return (
    <>
      <PageHeader
        title="Synchronization jobs"
        description="Every run of a mapping: batches, outcomes, retries and checkpoints. Jobs refresh automatically."
        actions={can("jobs.create") && <Button onClick={() => setOpen(true)}>New sync job</Button>}
      />
      <Toolbar>
        <div className="w-48"><Field label="Status" id="f-status"><Select id="f-status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}><option value="">All</option>{STATUSES.map((s) => <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}</Select></Field></div>
        <div className="w-40"><Field label="Trigger" id="f-trigger"><Select id="f-trigger" value={trigger} onChange={(e) => { setTrigger(e.target.value); setPage(1); }}><option value="">All</option>{["manual", "replay", "reprocess", "webhook"].map((s) => <option key={s}>{s}</option>)}</Select></Field></div>
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? (
          <Empty title="No jobs match" description="Create a job from a saved mapping to start synchronizing." />
        ) : (
          <>
            <Table>
              <thead><tr><Th>Job</Th><Th>Mapping</Th><Th>Trigger</Th><Th>Status</Th><Th>Total</Th><Th>Synced</Th><Th>Quarantined</Th><Th>Failed</Th><Th>Retries</Th><Th>Duration</Th><Th>Created</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((j: any) => (
                  <tr key={j.id} className="hover:bg-slate-50">
                    <Td><Link href={`/jobs/${j.id}`} className="mono text-brand-600 hover:underline">{shortId(j.id)}</Link> {j.is_demo && <Badge tone="violet">demo</Badge>}</Td>
                    <Td>{j.mapping_name} <span className="text-xs text-slate-400">v{j.mapping_version}</span></Td>
                    <Td>{j.trigger}{j.mode === "incremental" && <span className="text-xs text-slate-400"> · incr.</span>}</Td>
                    <Td><StatusBadge status={j.status} /></Td>
                    <Td>{j.stats?.total ?? 0}</Td>
                    <Td>{j.stats?.succeeded ?? 0}</Td>
                    <Td>{j.stats?.quarantined ?? 0}</Td>
                    <Td>{j.stats?.dead_lettered ?? 0}</Td>
                    <Td>{j.stats?.retries ?? 0}</Td>
                    <Td>{fmtDuration(j.duration_seconds)}</Td>
                    <Td className="whitespace-nowrap text-xs">{fmtDate(j.created_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={20} total={data.total} onPage={setPage} />
          </>
        )}
      </Card>
      <NewJobDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}
