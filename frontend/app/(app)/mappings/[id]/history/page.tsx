"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Fragment, useState } from "react";
import { Badge, Button, Card, ConfirmButton, Empty, ErrorBox, JsonView, PageHeader, Spinner, Table, Td, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function diff(a: any, b: any): string[] {
  if (!a || !b) return [];
  const out: string[] = [];
  for (const k of ["key_field", "id_source", "updated_at_source", "drop_unmapped"]) if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) out.push(`${k}: ${JSON.stringify(b[k])} → ${JSON.stringify(a[k])}`);
  const fa = Object.fromEntries(a.fields.map((f: any) => [f.target, f]));
  const fb = Object.fromEntries(b.fields.map((f: any) => [f.target, f]));
  for (const t of Object.keys(fa)) if (!fb[t]) out.push(`+ ${t}`); else if (JSON.stringify(fa[t]) !== JSON.stringify(fb[t])) out.push(`~ ${t}`);
  for (const t of Object.keys(fb)) if (!fa[t]) out.push(`− ${t}`);
  return out;
}

export default function MappingHistory() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const mp = useApi<any>(`/mappings/${id}`);
  const { data, error, loading, reload } = useApi<any[]>(`/mappings/${id}/versions`);
  const [show, setShow] = useState<number | null>(null);
  if (loading || mp.loading) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  return (
    <>
      <PageHeader title={`Version history: ${mp.data?.name}`} description="Versions are immutable. Restoring copies an older version into a new version; history is never rewritten."
        actions={<Link href={`/mappings/${id}`}><Button variant="secondary">← Editor</Button></Link>} />
      <Card className="p-0">
        {data!.length === 0 ? <Empty title="No saved versions" /> : (
          <Table>
            <thead><tr><Th>Version</Th><Th>Changes vs previous</Th><Th>Notes</Th><Th>Fingerprint</Th><Th>Author</Th><Th>Created</Th><Th /></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {data!.map((v, i) => (
                <Fragment key={v.id}>
                  <tr>
                    <Td>v{v.version} {v.is_current && <Badge tone="green">current</Badge>}</Td>
                    <Td className="mono text-xs">{i === data!.length - 1 ? "initial" : diff(v.spec, data![i + 1].spec).join(", ") || "no changes"}</Td>
                    <Td className="max-w-xs text-xs">{v.notes}</Td>
                    <Td className="mono text-xs">{v.fingerprint.slice(0, 12)}</Td>
                    <Td className="text-xs">{v.created_by || "system"}</Td>
                    <Td className="text-xs">{fmtDate(v.created_at)}</Td>
                    <Td><div className="flex gap-2">
                      <Button size="sm" variant="ghost" onClick={() => setShow(show === v.version ? null : v.version)}>{show === v.version ? "Hide" : "View"}</Button>
                      {can("mappings.write") && !v.is_current && (
                        <ConfirmButton size="sm" variant="secondary" title={`Restore v${v.version}?`} confirmLabel="Restore" message={`A new version is created with the exact specification of v${v.version}.`}
                          onConfirm={async () => { await api(`/mappings/${id}/versions/${v.version}/restore`, { method: "POST" }); reload(); mp.reload(); }}>Restore</ConfirmButton>
                      )}
                    </div></Td>
                  </tr>
                  {show === v.version && <tr><Td colSpan={7}><JsonView value={v.spec} className="max-h-96" /></Td></tr>}
                </Fragment>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </>
  );
}
