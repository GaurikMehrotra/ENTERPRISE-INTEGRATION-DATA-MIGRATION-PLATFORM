"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Dialog, ErrorBox, Field, Input, Select } from "@/components/ui";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export function NewJobDialog({ open, onClose, mappingId }: { open: boolean; onClose: () => void; mappingId?: string }) {
  const router = useRouter();
  const { data: maps } = useApi<any>(open ? "/mappings?page_size=200" : null);
  const [form, setForm] = useState<any>({ mapping_id: mappingId || "", mode: "full", batch_size: 50, max_attempts: 4 });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const eligible = (maps?.items || []).filter((m: any) => m.current_version > 0 && m.is_active && m.source_connector_type !== "webhook");
  const selected = form.mapping_id || mappingId || "";
  return (
    <Dialog open={open} onClose={onClose} title="Create synchronization job" footer={<>
      <Button variant="secondary" onClick={onClose}>Cancel</Button>
      <Button loading={busy} disabled={!selected} onClick={async () => {
        setBusy(true); setErr(null);
        try {
          const j = await api("/jobs", { method: "POST", body: { ...form, mapping_id: selected, batch_size: Number(form.batch_size), max_attempts: Number(form.max_attempts) } });
          onClose(); router.push(`/jobs/${j.id}`);
        } catch (e) { setErr(e); } finally { setBusy(false); }
      }}>Start job</Button></>}>
      <div className="space-y-3">
        <Field label="Mapping (uses its current version)" id="nj-map">
          <Select id="nj-map" value={selected} onChange={(e) => setForm({ ...form, mapping_id: e.target.value })}>
            <option value="">Select a mapping…</option>
            {eligible.map((m: any) => <option key={m.id} value={m.id}>{m.name} (v{m.current_version})</option>)}
          </Select>
        </Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Mode" id="nj-mode"><Select id="nj-mode" value={form.mode} onChange={(e) => setForm({ ...form, mode: e.target.value })}><option value="full">Full</option><option value="incremental">Incremental</option></Select></Field>
          <Field label="Batch size" id="nj-bs"><Input id="nj-bs" type="number" min={1} max={1000} value={form.batch_size} onChange={(e) => setForm({ ...form, batch_size: e.target.value })} /></Field>
          <Field label="Write attempts" id="nj-ma"><Input id="nj-ma" type="number" min={1} max={10} value={form.max_attempts} onChange={(e) => setForm({ ...form, max_attempts: e.target.value })} /></Field>
        </div>
        <p className="text-xs text-slate-500">Incremental mode resumes from the mapping&apos;s saved cursor (high-watermark). Records already synced with identical content are skipped by idempotency checks either way.</p>
        <ErrorBox error={err} />
      </div>
    </Dialog>
  );
}
