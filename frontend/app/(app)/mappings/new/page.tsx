"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Card, ErrorBox, Field, Input, PageHeader, Select, Spinner, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

const POLICIES = ["manual", "source_wins", "target_wins", "newest_wins"];

export default function NewMapping() {
  const router = useRouter();
  const sources = useApi<any>("/connectors?role=source&page_size=200");
  const targets = useApi<any>("/connectors?role=target&page_size=200");
  const entities = useApi<any[]>("/entities");
  const [f, setF] = useState<any>({ name: "", description: "", source_connector_id: "", target_connector_id: "", source_entity: "", target_entity: "", entity_definition_id: "", conflict_policy: "manual" });
  const [srcEntities, setSrcEntities] = useState<any[]>([]);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!f.source_connector_id) return;
    setSrcEntities([]);
    api<any[]>(`/connectors/${f.source_connector_id}/entities`).then((e) => { setSrcEntities(e); setF((x: any) => ({ ...x, source_entity: e[0]?.name || "" })); }).catch(setErr);
  }, [f.source_connector_id]);
  useEffect(() => {
    const t = (targets.data?.items || []).find((x: any) => x.id === f.target_connector_id);
    if (t) setF((x: any) => ({ ...x, target_entity: t.config?.entity || t.config?.entities?.[0]?.name || x.target_entity }));
  }, [f.target_connector_id, targets.data]);

  const latestEntities = Object.values((entities.data || []).reduce((acc: any, e: any) => { if (!acc[e.name] || acc[e.name].version < e.version) acc[e.name] = e; return acc; }, {})) as any[];
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const mp = await api("/mappings", { method: "POST", body: { ...f, entity_definition_id: f.entity_definition_id || null } });
      router.push(`/mappings/${mp.id}`);
    } catch (e) { setErr(e); setBusy(false); }
  };
  if (sources.loading || targets.loading) return <Spinner />;
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  return (
    <>
      <PageHeader title="New mapping" description="Choose where data comes from and where it goes. Field rules are defined in the editor next." actions={<Link className="text-sm text-brand-600 hover:underline" href="/mappings">← Mappings</Link>} />
      <Card>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Name *" id="n"><Input id="n" value={f.name} onChange={set("name")} /></Field>
          <Field label="Description" id="d"><Textarea id="d" rows={1} value={f.description} onChange={set("description")} /></Field>
          <Field label="Source connector *" id="s"><Select id="s" value={f.source_connector_id} onChange={set("source_connector_id")}><option value="">Select…</option>{sources.data?.items.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
          <Field label="Source entity *" hint="Discovered from the connector" id="se">
            {srcEntities.length ? <Select id="se" value={f.source_entity} onChange={set("source_entity")}>{srcEntities.map((e) => <option key={e.name}>{e.name}</option>)}</Select> : <Input id="se" value={f.source_entity} onChange={set("source_entity")} placeholder={f.source_connector_id ? "Discovering…" : ""} />}
          </Field>
          <Field label="Target connector *" id="t"><Select id="t" value={f.target_connector_id} onChange={set("target_connector_id")}><option value="">Select…</option>{targets.data?.items.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
          <Field label="Target entity *" id="te"><Input id="te" value={f.target_entity} onChange={set("target_entity")} /></Field>
          <Field label="Canonical entity definition" hint="Validation rules applied before any write" id="ed">
            <Select id="ed" value={f.entity_definition_id} onChange={set("entity_definition_id")}><option value="">None (mapping types only)</option>{latestEntities.map((e) => <option key={e.id} value={e.id}>{e.name} v{e.version}</option>)}</Select>
          </Field>
          <Field label="Default conflict policy" hint="'manual' never overwrites target changes without a decision" id="cp"><Select id="cp" value={f.conflict_policy} onChange={set("conflict_policy")}>{POLICIES.map((p) => <option key={p}>{p}</option>)}</Select></Field>
        </div>
        <div className="mt-4"><ErrorBox error={err} /></div>
        <Button className="mt-2" loading={busy} disabled={!f.name || !f.source_connector_id || !f.target_connector_id || !f.source_entity || !f.target_entity} onClick={save}>Create and open editor</Button>
      </Card>
    </>
  );
}
