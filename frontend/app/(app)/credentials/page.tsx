"use client";

import { useState } from "react";
import { Badge, Button, Card, ConfirmButton, Dialog, Empty, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner, Table, Td, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

type FieldDef = { k: string; label: string; secret?: boolean; optional?: boolean; options?: string[]; def?: string };
const KINDS: Record<string, { label: string; fields: FieldDef[] }> = {
  api_key: { label: "API key", fields: [{ k: "api_key", label: "API key", secret: true }, { k: "header_name", label: "Header name", def: "X-API-Key" }, { k: "prefix", label: "Value prefix (e.g. 'Bearer ')", optional: true }, { k: "placement", label: "Placement", options: ["header", "query"], def: "header" }, { k: "query_param", label: "Query parameter (if placement=query)", optional: true }] },
  oauth2_client_credentials: { label: "OAuth2 client credentials", fields: [{ k: "token_url", label: "Token URL" }, { k: "client_id", label: "Client ID" }, { k: "client_secret", label: "Client secret", secret: true }, { k: "scope", label: "Scope", optional: true }, { k: "audience", label: "Audience", optional: true }, { k: "auth_method", label: "Client auth method", options: ["client_secret_post", "client_secret_basic"], def: "client_secret_post" }] },
  oauth2_refresh_token: { label: "OAuth2 refresh token", fields: [{ k: "token_url", label: "Token URL" }, { k: "client_id", label: "Client ID" }, { k: "client_secret", label: "Client secret", secret: true, optional: true }, { k: "refresh_token", label: "Refresh token", secret: true }, { k: "scope", label: "Scope", optional: true }] },
  basic: { label: "Basic auth", fields: [{ k: "username", label: "Username" }, { k: "password", label: "Password", secret: true }] },
  hmac_secret: { label: "Webhook HMAC secret", fields: [{ k: "secret", label: "Shared secret (min 16 chars)", secret: true }] },
};

function SecretFields({ kind, value, onChange }: { kind: string; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {KINDS[kind].fields.map((f) => (
        <Field key={f.k} label={`${f.label}${f.optional ? "" : " *"}`} id={`s-${f.k}`}>
          {f.options ? (
            <Select id={`s-${f.k}`} value={value[f.k] ?? f.def} onChange={(e) => onChange({ ...value, [f.k]: e.target.value })}>{f.options.map((o) => <option key={o}>{o}</option>)}</Select>
          ) : (
            <Input id={`s-${f.k}`} type={f.secret ? "password" : "text"} autoComplete="off" value={value[f.k] ?? ""} placeholder={f.def} onChange={(e) => onChange({ ...value, [f.k]: e.target.value })} />
          )}
        </Field>
      ))}
    </div>
  );
}

function clean(kind: string, v: Record<string, string>) {
  const out: Record<string, string> = {};
  for (const f of KINDS[kind].fields) { const x = v[f.k] ?? f.def; if (x !== undefined && x !== "") out[f.k] = x; }
  return out;
}

export default function CredentialsPage() {
  const { can } = useSession();
  const { data, error, loading, reload } = useApi<any[]>("/credentials");
  const [open, setOpen] = useState(false);
  const [rotating, setRotating] = useState<any>(null);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("api_key");
  const [secret, setSecret] = useState<Record<string, string>>({});
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const write = can("credentials.write");
  const reset = () => { setName(""); setSecret({}); setErr(null); };
  const submit = async () => {
    setBusy(true); setErr(null);
    try {
      if (rotating) await api(`/credentials/${rotating.id}/rotate`, { method: "POST", body: { secret: clean(rotating.kind, secret) } });
      else await api("/credentials", { method: "POST", body: { name, kind, secret: clean(kind, secret) } });
      setOpen(false); setRotating(null); reset(); reload();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <>
      <PageHeader title="Credential vault" description="Secrets are encrypted at rest (tenant-bound authenticated encryption) and are write-only: after saving, only a fingerprint and non-secret metadata are ever shown."
        actions={write && <Button onClick={() => { reset(); setRotating(null); setOpen(true); }}>Add credential</Button>} />
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading ? <Spinner /> : data!.length === 0 ? <Empty title="No credentials stored" /> : (
          <Table>
            <thead><tr><Th>Name</Th><Th>Kind</Th><Th>Fingerprint</Th><Th>Metadata</Th><Th>Key ID</Th><Th>Rotated</Th><Th>Created</Th><Th /></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {data!.map((c) => (
                <tr key={c.id}>
                  <Td className="font-medium">{c.name}</Td>
                  <Td><Badge>{KINDS[c.kind]?.label || c.kind}</Badge></Td>
                  <Td className="mono text-xs">{c.fingerprint}</Td>
                  <Td className="mono max-w-xs truncate text-xs">{Object.entries(c.public_metadata || {}).map(([k, v]) => `${k}=${v}`).join(" · ") || "—"}</Td>
                  <Td className="mono text-xs">{c.key_id}</Td>
                  <Td className="text-xs">{c.rotated_at ? fmtDate(c.rotated_at) : "never"}</Td>
                  <Td className="text-xs">{fmtDate(c.created_at)}</Td>
                  <Td>{write && <div className="flex gap-2">
                    <Button size="sm" variant="secondary" onClick={() => { reset(); setRotating(c); setOpen(true); }}>Rotate</Button>
                    <ConfirmButton size="sm" variant="destructive" title={`Delete ${c.name}?`} confirmLabel="Delete" message="Credentials in use by a connector cannot be deleted."
                      onConfirm={async () => { await api(`/credentials/${c.id}`, { method: "DELETE" }); reload(); }}>Delete</ConfirmButton>
                  </div>}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={open} onClose={() => { setOpen(false); setRotating(null); }} title={rotating ? `Rotate ${rotating.name}` : "Add credential"} wide
        footer={<><Button variant="secondary" onClick={() => { setOpen(false); setRotating(null); }}>Cancel</Button><Button loading={busy} onClick={submit} disabled={!rotating && name.length < 2}>{rotating ? "Rotate secret" : "Save credential"}</Button></>}>
        <div className="space-y-3">
          {!rotating && (
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="Name *" id="cn"><Input id="cn" value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <Field label="Kind" id="ck"><Select id="ck" value={kind} onChange={(e) => { setKind(e.target.value); setSecret({}); }}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</Select></Field>
            </div>
          )}
          <SecretFields kind={rotating ? rotating.kind : kind} value={secret} onChange={setSecret} />
          <Notice>Secret values are sent once over TLS, encrypted server-side and never returned by the API.{rotating && " Rotation replaces all values; connectors pick up the new secret on their next run."}</Notice>
          <ErrorBox error={err} />
        </div>
      </Dialog>
    </>
  );
}
