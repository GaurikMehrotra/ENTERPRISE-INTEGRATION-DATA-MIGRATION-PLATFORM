"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Card, ConfirmButton, ErrorBox, Field, JsonView, PageHeader, Spinner, StatusBadge, Table, Td, Textarea, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function ConflictDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const { data: c, error, loading, reload } = useApi<any>(`/conflicts/${id}`);
  const [choices, setChoices] = useState<Record<string, "source" | "target">>({});
  const [note, setNote] = useState("");
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const open = c.status === "open";
  const complete = c.field_conflicts.every((f: any) => choices[f.field]);
  const setAll = (v: "source" | "target") => setChoices(Object.fromEntries(c.field_conflicts.map((f: any) => [f.field, v])));
  return (
    <>
      <PageHeader title={`Conflict on ${c.external_id}`} badge={<StatusBadge status={c.status} />}
        description={`Target key ${c.target_key} · policy “${c.policy}” · job ${shortId(c.job_id)} · detected ${fmtDate(c.created_at)}`}
        actions={<Link className="text-sm text-brand-600 hover:underline" href="/conflicts">← All conflicts</Link>} />
      <Card title="Field-level decision" description="Baseline = the value this platform last wrote. Both sides changed these fields since then.">
        <Table>
          <thead><tr><Th>Field</Th><Th>Baseline (last synced)</Th><Th>Source value</Th><Th>Target value</Th>{open && <Th>Keep</Th>}</tr></thead>
          <tbody className="divide-y divide-slate-100">
            {c.field_conflicts.map((f: any) => (
              <tr key={f.field}>
                <Td className="mono font-medium">{f.field}</Td>
                <Td className="mono text-xs text-slate-500">{JSON.stringify(f.baseline_value ?? null)}</Td>
                <Td className="mono text-xs">{JSON.stringify(f.source_value)}</Td>
                <Td className="mono text-xs">{JSON.stringify(f.target_value)}</Td>
                {open && (
                  <Td>
                    <fieldset className="flex gap-3 text-sm">
                      <legend className="sr-only">Value to keep for {f.field}</legend>
                      {(["source", "target"] as const).map((v) => (
                        <label key={v} className="flex items-center gap-1"><input type="radio" name={`c-${f.field}`} checked={choices[f.field] === v} onChange={() => setChoices({ ...choices, [f.field]: v })} />{v}</label>
                      ))}
                    </fieldset>
                  </Td>
                )}
              </tr>
            ))}
          </tbody>
        </Table>
        {open && can("conflicts.resolve") && (
          <div className="mt-4 space-y-3">
            <div className="flex gap-2 text-sm"><button className="text-brand-600 hover:underline" onClick={() => setAll("source")}>Choose source for all</button>·<button className="text-brand-600 hover:underline" onClick={() => setAll("target")}>Choose target for all</button></div>
            <Field label="Resolution note (audited)" id="cn"><Textarea id="cn" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
            <div className="flex gap-2">
              <ConfirmButton disabled={!complete} title="Apply resolution?" confirmLabel="Write to target"
                message="The chosen values are written to the target system now and become the new sync baseline."
                onConfirm={async () => { await api(`/conflicts/${id}/resolve`, { method: "POST", body: { choices, note } }); reload(); }}>
                Resolve and write
              </ConfirmButton>
              <ConfirmButton variant="secondary" title="Dismiss conflict?" confirmLabel="Dismiss"
                message="The target record stays exactly as it is and no write is performed."
                onConfirm={async () => { await api(`/conflicts/${id}/dismiss`, { method: "POST" }); reload(); }}>
                Keep target, dismiss
              </ConfirmButton>
            </div>
          </div>
        )}
        {c.resolution && <div className="mt-4"><p className="mb-1 text-sm font-medium">Resolution</p><JsonView value={c.resolution} className="max-h-40" /></div>}
      </Card>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <Card title="Proposed payload (from source)"><JsonView value={c.proposed_payload} /></Card>
        <Card title="Target snapshot at detection"><JsonView value={c.target_snapshot} /></Card>
      </div>
    </>
  );
}
