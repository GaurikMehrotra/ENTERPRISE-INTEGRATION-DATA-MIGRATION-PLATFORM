"use client";

import { Badge, Table, Td, Th } from "@/components/ui";

export function TraceTable({ traces }: { traces: any[] }) {
  if (!traces?.length) return <p className="text-sm text-slate-500">No field traces (record failed before mapping).</p>;
  return (
    <Table>
      <thead><tr><Th>Target field</Th><Th>Source</Th><Th>Original value</Th><Th>Transforms</Th><Th>Transformed value</Th><Th>Error</Th></tr></thead>
      <tbody className="divide-y divide-slate-100">
        {traces.map((t: any) => (
          <tr key={t.target} className={t.error ? "bg-red-50" : ""}>
            <Td className="mono text-xs font-medium">{t.target}</Td>
            <Td className="mono text-xs">{Array.isArray(t.source) ? t.source.join(" + ") : t.source || "(constant)"}</Td>
            <Td className="mono text-xs">{JSON.stringify(t.original)}</Td>
            <Td className="text-xs">{(t.steps || []).map((s: any) => s.op).join(" → ") || "—"}{t.used_default && <Badge className="ml-1">default</Badge>}</Td>
            <Td className="mono text-xs">{t.error ? "—" : JSON.stringify(t.transformed)}</Td>
            <Td className="text-xs text-red-700">{t.error || ""}</Td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}
