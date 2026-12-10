"use client";

import Link from "next/link";
import { Button, Card, Empty, ErrorBox, Notice, PageHeader, Spinner, Stat, StatusBadge, Table, Td, Th } from "@/components/ui";
import { fmtDate, shortId } from "@/lib/format";
import { useApi } from "@/lib/hooks";

export default function ReplayPage() {
  const elig = useApi<any>("/dead-letters?status=open&eligible=true&page_size=1");
  const inelig = useApi<any>("/dead-letters?status=open&eligible=false&page_size=1");
  const quarantine = useApi<any>("/quarantine?status=open&page_size=1");
  const replays = useApi<any>("/jobs?trigger=replay&page_size=20", { poll: 5000 });
  const reprocess = useApi<any>("/jobs?trigger=reprocess&page_size=20", { poll: 5000 });
  const err = replays.error || reprocess.error;
  return (
    <>
      <PageHeader title="Replay & reprocessing" description="Controlled recovery. Replays re-send failed writes with their original idempotency keys; reprocessing re-maps quarantined records with the current mapping version." />
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <Stat label="Eligible for replay" value={elig.data?.total ?? "…"} tone="green" href="/dead-letters?eligible=true" hint="transient, rate-limited, timeout, auth/config fixed" />
        <Stat label="Not eligible" value={inelig.data?.total ?? "…"} href="/dead-letters" hint="permanent target rejections; discard or fix data" />
        <Stat label="Awaiting reprocessing" value={quarantine.data?.total ?? "…"} tone="amber" href="/quarantine" />
      </div>
      <div className="my-4 flex gap-2">
        <Link href="/dead-letters"><Button>Select failures to replay</Button></Link>
        <Link href="/quarantine"><Button variant="secondary">Select quarantined records</Button></Link>
      </div>
      <Notice>Safety rules: a record can be replayed at most 5 times; data errors are never replayed (they must be reprocessed after a fix); successfully written records are skipped by idempotency keys and record-state hashes, so replays never create duplicates.</Notice>
      <ErrorBox error={err} />
      {[{ t: "Replay jobs", d: replays }, { t: "Reprocess jobs", d: reprocess }].map(({ t, d }) => (
        <Card key={t} className="mt-4" title={t}>
          {!d.data ? <Spinner /> : d.data.items.length === 0 ? <Empty title={`No ${t.toLowerCase()} yet`} /> : (
            <Table>
              <thead><tr><Th>Job</Th><Th>Mapping</Th><Th>Status</Th><Th>Records</Th><Th>Recovered</Th><Th>Failed again</Th><Th>Parent job</Th><Th>Created</Th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {d.data.items.map((j: any) => (
                  <tr key={j.id}>
                    <Td><Link className="mono text-brand-600 hover:underline" href={`/jobs/${j.id}`}>{shortId(j.id)}</Link></Td>
                    <Td>{j.mapping_name}</Td><Td><StatusBadge status={j.status} /></Td>
                    <Td>{j.stats?.total ?? 0}</Td><Td>{j.stats?.succeeded ?? 0}</Td>
                    <Td>{(j.stats?.dead_lettered ?? 0) + (j.stats?.quarantined ?? 0)}</Td>
                    <Td>{j.parent_job_id ? <Link className="mono text-brand-600 hover:underline" href={`/jobs/${j.parent_job_id}`}>{shortId(j.parent_job_id)}</Link> : "—"}</Td>
                    <Td className="text-xs">{fmtDate(j.created_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      ))}
    </>
  );
}
