"use client";

import { Fragment, useState } from "react";
import { Badge, Card, Empty, ErrorBox, Field, Input, JsonView, PageHeader, Pagination, Select, Spinner, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const RTYPES = ["", "connector", "credential", "mapping", "sync_job", "dead_letter", "quarantine", "conflict", "member", "organization", "user", "reconciliation_report", "webhook"];

export default function AuditPage() {
  const [page, setPage] = useState(1);
  const [f, setF] = useState({ action: "", resource_type: "", actor: "", since: "" });
  const [applied, setApplied] = useState(f);
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, loading, reload } = useApi<any>(`/audit${qs({ page, page_size: 50, ...applied, since: applied.since ? new Date(applied.since).toISOString() : "" })}`);
  return (
    <>
      <PageHeader title="Audit history" description="Append-only record of security-relevant and operational actions. Credentials and sensitive payloads are never stored here." />
      <form onSubmit={(e) => { e.preventDefault(); setApplied(f); setPage(1); }}>
        <Toolbar>
          <div className="w-48"><Field label="Action prefix" id="aa"><Input id="aa" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} placeholder="e.g. credential." /></Field></div>
          <div className="w-48"><Field label="Resource type" id="ar"><Select id="ar" value={f.resource_type} onChange={(e) => setF({ ...f, resource_type: e.target.value })}>{RTYPES.map((r) => <option key={r} value={r}>{r || "All"}</option>)}</Select></Field></div>
          <div className="w-48"><Field label="Actor" id="ac"><Input id="ac" value={f.actor} onChange={(e) => setF({ ...f, actor: e.target.value })} placeholder="email contains" /></Field></div>
          <div className="w-52"><Field label="Since" id="as"><Input id="as" type="datetime-local" value={f.since} onChange={(e) => setF({ ...f, since: e.target.value })} /></Field></div>
          <button type="submit" className="mb-0.5 h-9 self-end rounded-md bg-brand-600 px-3 text-sm font-medium text-white hover:bg-brand-700">Apply</button>
        </Toolbar>
      </form>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? <Empty title="No matching audit events" /> : (
          <>
            <Table>
              <thead><tr><Th>When</Th><Th>Actor</Th><Th>Action</Th><Th>Resource</Th><Th>Outcome</Th><Th>Correlation</Th><Th>IP</Th><Th /></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((a: any) => (
                  <Fragment key={a.id}>
                    <tr>
                      <Td className="whitespace-nowrap text-xs">{fmtDate(a.created_at)}</Td>
                      <Td className="text-xs">{a.actor_label || a.actor_type}</Td>
                      <Td className="mono text-xs">{a.action}</Td>
                      <Td className="text-xs">{a.resource_type}{a.resource_id && <span className="mono text-slate-400"> {shortId(a.resource_id)}</span>}</Td>
                      <Td><Badge tone={a.outcome === "success" ? "green" : "red"}>{a.outcome}</Badge></Td>
                      <Td className="mono text-[11px] text-slate-400">{a.correlation_id ? shortId(a.correlation_id) : "—"}</Td>
                      <Td className="mono text-[11px]">{a.ip_address || "—"}</Td>
                      <Td>{a.details && Object.keys(a.details).length > 0 && <button className="text-xs text-brand-600 hover:underline" onClick={() => setOpen(open === a.id ? null : a.id)}>{open === a.id ? "Hide" : "Details"}</button>}</Td>
                    </tr>
                    {open === a.id && <tr><Td colSpan={8}><JsonView value={a.details} className="max-h-48" /></Td></tr>}
                  </Fragment>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={50} total={data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
