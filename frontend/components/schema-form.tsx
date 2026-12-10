"use client";

import { useState } from "react";
import { Field, Input, Select, Textarea } from "@/components/ui";

type Schema = { properties?: Record<string, any>; required?: string[]; $defs?: Record<string, any> };

function base(p: any): { t: string; nullable: boolean; p: any } {
  if (p.anyOf) {
    const nn = p.anyOf.filter((x: any) => x.type !== "null");
    if (nn.length === 1) return { ...base({ ...nn[0], default: p.default, description: p.description }), nullable: true };
    return { t: "json", nullable: true, p };
  }
  if (p.enum) return { t: "enum", nullable: false, p };
  if (p.type === "array" && p.items?.type === "string") return { t: "strings", nullable: false, p };
  if (["string", "integer", "number", "boolean"].includes(p.type)) return { t: p.type, nullable: false, p };
  return { t: "json", nullable: false, p };
}

/** Renders a Pydantic-generated JSON Schema as a form. Complex fields fall back to JSON editors. */
export function SchemaForm({ schema, value, onChange, hidden = [] }: { schema: Schema; value: Record<string, any>; onChange: (v: Record<string, any>) => void; hidden?: string[] }) {
  const [jsonDraft, setJsonDraft] = useState<Record<string, string>>({});
  const [jsonErr, setJsonErr] = useState<Record<string, string>>({});
  const props = schema.properties || {};
  const req = new Set(schema.required || []);
  const set = (k: string, v: any) => { const n = { ...value }; if (v === undefined) delete n[k]; else n[k] = v; onChange(n); };
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {Object.entries(props).filter(([k]) => !hidden.includes(k)).map(([k, raw]) => {
        const { t, nullable, p } = base(raw);
        const label = `${raw.title || k}${req.has(k) ? " *" : ""}`;
        const hint = raw.description || (raw.default !== undefined && raw.default !== null ? `Default: ${JSON.stringify(raw.default)}` : nullable ? "Optional" : undefined);
        const v = value[k];
        const id = `sf-${k}`;
        if (t === "boolean") return (
          <label key={k} className="flex items-center gap-2 self-end pb-2 text-sm">
            <input type="checkbox" checked={v ?? raw.default ?? false} onChange={(e) => set(k, e.target.checked)} /> {raw.title || k}
          </label>
        );
        if (t === "enum") return (
          <Field key={k} label={label} hint={hint} id={id}>
            <Select id={id} value={v ?? raw.default ?? ""} onChange={(e) => set(k, e.target.value)}>{p.enum.map((o: string) => <option key={o}>{o}</option>)}</Select>
          </Field>
        );
        if (t === "strings") return (
          <Field key={k} label={label} hint={hint || "Comma-separated"} id={id}>
            <Input id={id} value={(v || []).join(", ")} onChange={(e) => set(k, e.target.value ? e.target.value.split(",").map((s) => s.trim()).filter(Boolean) : nullable ? null : [])} />
          </Field>
        );
        if (t === "json") {
          const text = jsonDraft[k] ?? (v !== undefined ? JSON.stringify(v, null, 2) : "");
          return (
            <div key={k} className="md:col-span-2">
              <Field label={`${label} (JSON)`} hint={jsonErr[k] || hint} id={id}>
                <Textarea id={id} rows={6} className="mono text-xs" value={text} placeholder={raw.default !== undefined ? JSON.stringify(raw.default) : "{}"}
                  onChange={(e) => {
                    setJsonDraft({ ...jsonDraft, [k]: e.target.value });
                    if (!e.target.value.trim()) { setJsonErr({ ...jsonErr, [k]: "" }); set(k, undefined); return; }
                    try { set(k, JSON.parse(e.target.value)); setJsonErr({ ...jsonErr, [k]: "" }); } catch { setJsonErr({ ...jsonErr, [k]: "Invalid JSON" }); }
                  }} />
              </Field>
            </div>
          );
        }
        const num = t === "integer" || t === "number";
        return (
          <Field key={k} label={label} hint={hint} id={id}>
            <Input id={id} type={num ? "number" : "text"} step={t === "number" ? "any" : undefined} value={v ?? ""} placeholder={raw.default != null ? String(raw.default) : ""}
              onChange={(e) => set(k, e.target.value === "" ? undefined : num ? Number(e.target.value) : e.target.value)} />
          </Field>
        );
      })}
    </div>
  );
}
