"use client";

import { useState } from "react";
import { Badge, Button, Card, Dialog, Empty, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner, Table, Td, Textarea, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const TYPES = ["string", "integer", "number", "decimal", "boolean", "date", "datetime", "object", "array", "any"];
const RULES = ["not_blank", "email", "phone", "country_code", "currency_code", "min_length", "max_length", "min", "max", "one_of", "pattern"];
const NEEDS_VALUE = new Set(["min_length", "max_length", "min", "max", "one_of", "pattern"]);

function ruleText(r: any) { return r.value === undefined || r.value === null ? r.kind : `${r.kind}=${Array.isArray(r.value) ? r.value.join("|") : r.value}`; }

export default function EntitiesPage() {
  const { can } = useSession();
  const { data, error, loading, reload } = useApi<any[]>("/entities");
  const [open, setOpen] = useState(false);
  const [ed, setEd] = useState<any>({ name: "", description: "", key_field: "", fields: [] });
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState<string | null>(null);
  const groups = (data || []).reduce((acc: Record<string, any[]>, e) => { (acc[e.name] ||= []).push(e); return acc; }, {});
  const edit = (e?: any) => { setErr(null); setEd(e ? { name: e.name, description: e.description, key_field: e.key_field, fields: structuredClone(e.fields) } : { name: "", description: "", key_field: "external_id", fields: [{ name: "external_id", type: "string", required: true, rules: [{ kind: "not_blank" }] }] }); setOpen(true); };
  const setF = (i: number, p: any) => setEd({ ...ed, fields: ed.fields.map((f: any, j: number) => (j === i ? { ...f, ...p } : f)) });
  const save = async () => {
    setBusy(true); setErr(null);
    try { await api("/entities", { method: "POST", body: ed }); setOpen(false); reload(); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const current = sel ? (groups[sel] || [])[0] : null;
  return (
    <>
      <PageHeader title="Canonical entities" description="Target-independent record definitions with field-level validation rules. Every record is validated against its entity before any write. Each save creates a new immutable version."
        actions={can("entities.write") && <Button onClick={() => edit()}>New entity</Button>} />
      {error ? <ErrorBox error={error} onRetry={reload} /> : loading ? <Spinner /> : Object.keys(groups).length === 0 ? <Card><Empty title="No entity definitions" /></Card> : (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card className="p-0">
            <ul className="divide-y divide-slate-100">
              {Object.entries(groups).map(([name, vs]) => (
                <li key={name}><button onClick={() => setSel(name)} className={`w-full px-4 py-3 text-left hover:bg-slate-50 ${sel === name ? "bg-brand-50" : ""}`}>
                  <div className="font-medium">{name} <Badge tone="blue">v{vs[0].version}</Badge></div>
                  <div className="text-xs text-slate-500">{vs[0].fields.length} fields · key {vs[0].key_field} · {vs.length} version(s)</div>
                </button></li>
              ))}
            </ul>
          </Card>
          <div className="lg:col-span-2">
            {!current ? <Card><Empty title="Select an entity" /></Card> : (
              <Card title={`${current.name} v${current.version}`} description={current.description || undefined}
                actions={can("entities.write") && <Button size="sm" variant="secondary" onClick={() => edit(current)}>New version</Button>}>
                <Table>
                  <thead><tr><Th>Field</Th><Th>Type</Th><Th>Required</Th><Th>Rules</Th></tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {current.fields.map((f: any) => <tr key={f.name}><Td className="mono">{f.name}{f.name === current.key_field && <Badge tone="violet" className="ml-1">key</Badge>}</Td><Td>{f.type}</Td><Td>{f.required ? "yes" : ""}</Td><Td className="mono text-xs">{(f.rules || []).map(ruleText).join(", ")}</Td></tr>)}
                  </tbody>
                </Table>
                <p className="mt-3 text-xs text-slate-500">Versions: {groups[current.name].map((v: any) => `v${v.version} (${fmtDate(v.created_at)})`).join(" · ")}</p>
              </Card>
            )}
          </div>
        </div>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title={ed.name ? `Entity: ${ed.name}` : "New entity"} wide
        footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button><Button loading={busy} onClick={save}>Save version</Button></>}>
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Name *" hint="lowercase, e.g. customer" id="en"><Input id="en" value={ed.name} onChange={(e) => setEd({ ...ed, name: e.target.value })} /></Field>
            <Field label="Key field *" id="ek"><Select id="ek" value={ed.key_field} onChange={(e) => setEd({ ...ed, key_field: e.target.value })}>{ed.fields.map((f: any) => <option key={f.name}>{f.name}</option>)}</Select></Field>
            <Field label="Description" id="edsc"><Input id="edsc" value={ed.description} onChange={(e) => setEd({ ...ed, description: e.target.value })} /></Field>
          </div>
          {ed.fields.map((f: any, i: number) => (
            <div key={i} className="rounded border border-slate-200 p-2">
              <div className="grid gap-2 md:grid-cols-12">
                <div className="md:col-span-4"><Input aria-label="Field name" value={f.name} placeholder="field (dotted path ok)" onChange={(e) => setF(i, { name: e.target.value })} /></div>
                <div className="md:col-span-3"><Select aria-label="Type" value={f.type} onChange={(e) => setF(i, { type: e.target.value })}>{TYPES.map((t) => <option key={t}>{t}</option>)}</Select></div>
                <label className="flex items-center gap-1 text-sm md:col-span-2"><input type="checkbox" checked={!!f.required} onChange={(e) => setF(i, { required: e.target.checked })} /> required</label>
                <button className="text-right text-sm text-red-600 hover:underline md:col-span-3" onClick={() => setEd({ ...ed, fields: ed.fields.filter((_: any, j: number) => j !== i) })}>remove</button>
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-1 text-xs">
                {(f.rules || []).map((r: any, k: number) => (
                  <span key={k} className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5">
                    <span className="mono">{r.kind}</span>
                    {NEEDS_VALUE.has(r.kind) && <input aria-label={`${r.kind} value`} className="w-28 rounded border border-slate-300 px-1" value={Array.isArray(r.value) ? r.value.join("|") : r.value ?? ""}
                      placeholder={r.kind === "one_of" ? "a|b|c" : ""} onChange={(e) => {
                        const raw = e.target.value;
                        const value = r.kind === "one_of" ? raw.split("|") : ["min", "max", "min_length", "max_length"].includes(r.kind) ? (raw === "" ? null : Number(raw)) : raw;
                        setF(i, { rules: f.rules.map((x: any, j: number) => (j === k ? { ...x, value } : x)) });
                      }} />}
                    <button aria-label="Remove rule" className="text-red-600" onClick={() => setF(i, { rules: f.rules.filter((_: any, j: number) => j !== k) })}>×</button>
                  </span>
                ))}
                <Select aria-label="Add rule" className="h-7 w-36 text-xs" value="" onChange={(e) => e.target.value && setF(i, { rules: [...(f.rules || []), { kind: e.target.value }] })}>
                  <option value="">+ rule…</option>{RULES.map((r) => <option key={r}>{r}</option>)}
                </Select>
              </div>
            </div>
          ))}
          <Button variant="secondary" size="sm" onClick={() => setEd({ ...ed, fields: [...ed.fields, { name: "", type: "string", required: false, rules: [] }] })}>Add field</Button>
          <Field label="Or edit as JSON" id="ej"><Textarea id="ej" rows={4} className="mono text-xs" value={JSON.stringify(ed.fields)} onChange={(e) => { try { setEd({ ...ed, fields: JSON.parse(e.target.value) }); } catch { /* keep typing */ } }} /></Field>
          <Notice>Mappings that reference an older version keep using it until they are pointed at the new one.</Notice>
          <ErrorBox error={err} />
        </div>
      </Dialog>
    </>
  );
}
