"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Card, ConfirmButton, Empty, ErrorBox, Field, Input, Notice, PageHeader, Pagination, Select, Spinner, StatusBadge, Table, Td, Th, Toolbar } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

function Quarantine() {
  const sp = useSearchParams();
  const router = useRouter();
  const { can } = useSession();
  const jobId = sp.get("job_id") || "";
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("open");
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const { data, error, loading, reload } = useApi<any>(`/quarantine${qs({ page, page_size: 25, status, job_id: jobId, error_category: cat, q: search })}`);
  const toggle = (id: string) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  const items = data?.items || [];
  const allSel = items.length > 0 && items.every((x: any) => sel.has(x.id));
  return (
    <>
      <PageHeader title="Quarantined records" description="Records that failed parsing, mapping or validation. They are never retried automatically: fix the mapping (or source data) and reprocess, or discard with a reason." />
      <Notice>Reprocessing runs the selected records through the mapping&apos;s <strong>current</strong> version. Save a corrected mapping version first. Malformed source rows must be corrected at the source and re-imported.</Notice>
      <div className="h-3" />
      <Toolbar>
        <form onSubmit={(e) => { e.preventDefault(); setSearch(q); setPage(1); }}><div className="w-56"><Field label="Search" id="qq"><Input id="qq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="ID or reason" /></Field></div></form>
        <div className="w-36"><Field label="Status" id="qs"><Select id="qs" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); setSel(new Set()); }}>{["open", "reprocessing", "reprocessed", "discarded", "all"].map((s) => <option key={s}>{s}</option>)}</Select></Field></div>
        <div className="w-40"><Field label="Category" id="qc"><Select id="qc" value={cat} onChange={(e) => { setCat(e.target.value); setPage(1); }}><option value="">All</option>{["validation", "mapping", "malformed"].map((s) => <option key={s}>{s}</option>)}</Select></Field></div>
        <div className="ml-auto flex gap-2">
          {can("quarantine.reprocess") && (
            <ConfirmButton disabled={sel.size === 0} title={`Reprocess ${sel.size} record(s)?`} confirmLabel="Reprocess"
              message="A reprocess job is created with the current mapping version. Records that are still invalid return to quarantine."
              onConfirm={async () => { const r = await api("/quarantine/reprocess", { method: "POST", body: { ids: [...sel] } }); setSel(new Set()); router.push(`/jobs/${r.jobs[0]}`); }}>
              Reprocess selected ({sel.size})
            </ConfirmButton>
          )}
          {can("quarantine.discard") && (
            <ConfirmButton variant="destructive" requireReason disabled={sel.size === 0} title={`Discard ${sel.size} record(s)?`} confirmLabel="Discard"
              message="Discarded records are excluded from further processing. This decision is audited."
              onConfirm={async (reason) => { await api("/quarantine/discard", { method: "POST", body: { ids: [...sel], reason } }); setSel(new Set()); reload(); }}>
              Discard
            </ConfirmButton>
          )}
        </div>
      </Toolbar>
      {jobId && <p className="mb-2 text-sm text-slate-500">Job <Link className="mono text-brand-600 hover:underline" href={`/jobs/${jobId}`}>{shortId(jobId)}</Link> · <Link className="text-brand-600 hover:underline" href="/quarantine">show all</Link></p>}
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading && !data ? <Spinner /> : items.length === 0 ? <Empty title="Nothing in quarantine" description="Invalid records will appear here with actionable explanations." /> : (
          <>
            <Table>
              <thead><tr>
                <Th><input type="checkbox" aria-label="Select all" checked={allSel} onChange={() => setSel(allSel ? new Set() : new Set(items.filter((x: any) => x.status === "open").map((x: any) => x.id)))} /></Th>
                <Th>External ID</Th><Th>Source reference</Th><Th>Category</Th><Th>Field-level reasons</Th><Th>Status</Th><Th>Job / batch</Th><Th>Quarantined</Th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((r: any) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <Td><input type="checkbox" aria-label={`Select ${r.external_id}`} disabled={r.status !== "open"} checked={sel.has(r.id)} onChange={() => toggle(r.id)} /></Td>
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/records/${r.record_result_id}`}>{r.external_id}</Link></Td>
                    <Td className="mono text-xs">{r.source_ref}</Td>
                    <Td><StatusBadge status={r.error_category} /></Td>
                    <Td className="text-xs">
                      <ul className="space-y-0.5">{(r.issues || []).map((i: any, n: number) => <li key={n}><span className="mono font-medium">{i.path || "record"}</span>: {i.message}{i.value_preview && <span className="text-slate-400"> (“{i.value_preview}”)</span>}</li>)}</ul>
                    </Td>
                    <Td><StatusBadge status={r.status} /></Td>
                    <Td className="text-xs"><Link className="mono text-brand-600 hover:underline" href={`/jobs/${r.job_id}`}>{shortId(r.job_id)}</Link> / <Link className="mono text-brand-600 hover:underline" href={`/batches/${r.batch_id}`}>{shortId(r.batch_id)}</Link></Td>
                    <Td className="whitespace-nowrap text-xs">{fmtDate(r.created_at)}</Td>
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

export default function QuarantinePage() {
  return <Suspense fallback={<Spinner />}><Quarantine /></Suspense>;
}
