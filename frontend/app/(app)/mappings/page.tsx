"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, Empty, ErrorBox, Field, Input, PageHeader, Pagination, Spinner, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function MappingsPage() {
  const { can } = useSession();
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const { data, error, loading, reload } = useApi<any>(`/mappings${qs({ page, page_size: 25, q: search })}`);
  return (
    <>
      <PageHeader title="Mappings" description="Versioned, declarative field mappings from a source entity to a target entity, with registered transformations only (no code execution)."
        actions={can("mappings.write") && <Link href="/mappings/new"><Button>New mapping</Button></Link>} />
      <Toolbar>
        <form onSubmit={(e) => { e.preventDefault(); setSearch(q); setPage(1); }}><div className="w-56"><Field label="Search" id="mq"><Input id="mq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name" /></Field></div></form>
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? <Empty title="No mappings" description="Create a mapping between a source and a target connector." /> : (
          <>
            <Table>
              <thead><tr><Th>Name</Th><Th>Source</Th><Th>Target</Th><Th>Version</Th><Th>Conflict policy</Th><Th>State</Th><Th>Updated</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((mp: any) => (
                  <tr key={mp.id} className="hover:bg-slate-50">
                    <Td><Link className="font-medium text-brand-600 hover:underline" href={`/mappings/${mp.id}`}>{mp.name}</Link>{mp.description && <div className="text-xs text-slate-500">{mp.description}</div>}</Td>
                    <Td className="text-xs">{mp.source_connector_name} <span className="mono text-slate-400">/{mp.source_entity}</span></Td>
                    <Td className="text-xs">{mp.target_connector_name} <span className="mono text-slate-400">/{mp.target_entity}</span></Td>
                    <Td>{mp.current_version ? <Link className="text-brand-600 hover:underline" href={`/mappings/${mp.id}/history`}>v{mp.current_version}</Link> : <Badge tone="amber">draft</Badge>}</Td>
                    <Td className="text-xs">{mp.conflict_policy}{Object.keys(mp.field_policies || {}).length > 0 && ` (+${Object.keys(mp.field_policies).length} field rules)`}</Td>
                    <Td>{mp.is_active ? <Badge tone="green">active</Badge> : <Badge>inactive</Badge>}</Td>
                    <Td className="text-xs">{fmtDate(mp.updated_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={25} total={data.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
