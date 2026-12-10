"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { SchemaForm } from "@/components/schema-form";
import { Badge, Button, Card, ConfirmButton, DemoBadge, Empty, ErrorBox, Field, Input, JsonView, Notice, PageHeader, Select, Spinner, Stat, StatusBadge, Table, Tabs, Td, Th } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { fmtDate, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function targetEntities(c: any): string[] {
  if (c.config?.entity) return [c.config.entity];
  if (Array.isArray(c.config?.entities)) return c.config.entities.map((e: any) => e.name);
  return [];
}

export default function ConnectorDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const { data: c, error, loading, reload } = useApi<any>(`/connectors/${id}`);
  const creds = useApi<any[]>(can("credentials.read") ? "/credentials" : null);
  const [tab, setTab] = useState("overview");
  const [test, setTest] = useState<any>(null);
  const [actErr, setActErr] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [cfg, setCfg] = useState<Record<string, any>>({});
  const [name, setName] = useState("");
  const [credId, setCredId] = useState("");
  const [saved, setSaved] = useState(false);
  const [entities, setEntities] = useState<any[] | null>(null);
  const [entity, setEntity] = useState("");
  const [rows, setRows] = useState<any[] | null>(null);

  useEffect(() => { if (c) { setCfg(c.config); setName(c.name); setCredId(c.credential_id || ""); } }, [c]);

  const run = async (label: string, fn: () => Promise<void>) => { setBusy(label); setActErr(null); try { await fn(); } catch (e) { setActErr(e); } finally { setBusy(""); } };
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const isSource = c.role === "source";
  const tabs = [{ id: "overview", label: "Overview" }, { id: "config", label: "Configuration" }, { id: "data", label: isSource ? "Entities & sample" : "Target records" }];
  const canWrite = can("connectors.write");
  return (
    <>
      <PageHeader title={c.name} badge={<><StatusBadge status={c.is_active ? c.health_status : "disabled"} /> <DemoBadge show={c.is_demo} /></>}
        description={`${c.display_type} · ${c.role} · created ${fmtDate(c.created_at)}`}
        actions={<div className="flex gap-2">
          <Link className="self-center text-sm text-brand-600 hover:underline" href="/connectors">← Connectors</Link>
          {can("connectors.test") && <Button variant="secondary" loading={busy === "test"} onClick={() => run("test", async () => { setTest(await api(`/connectors/${id}/test`, { method: "POST" })); reload(); })}>Test connection</Button>}
          {canWrite && <ConfirmButton variant={c.is_active ? "destructive" : "default"} title={c.is_active ? "Disable connector?" : "Enable connector?"} confirmLabel={c.is_active ? "Disable" : "Enable"}
            message={c.is_active ? "Jobs using this connector will fail to start until it is re-enabled." : "The connector becomes available for jobs again."}
            onConfirm={async () => { await api(`/connectors/${id}`, { method: "PATCH", body: { is_active: !c.is_active } }); reload(); }}>{c.is_active ? "Disable" : "Enable"}</ConfirmButton>}
        </div>} />
      <ErrorBox error={actErr} />
      {test && (
        <div className="mb-4"><Notice tone={test.status === "healthy" ? "green" : "amber"}><strong>{test.status}</strong>: {test.message}{test.latency_ms != null && ` (${Math.round(test.latency_ms)} ms)`}</Notice></div>
      )}
      <Tabs tabs={tabs} active={tab} onChange={setTab} />
      {tab === "overview" && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Health" value={<StatusBadge status={c.health_status} />} hint={c.health_message || undefined} />
            <Stat label="Latency" value={c.health_latency_ms != null ? `${c.health_latency_ms} ms` : "—"} hint={`checked ${fmtRelative(c.last_health_at)}`} />
            <Stat label="Last successful sync" value={fmtRelative(c.last_successful_sync)} />
            <Stat label="Last failed sync" value={fmtRelative(c.last_failed_sync)} />
          </div>
          <Card className="mt-4" title="Details">
            <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm md:grid-cols-2">
              <div><dt className="text-slate-500">Type</dt><dd className="mono">{c.connector_type}</dd></div>
              <div><dt className="text-slate-500">Capabilities</dt><dd className="flex flex-wrap gap-1">{c.capabilities.map((x: string) => <Badge key={x}>{x}</Badge>)}</dd></div>
              <div><dt className="text-slate-500">Credential</dt><dd>{c.credential_name ? <Link className="text-brand-600 hover:underline" href="/credentials">{c.credential_name}</Link> : "None"} <span className="text-xs text-slate-400">(secret stored encrypted; never shown)</span></dd></div>
              <div><dt className="text-slate-500">Used by mappings</dt><dd>{c.mapping_count} <Link className="text-xs text-brand-600 hover:underline" href="/mappings">view</Link></dd></div>
              <div><dt className="text-slate-500">Max concurrent jobs</dt><dd>{c.max_concurrent_jobs}</dd></div>
              <div><dt className="text-slate-500">Updated</dt><dd>{fmtDate(c.updated_at)}</dd></div>
            </dl>
          </Card>
        </>
      )}
      {tab === "config" && (
        <Card title="Configuration" description="Non-secret settings only. Changing configuration resets health to 'unknown' until the next test.">
          {!canWrite ? <JsonView value={c.config} /> : (
            <div className="space-y-4">
              <Field label="Name" id="nm"><Input id="nm" value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <SchemaForm schema={c.config_schema} value={cfg} onChange={(v) => { setCfg(v); setSaved(false); }} hidden={c.connector_type === "csv_file" ? ["file_key"] : []} />
              {can("credentials.read") && (
                <Field label="Credential" id="cr">
                  <Select id="cr" value={credId} onChange={(e) => setCredId(e.target.value)}>
                    <option value="">None</option>
                    {(creds.data || []).map((x) => <option key={x.id} value={x.id}>{x.name} ({x.kind})</option>)}
                  </Select>
                </Field>
              )}
              {saved && <Notice tone="green">Saved. Run “Test connection” to verify.</Notice>}
              <Button loading={busy === "save"} onClick={() => run("save", async () => {
                await api(`/connectors/${id}`, { method: "PATCH", body: { name, config: cfg, ...(credId ? { credential_id: credId } : { clear_credential: !!c.credential_id }) } });
                setSaved(true); reload();
              })}>Save configuration</Button>
            </div>
          )}
        </Card>
      )}
      {tab === "data" && isSource && (
        <Card title="Discover entities" description="Reads schema information and a bounded sample. Sensitive-looking values are redacted.">
          <div className="flex items-end gap-2">
            <Button variant="secondary" loading={busy === "disc"} onClick={() => run("disc", async () => { const e = await api<any[]>(`/connectors/${id}/entities`); setEntities(e); setEntity(e[0]?.name || ""); })}>Discover</Button>
            {entities && entities.length > 0 && (
              <>
                <div className="w-56"><Field label="Entity" id="en"><Select id="en" value={entity} onChange={(e) => setEntity(e.target.value)}>{entities.map((e) => <option key={e.name}>{e.name}</option>)}</Select></Field></div>
                <Button variant="secondary" loading={busy === "sample"} onClick={() => run("sample", async () => setRows(await api(`/connectors/${id}/sample${qs({ entity, limit: 10 })}`)))}>Load sample</Button>
              </>
            )}
          </div>
          {entities?.filter((e) => e.name === entity).map((e) => (
            <div key={e.name} className="mt-4">
              <p className="mb-2 text-sm text-slate-600">{e.description} {e.supports_incremental && <Badge tone="green">incremental</Badge>}</p>
              <Table><thead><tr><Th>Field</Th><Th>Type</Th><Th>Sample</Th></tr></thead>
                <tbody className="divide-y divide-slate-100">{e.fields.map((f: any) => <tr key={f.path}><Td className="mono">{f.path}</Td><Td>{f.type}</Td><Td className="mono text-xs">{JSON.stringify(f.sample)}</Td></tr>)}</tbody>
              </Table>
            </div>
          ))}
          {rows && (rows.length === 0 ? <Empty title="No records" /> : (
            <div className="mt-4 space-y-2">{rows.map((r) => (
              <details key={r.source_ref} className="rounded border border-slate-200 p-2 text-sm">
                <summary className="cursor-pointer"><span className="mono">{r.external_id || "(no id)"}</span> <span className="text-xs text-slate-400">{r.source_ref}</span> {r.parse_error && <Badge tone="red">malformed</Badge>}</summary>
                <JsonView value={r.data} className="mt-2 max-h-60" />
              </details>
            ))}</div>
          ))}
        </Card>
      )}
      {tab === "data" && !isSource && (
        <Card title="Records in target" description="Live read of what the target system currently stores.">
          <div className="flex items-end gap-2">
            <div className="w-56"><Field label="Entity" id="te"><Select id="te" value={entity || targetEntities(c)[0] || ""} onChange={(e) => setEntity(e.target.value)}>{targetEntities(c).map((x) => <option key={x}>{x}</option>)}</Select></Field></div>
            <Button variant="secondary" loading={busy === "tr"} onClick={() => run("tr", async () => setRows(await api(`/connectors/${id}/target-records${qs({ entity: entity || targetEntities(c)[0], limit: 500 })}`)))}>Load records</Button>
          </div>
          {rows && (rows.length === 0 ? <Empty title="Target is empty" /> : (
            <>
              <p className="my-2 text-sm text-slate-500">{rows.length} record(s)</p>
              <Table><thead><tr><Th>Key</Th><Th>Updated</Th><Th>Data</Th></tr></thead>
                <tbody className="divide-y divide-slate-100">{rows.map((r) => <tr key={r.key}><Td className="mono">{r.key}</Td><Td className="whitespace-nowrap text-xs">{fmtDate(r.updated_at)}</Td><Td className="mono max-w-xl truncate text-xs" >{JSON.stringify(r.data)}</Td></tr>)}</tbody>
              </Table>
            </>
          ))}
        </Card>
      )}
    </>
  );
}
