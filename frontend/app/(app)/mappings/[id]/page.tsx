"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { NewJobDialog } from "@/components/new-job-dialog";
import { SchemaForm } from "@/components/schema-form";
import { TraceTable } from "@/components/trace-table";
import { Badge, Button, Card, ErrorBox, Field, Input, JsonView, Notice, PageHeader, Select, Spinner, StatusBadge, Tabs, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const TYPES = ["string", "integer", "number", "decimal", "boolean", "date", "datetime", "object", "array", "any"];
const POLICIES = ["manual", "source_wins", "target_wins", "newest_wins"];

function skeleton(mp: any) {
  const ed = mp.entity_definition;
  return {
    source_entity: mp.source_entity, target_entity: mp.target_entity, key_field: ed?.key_field || "external_id", id_source: "id",
    updated_at_source: null, drop_unmapped: true,
    fields: ed ? ed.fields.map((f: any) => ({ target: f.name, source: f.name === ed.key_field ? "id" : null, type: f.type, required: f.required, transforms: [] }))
      : [{ target: "external_id", source: "id", type: "string", required: true, transforms: [] }],
  };
}

function parseDefault(s: string) { if (s === "") return null; try { return JSON.parse(s); } catch { return s; } }

export default function MappingEditor() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const { data: mp, error, loading, reload } = useApi<any>(`/mappings/${id}`);
  const ops = useApi<any[]>("/transformations");
  const [spec, setSpec] = useState<any>(null);
  const [dirty, setDirty] = useState(false);
  const [srcFields, setSrcFields] = useState<any[]>([]);
  const [preview, setPreview] = useState<any>(null);
  const [validation, setValidation] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [notes, setNotes] = useState("");
  const [tab, setTab] = useState("fields");
  const [rawText, setRawText] = useState("");
  const [rawErr, setRawErr] = useState("");
  const [openStep, setOpenStep] = useState<string | null>(null);
  const [jobOpen, setJobOpen] = useState(false);
  const [settings, setSettings] = useState<any>(null);
  const [saved, setSaved] = useState("");
  const write = can("mappings.write");

  useEffect(() => {
    if (!mp) return;
    if (!spec) setSpec(mp.current_spec || skeleton(mp));
    setSettings({ conflict_policy: mp.conflict_policy, field_policies: mp.field_policies || {}, is_active: mp.is_active, name: mp.name, description: mp.description });
  }, [mp]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (mp) api(`/mappings/${id}/source-fields`).then((r) => setSrcFields(r.fields)).catch(() => setSrcFields([])); }, [mp?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const opMap = useMemo(() => Object.fromEntries((ops.data || []).map((o) => [o.name, o])), [ops.data]);

  if (loading || !spec || !settings) return error ? <ErrorBox error={error} onRetry={reload} /> : <Spinner />;
  const upd = (s: any) => { setSpec(s); setDirty(true); setSaved(""); };
  const setField = (i: number, patch: any) => upd({ ...spec, fields: spec.fields.map((f: any, j: number) => (j === i ? { ...f, ...patch } : f)) });
  const run = async (label: string, fn: () => Promise<void>) => { setBusy(label); setErr(null); try { await fn(); } catch (e) { setErr(e); } finally { setBusy(""); } };
  const clean = (s: any) => ({ ...s, fields: s.fields.map((f: any) => { const o = { ...f }; if (!o.source) delete o.source; if (!o.sources?.length) delete o.sources; if (o.default === undefined) delete o.default; return o; }) });
  const targets: string[] = mp.entity_definition?.fields.map((f: any) => f.name) || [];

  return (
    <>
      <PageHeader title={mp.name} badge={<>{mp.current_version ? <Badge tone="blue">v{mp.current_version}</Badge> : <Badge tone="amber">no saved version</Badge>}{dirty && <Badge tone="amber">unsaved changes</Badge>}</>}
        description={`${mp.source_connector_name}/${mp.source_entity} → ${mp.target_connector_name}/${mp.target_entity}${mp.entity_definition ? ` · validated against ${mp.entity_definition.name} v${mp.entity_definition.version}` : ""}`}
        actions={<div className="flex gap-2">
          <Link href={`/mappings/${id}/history`}><Button variant="secondary">History</Button></Link>
          {can("jobs.create") && <Button variant="secondary" disabled={!mp.current_version || dirty} title={dirty ? "Save a version first" : ""} onClick={() => setJobOpen(true)}>Run sync job</Button>}
        </div>} />
      <ErrorBox error={err} />
      <Tabs tabs={[{ id: "fields", label: "Field mapping" }, { id: "json", label: "Spec (JSON)" }, { id: "settings", label: "Conflict policy & settings" }]} active={tab}
        onChange={(t) => { if (t === "json") { setRawText(JSON.stringify(spec, null, 2)); setRawErr(""); } setTab(t); }} />

      {tab === "fields" && (
        <div className="grid gap-4 xl:grid-cols-5">
          <div className="space-y-4 xl:col-span-3">
            <Card title="Record identity">
              <div className="grid gap-3 md:grid-cols-2">
                <Field label="Source ID path *" hint="Identifies the record in the source" id="ids"><Input id="ids" list="srcf" value={spec.id_source} onChange={(e) => upd({ ...spec, id_source: e.target.value })} disabled={!write} /></Field>
                <Field label="Target key field *" hint="Stable business key in the canonical record" id="kf"><Input id="kf" value={spec.key_field} onChange={(e) => upd({ ...spec, key_field: e.target.value })} disabled={!write} /></Field>
                <Field label="Source updated-at path" hint="Enables stale-update protection and 'newest wins'" id="ua"><Input id="ua" list="srcf" value={spec.updated_at_source || ""} onChange={(e) => upd({ ...spec, updated_at_source: e.target.value || null })} disabled={!write} /></Field>
                <label className="flex items-center gap-2 self-end pb-2 text-sm"><input type="checkbox" checked={spec.drop_unmapped} disabled={!write} onChange={(e) => upd({ ...spec, drop_unmapped: e.target.checked })} /> Drop unmapped source fields</label>
              </div>
            </Card>
            <datalist id="srcf">{srcFields.map((f) => <option key={f.path} value={f.path}>{f.sample ?? ""}</option>)}</datalist>
            <datalist id="tgtf">{targets.map((t) => <option key={t} value={t} />)}</datalist>
            {spec.fields.map((f: any, i: number) => (
              <Card key={i} className="p-3">
                <div className="grid gap-2 md:grid-cols-12">
                  <div className="md:col-span-3"><Field label="Target field" id={`t${i}`}><Input id={`t${i}`} list="tgtf" value={f.target} disabled={!write} onChange={(e) => setField(i, { target: e.target.value })} /></Field></div>
                  <div className="md:col-span-4"><Field label={f.sources ? "Source paths (comma-separated)" : "Source path"} id={`s${i}`}>
                    {f.sources ? <Input id={`s${i}`} value={f.sources.join(", ")} disabled={!write} onChange={(e) => setField(i, { sources: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} />
                      : <Input id={`s${i}`} list="srcf" value={f.source || ""} disabled={!write} onChange={(e) => setField(i, { source: e.target.value || null })} placeholder="(constant default)" />}
                  </Field></div>
                  <div className="md:col-span-2"><Field label="Type" id={`ty${i}`}><Select id={`ty${i}`} value={f.type || "any"} disabled={!write} onChange={(e) => setField(i, { type: e.target.value })}>{TYPES.map((t) => <option key={t}>{t}</option>)}</Select></Field></div>
                  <div className="md:col-span-2"><Field label="Default" id={`d${i}`}><Input id={`d${i}`} value={f.default === undefined || f.default === null ? "" : typeof f.default === "string" ? f.default : JSON.stringify(f.default)} disabled={!write} onChange={(e) => setField(i, { default: parseDefault(e.target.value) })} /></Field></div>
                  <label className="flex items-center gap-1 self-end pb-2 text-xs md:col-span-1"><input type="checkbox" checked={!!f.required} disabled={!write} onChange={(e) => setField(i, { required: e.target.checked })} />req.</label>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-1 text-xs">
                  <span className="text-slate-500">Transforms:</span>
                  {f.transforms.map((s: any, k: number) => {
                    const key = `${i}-${k}`;
                    return (
                      <span key={k} className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5">
                        <button className="mono text-brand-700 hover:underline" onClick={() => setOpenStep(openStep === key ? null : key)}>{k + 1}. {s.op}{Object.keys(s.args || {}).length ? "(…)" : ""}</button>
                        {write && <>
                          {k > 0 && <button aria-label="Move earlier" onClick={() => { const t = [...f.transforms]; [t[k - 1], t[k]] = [t[k], t[k - 1]]; setField(i, { transforms: t }); }}>↑</button>}
                          <button aria-label={`Remove ${s.op}`} className="text-red-600" onClick={() => setField(i, { transforms: f.transforms.filter((_: any, j: number) => j !== k) })}>×</button>
                        </>}
                      </span>
                    );
                  })}
                  {write && (
                    <Select aria-label="Add transform" className="h-7 w-44 text-xs" value="" onChange={(e) => { if (e.target.value) { setField(i, { transforms: [...f.transforms, { op: e.target.value, args: {} }] }); setOpenStep(`${i}-${f.transforms.length}`); } }}>
                      <option value="">+ add transform…</option>
                      {(ops.data || []).map((o) => <option key={o.name} value={o.name} title={o.description}>{o.name}</option>)}
                    </Select>
                  )}
                  <span className="ml-auto flex gap-2">
                    {write && <button className="text-brand-600 hover:underline" onClick={() => setField(i, f.sources ? { sources: undefined, source: f.sources[0] || null } : { sources: f.source ? [f.source] : [], source: null })}>{f.sources ? "single source" : "multiple sources"}</button>}
                    {write && <button className="text-red-600 hover:underline" onClick={() => upd({ ...spec, fields: spec.fields.filter((_: any, j: number) => j !== i) })}>remove field</button>}
                  </span>
                </div>
                {f.transforms.map((s: any, k: number) => openStep === `${i}-${k}` && opMap[s.op] && (
                  <div key={k} className="mt-2 rounded border border-slate-200 bg-slate-50 p-2">
                    <p className="mb-2 text-xs text-slate-600"><span className="mono font-medium">{s.op}</span>: {opMap[s.op].description}</p>
                    {Object.keys(opMap[s.op].args_schema.properties || {}).length === 0 ? <p className="text-xs text-slate-400">No arguments.</p> : (
                      <SchemaForm schema={opMap[s.op].args_schema} value={s.args || {}} onChange={(a) => setField(i, { transforms: f.transforms.map((x: any, j: number) => (j === k ? { ...x, args: a } : x)) })} />
                    )}
                  </div>
                ))}
              </Card>
            ))}
            {write && (
              <div className="flex gap-2">
                <Button variant="secondary" onClick={() => upd({ ...spec, fields: [...spec.fields, { target: "", source: "", type: "string", required: false, transforms: [] }] })}>Add field</Button>
                {targets.filter((t) => !spec.fields.some((f: any) => f.target === t)).length > 0 && (
                  <Button variant="ghost" onClick={() => upd({ ...spec, fields: [...spec.fields, ...targets.filter((t) => !spec.fields.some((f: any) => f.target === t)).map((t) => ({ target: t, source: t, type: "any", required: false, transforms: [] }))] })}>Add missing entity fields</Button>
                )}
              </div>
            )}
          </div>
          <div className="space-y-4 xl:col-span-2">
            <Card title="Validate, preview & save">
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" loading={busy === "val"} onClick={() => run("val", async () => setValidation(await api(`/mappings/${id}/validate`, { method: "POST", body: { spec: clean(spec) } })))}>Validate</Button>
                <Button variant="secondary" loading={busy === "prev"} onClick={() => run("prev", async () => setPreview(await api(`/mappings/${id}/preview`, { method: "POST", body: { spec: clean(spec), limit: 10 } })))}>Preview on live sample</Button>
              </div>
              {validation && (
                <div className="mt-3">{validation.valid && validation.issues.length === 0 ? <Notice tone="green">Mapping specification is valid.</Notice> : (
                  <ul className="space-y-1 text-sm">{validation.issues.map((x: any, n: number) => <li key={n}><Badge tone={x.severity === "error" ? "red" : "amber"}>{x.severity}</Badge> <span className="mono">{x.path}</span> {x.message}</li>)}</ul>
                )}</div>
              )}
              {write && (
                <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
                  <Field label="Version notes" id="vn"><Textarea id="vn" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="What changed and why" /></Field>
                  {saved && <Notice tone="green">{saved}</Notice>}
                  <Button loading={busy === "save"} disabled={!dirty && !!mp.current_version} onClick={() => run("save", async () => {
                    const v = await api(`/mappings/${id}/versions`, { method: "POST", body: { spec: clean(spec), notes } });
                    setDirty(false); setNotes(""); setSaved(`Saved as version ${v.version}. New jobs use this version.`); reload();
                  })}>Save as new version</Button>
                  <p className="text-xs text-slate-500">Versions are immutable. Running and past jobs keep the version they started with.</p>
                </div>
              )}
            </Card>
            {preview && (
              <Card title={`Preview: ${preview.summary.valid}/${preview.summary.total} valid`} description="Original vs transformed values on real source records. Nothing is written.">
                {preview.spec_issues.length > 0 && <ul className="mb-2 space-y-1 text-xs">{preview.spec_issues.map((x: any, n: number) => <li key={n}><Badge tone={x.severity === "error" ? "red" : "amber"}>{x.severity}</Badge> <span className="mono">{x.path}</span> {x.message}</li>)}</ul>}
                {preview.records.length === 0 && <p className="text-sm text-slate-500">No sample records available.{mp.source_connector_type === "webhook" ? " Webhook mappings preview the most recently received events: send a test event from the Webhooks page first." : ""}</p>}
                <div className="space-y-2">
                  {preview.records.map((r: any, n: number) => (
                    <details key={n} className="rounded border border-slate-200 p-2" open={n === 0}>
                      <summary className="cursor-pointer text-sm"><StatusBadge status={r.status} /> <span className="mono">{r.external_id}</span> <span className="text-xs text-slate-400">{r.source_ref}</span></summary>
                      {r.issues.length > 0 && <ul className="my-2 text-xs text-red-700">{r.issues.map((x: any, k: number) => <li key={k}><span className="mono">{x.path || "record"}</span>: {x.message}</li>)}</ul>}
                      <TraceTable traces={r.traces} />
                      <p className="mt-2 text-xs font-medium text-slate-500">Output</p>
                      <JsonView value={r.output} className="max-h-48" />
                    </details>
                  ))}
                </div>
              </Card>
            )}
          </div>
        </div>
      )}

      {tab === "json" && (
        <Card title="Mapping specification" description="Edit the full declarative spec. Applied to the editor when valid JSON.">
          <Textarea rows={28} className="mono text-xs" value={rawText} disabled={!write} onChange={(e) => {
            setRawText(e.target.value);
            try { const s = JSON.parse(e.target.value); if (!Array.isArray(s.fields)) throw new Error("fields must be a list"); upd(s); setRawErr(""); } catch (x: any) { setRawErr(x.message); }
          }} />
          {rawErr && <p className="mt-1 text-sm text-red-600">{rawErr}</p>}
        </Card>
      )}

      {tab === "settings" && (
        <Card title="Conflict policy & settings" description="Applies when both the source and the target changed a field since the last sync. Field-level rules override the default.">
          <div className="grid gap-3 md:grid-cols-2">
            <Field label="Name" id="mn"><Input id="mn" value={settings.name} disabled={!write} onChange={(e) => setSettings({ ...settings, name: e.target.value })} /></Field>
            <Field label="Description" id="md"><Input id="md" value={settings.description} disabled={!write} onChange={(e) => setSettings({ ...settings, description: e.target.value })} /></Field>
            <Field label="Default policy" id="dp"><Select id="dp" value={settings.conflict_policy} disabled={!write} onChange={(e) => setSettings({ ...settings, conflict_policy: e.target.value })}>{POLICIES.map((p) => <option key={p}>{p}</option>)}</Select></Field>
            <label className="flex items-center gap-2 self-end pb-2 text-sm"><input type="checkbox" checked={settings.is_active} disabled={!write} onChange={(e) => setSettings({ ...settings, is_active: e.target.checked })} /> Active (jobs and webhooks may use this mapping)</label>
          </div>
          <p className="mb-2 mt-4 text-sm font-medium">Per-field policies</p>
          <div className="grid gap-2 md:grid-cols-3">
            {spec.fields.filter((f: any) => f.target && f.target !== spec.key_field).map((f: any) => (
              <Field key={f.target} label={f.target} id={`fp-${f.target}`}>
                <Select id={`fp-${f.target}`} value={settings.field_policies[f.target] || ""} disabled={!write} onChange={(e) => {
                  const fp = { ...settings.field_policies }; if (e.target.value) fp[f.target] = e.target.value; else delete fp[f.target];
                  setSettings({ ...settings, field_policies: fp });
                }}><option value="">(default)</option>{POLICIES.map((p) => <option key={p}>{p}</option>)}</Select>
              </Field>
            ))}
          </div>
          {saved && <div className="mt-3"><Notice tone="green">{saved}</Notice></div>}
          {write && <Button className="mt-4" loading={busy === "set"} onClick={() => run("set", async () => { await api(`/mappings/${id}`, { method: "PATCH", body: settings }); setSaved("Settings saved."); reload(); })}>Save settings</Button>}
        </Card>
      )}
      <NewJobDialog open={jobOpen} onClose={() => setJobOpen(false)} mappingId={id} />
    </>
  );
}
