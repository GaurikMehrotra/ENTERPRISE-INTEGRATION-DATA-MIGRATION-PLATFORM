"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge, Button, Card, DemoBadge, Empty, ErrorBox, Field, Input, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { qs } from "@/lib/api";
import { fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function ConnectorsPage() {
  const { can } = useSession();
  const [page, setPage] = useState(1);
  const [role, setRole] = useState("");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const { data, error, loading, reload } = useApi<any>(`/connectors${qs({ page, page_size: 25, role, q: search })}`);
  return (
    <>
      <PageHeader title="Connectors" description="Source and target systems. Connection settings live here; secrets are referenced from the credential vault, never stored in configuration."
        actions={can("connectors.write") && <Link href="/connectors/new"><Button>Add connector</Button></Link>} />
      <Toolbar>
        <form onSubmit={(e) => { e.preventDefault(); setSearch(q); setPage(1); }}><div className="w-56"><Field label="Search" id="cq"><Input id="cq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name" /></Field></div></form>
        <div className="w-36"><Field label="Role" id="cr"><Select id="cr" value={role} onChange={(e) => { setRole(e.target.value); setPage(1); }}><option value="">All</option><option value="source">Source</option><option value="target">Target</option></Select></Field></div>
      </Toolbar>
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : data.items.length === 0 ? (
          <Empty title="No connectors yet" description="Add a source (CSV, legacy SQL, REST API, webhook) and a target, or create the demo workspace." action={can("connectors.write") && <div className="flex gap-2"><Link href="/connectors/new"><Button>Add connector</Button></Link><Link href="/demo"><Button variant="secondary">Demo workspace</Button></Link></div>} />
        ) : (
          <>
            <Table>
              <thead><tr><Th>Name</Th><Th>Type</Th><Th>Role</Th><Th>Credential</Th><Th>Health</Th><Th>Checked</Th><Th>State</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((c: any) => (
                  <tr key={c.id} className="hover:bg-slate-50">
                    <Td><Link className="font-medium text-brand-600 hover:underline" href={`/connectors/${c.id}`}>{c.name}</Link> <DemoBadge show={c.is_demo} /></Td>
                    <Td>{c.display_type}</Td>
                    <Td><Badge tone={c.role === "source" ? "blue" : "violet"}>{c.role}</Badge></Td>
                    <Td className="text-xs">{c.credential_name || "—"}</Td>
                    <Td><StatusBadge status={c.health_status} /></Td>
                    <Td className="text-xs">{fmtRelative(c.last_health_at)}</Td>
                    <Td>{c.is_active ? <Badge tone="green">active</Badge> : <Badge tone="gray">disabled</Badge>}</Td>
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
