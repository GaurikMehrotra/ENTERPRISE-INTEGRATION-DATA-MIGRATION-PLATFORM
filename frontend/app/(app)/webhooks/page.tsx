"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, ConfirmButton, DemoBadge, Empty, ErrorBox, JsonView, Notice, PageHeader, Pagination, Spinner, StatusBadge, Table, Td, Textarea, Th, Field } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function Events({ id }: { id: string }) {
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, reload } = useApi<any>(`/webhook-connectors/${id}/events${qs({ page, page_size: 15 })}`, { poll: 5000 });
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Spinner />;
  if (data.items.length === 0) return <Empty title="No events received yet" />;
  return (
    <>
      <Table>
        <thead><tr><Th>Event ID</Th><Th>Type</Th><Th>Occurred</Th><Th>Received</Th><Th>Status</Th><Th>Job</Th><Th /></tr></thead>
        <tbody className="divide-y divide-slate-100">
          {data.items.map((e: any) => (
            <tr key={e.id}>
              <Td className="mono text-xs">{e.event_id}</Td><Td className="text-xs">{e.event_type}</Td>
              <Td className="text-xs">{fmtDate(e.occurred_at)}</Td><Td className="text-xs">{fmtDate(e.received_at)}</Td>
              <Td><StatusBadge status={e.status} /></Td>
              <Td>{e.job_id ? <Link className="mono text-xs text-brand-600 hover:underline" href={`/jobs/${e.job_id}`}>{shortId(e.job_id)}</Link> : "—"}</Td>
              <Td><button className="text-xs text-brand-600 hover:underline" onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? "Hide" : "Payload"}</button></Td>
            </tr>
          ))}
        </tbody>
      </Table>
      {open && <JsonView className="mt-2 max-h-64" value={data.items.find((e: any) => e.id === open)} />}
      <Pagination page={page} pageSize={15} total={data.total} onPage={setPage} />
    </>
  );
}

export default function WebhooksPage() {
  const { can } = useSession();
  const { data, error, loading, reload } = useApi<any[]>("/webhook-connectors");
  const [result, setResult] = useState<Record<string, any>>({});
  const [secret, setSecret] = useState<Record<string, string>>({});
  const [payload, setPayload] = useState<Record<string, string>>({});
  const [err, setErr] = useState<any>(null);
  const send = async (id: string) => {
    setErr(null);
    try {
      const body = payload[id] ? { data: JSON.parse(payload[id]) } : {};
      setResult({ ...result, [id]: await api(`/webhook-connectors/${id}/test-event`, { method: "POST", body }) });
    } catch (e) { setErr(e); }
  };
  return (
    <>
      <PageHeader title="Webhook endpoints" description="Inbound events are verified (HMAC-SHA256 signature, timestamp tolerance), de-duplicated by event ID, and processed through the same mapping, validation and idempotency pipeline as batch jobs." />
      <ErrorBox error={err} />
      {error ? <ErrorBox error={error} onRetry={reload} /> : loading ? <Spinner /> : data!.length === 0 ? (
        <Card><Empty title="No webhook sources" description="Create a connector of type “Inbound webhook” with an HMAC secret credential." action={<Link href="/connectors/new"><Button>Add webhook connector</Button></Link>} /></Card>
      ) : data!.map((w) => (
        <Card key={w.id} className="mb-4" title={<span className="flex items-center gap-2">{w.name} <DemoBadge show={w.is_demo} /> {!w.is_active && <Badge>disabled</Badge>}</span>}
          actions={<div className="flex gap-2">
            {can("webhooks.test") && <Button size="sm" variant="secondary" onClick={() => send(w.id)}>Send signed test event</Button>}
            {can("webhooks.write") && <ConfirmButton size="sm" variant="destructive" title="Rotate signing secret?" confirmLabel="Rotate"
              message="Senders using the old secret will be rejected immediately. The new secret is shown once."
              onConfirm={async () => { const r = await api(`/webhook-connectors/${w.id}/rotate-secret`, { method: "POST" }); setSecret({ ...secret, [w.id]: r.secret }); reload(); }}>Rotate secret</ConfirmButton>}
          </div>}>
          <dl className="grid gap-x-6 gap-y-2 text-sm md:grid-cols-2">
            <div><dt className="text-slate-500">Endpoint (POST)</dt><dd className="mono break-all text-xs">{w.endpoint}</dd></div>
            <div><dt className="text-slate-500">Signature</dt><dd className="mono text-xs">{w.signature_header}: {w.signature_format}</dd></div>
            <div><dt className="text-slate-500">Secret</dt><dd className="mono text-xs">{w.secret_fingerprint ? `fingerprint ${w.secret_fingerprint}` : "not configured"}</dd></div>
            <div><dt className="text-slate-500">Mapping</dt><dd>{w.mapping ? <Link className="text-brand-600 hover:underline" href={`/mappings/${w.mapping.id}`}>{w.mapping.name} v{w.mapping.version}</Link> : <span className="text-amber-700">No mapping: events are stored but not processed</span>}</dd></div>
            <div><dt className="text-slate-500">Entity / ID field</dt><dd className="mono text-xs">{w.config.entity} / {w.config.id_field}</dd></div>
            <div><dt className="text-slate-500">Timestamp tolerance</dt><dd>{w.config.tolerance_seconds}s</dd></div>
          </dl>
          {secret[w.id] && <div className="mt-3"><Notice tone="amber">New secret (copy now, it will not be shown again): <span className="mono select-all">{secret[w.id]}</span></Notice></div>}
          {can("webhooks.test") && (
            <details className="mt-3 text-sm"><summary className="cursor-pointer text-slate-600">Customize test payload</summary>
              <Field label="Record data (JSON)" hint="Leave empty for the default sample customer" id={`p-${w.id}`}><Textarea id={`p-${w.id}`} rows={4} className="mono text-xs" value={payload[w.id] || ""} onChange={(e) => setPayload({ ...payload, [w.id]: e.target.value })} placeholder='{"id": "1001", "name": "Test", "email": "t@example.com", "country": "us"}' /></Field>
            </details>
          )}
          {result[w.id] && <div className="mt-3"><Notice tone={result[w.id].status !== "accepted" ? "amber" : "green"}>Ingestion result: <span className="mono">{JSON.stringify(result[w.id])}</span></Notice></div>}
          <h3 className="mb-2 mt-4 text-sm font-semibold">Received events</h3>
          <Events id={w.id} />
        </Card>
      ))}
    </>
  );
}
