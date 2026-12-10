"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { SchemaForm } from "@/components/schema-form";
import { Badge, Button, Card, DemoBadge, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function NewConnector() {
  const router = useRouter();
  const types = useApi<any[]>("/connector-types");
  const creds = useApi<any[]>("/credentials");
  const [type, setType] = useState<any>(null);
  const [name, setName] = useState("");
  const [config, setConfig] = useState<Record<string, any>>({});
  const [credId, setCredId] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [upload, setUpload] = useState<any>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const choose = (t: any) => {
    setType(t); setErr(null); setUpload(null); setCredId("");
    const defaults: Record<string, any> = {};
    for (const [k, p] of Object.entries<any>(t.config_schema.properties || {})) if (p.default !== undefined && p.default !== null) defaults[k] = p.default;
    setConfig(defaults);
  };
  const doUpload = async (f: File) => {
    setErr(null); setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", f);
      const r = await api("/files", { method: "POST", form: fd });
      setUpload(r);
      setConfig((c) => ({ ...c, file_key: r.storage_key, file_name: r.filename, delimiter: r.sniff?.delimiter || c.delimiter, id_column: c.id_column || r.sniff?.header?.[0] }));
      if (!name) setName(r.filename.replace(/\.[^.]+$/, ""));
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const save = async () => {
    setErr(null); setBusy(true);
    try {
      const c = await api("/connectors", { method: "POST", body: { name, connector_type: type.type, config, credential_id: credId || null } });
      router.push(`/connectors/${c.id}`);
    } catch (e) { setErr(e); setBusy(false); }
  };
  if (types.loading) return <Spinner />;
  const usableCreds = (creds.data || []).filter((c) => type?.auth_types.includes(c.kind));
  const needsCred = type && !type.auth_types.includes("none");
  return (
    <>
      <PageHeader title="Add connector" actions={<Link className="text-sm text-brand-600 hover:underline" href="/connectors">← Connectors</Link>} />
      <ErrorBox error={types.error} />
      <Card title="1. Connector type">
        <div className="grid gap-3 md:grid-cols-3">
          {(types.data || []).map((t) => (
            <button key={t.type} type="button" onClick={() => choose(t)}
              className={`rounded-lg border p-3 text-left transition hover:border-brand-500 ${type?.type === t.type ? "border-brand-600 ring-2 ring-brand-100" : "border-slate-200"}`}>
              <div className="flex items-center gap-2 font-medium">{t.display_name} <DemoBadge show={t.is_demo} /></div>
              <div className="mt-1 text-xs text-slate-500">{t.description}</div>
              <div className="mt-2 flex flex-wrap gap-1"><Badge tone={t.kind === "source" ? "blue" : "violet"}>{t.kind}</Badge>{t.capabilities.slice(0, 4).map((c: string) => <Badge key={c}>{c}</Badge>)}</div>
            </button>
          ))}
        </div>
      </Card>
      {type && (
        <Card className="mt-4" title="2. Configuration" description="Validated server-side. Outbound URLs are checked against the network security policy (private/internal addresses are blocked except the explicit local demo allow-list).">
          <div className="space-y-4">
            <Field label="Name *" id="cn"><Input id="cn" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Customer export (Q3)" /></Field>
            {type.type === "csv_file" && (
              <div className="rounded-md border border-dashed border-slate-300 p-4">
                <p className="mb-2 text-sm font-medium">Upload CSV file (.csv, .tsv, .txt)</p>
                <input ref={fileRef} type="file" accept=".csv,.tsv,.txt" aria-label="CSV file" onChange={(e) => e.target.files?.[0] && doUpload(e.target.files[0])} disabled={busy} className="text-sm" />
                {upload && (
                  <div className="mt-3 text-sm">
                    <p>Stored <span className="mono">{upload.filename}</span> ({upload.size_bytes} bytes, sha256 <span className="mono">{upload.sha256.slice(0, 12)}…</span>)</p>
                    {upload.sniff?.header && <p className="mt-1 text-xs text-slate-500">Detected columns: {upload.sniff.header.join(", ")}</p>}
                  </div>
                )}
              </div>
            )}
            <SchemaForm schema={type.config_schema} value={config} onChange={setConfig} hidden={type.type === "csv_file" ? ["file_key", "file_name"] : []} />
            {type.type === "csv_file" && upload?.sniff?.header && (
              <Field label="ID column *" hint="Column holding the stable external identifier" id="idc">
                <Select id="idc" value={config.id_column || ""} onChange={(e) => setConfig({ ...config, id_column: e.target.value })}>{upload.sniff.header.map((h: string) => <option key={h}>{h}</option>)}</Select>
              </Field>
            )}
            {needsCred || type.auth_types.length > 1 ? (
              <Field label={`Credential${needsCred ? " *" : ""}`} hint={`Accepted kinds: ${type.auth_types.filter((a: string) => a !== "none").join(", ")}`} id="cc">
                <Select id="cc" value={credId} onChange={(e) => setCredId(e.target.value)}>
                  <option value="">{needsCred ? "Select…" : "None"}</option>
                  {usableCreds.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.kind}, …{c.fingerprint?.slice(-6)})</option>)}
                </Select>
              </Field>
            ) : null}
            {needsCred && usableCreds.length === 0 && <Notice tone="amber">No compatible credential yet. <Link className="underline" href="/credentials">Create one in the credential vault</Link>, then return here.</Notice>}
            <ErrorBox error={err} />
            <div className="flex gap-2"><Button onClick={save} loading={busy} disabled={!name || (type.type === "csv_file" && !config.file_key) || (needsCred && !credId)}>Create connector</Button></div>
          </div>
        </Card>
      )}
    </>
  );
}
