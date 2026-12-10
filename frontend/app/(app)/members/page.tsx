"use client";

import { useState } from "react";
import { Badge, Button, Card, ConfirmButton, Dialog, ErrorBox, Field, Input, PageHeader, Select, Spinner, Table, Td, Th } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const ROLES = ["owner", "admin", "operator", "viewer"];

export default function MembersPage() {
  const { can, user, org } = useSession();
  const { data, error, loading, reload } = useApi<any[]>("/org/members");
  const roles = useApi<any>("/roles");
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ email: "", role: "viewer" });
  const [err, setErr] = useState<any>(null);
  const [rowErr, setRowErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const manage = can("members.manage");
  const add = async () => {
    setBusy(true); setErr(null);
    try { await api("/org/members", { method: "POST", body: f }); setOpen(false); setF({ email: "", role: "viewer" }); reload(); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const change = async (id: string, role: string) => { setRowErr(null); try { await api(`/org/members/${id}`, { method: "PATCH", body: { role } }); reload(); } catch (e) { setRowErr(e); } };
  return (
    <>
      <PageHeader title="Members & roles" description={`People with access to ${org?.name}. Roles are enforced server-side on every request.`}
        actions={manage && <Button onClick={() => setOpen(true)}>Add member</Button>} />
      <ErrorBox error={rowErr} />
      <Card className="p-0">
        {error ? <ErrorBox error={error} onRetry={reload} /> : loading ? <Spinner /> : (
          <Table>
            <thead><tr><Th>Member</Th><Th>Role</Th><Th>Joined</Th><Th>Last login</Th><Th /></tr></thead>
            <tbody className="divide-y divide-slate-100">
              {data!.map((mb) => (
                <tr key={mb.id}>
                  <Td><div className="font-medium">{mb.full_name} {mb.user_id === user?.id && <Badge tone="blue">you</Badge>}</div><div className="text-xs text-slate-500">{mb.email}</div></Td>
                  <Td>{manage && mb.user_id !== user?.id ? (
                    <Select aria-label={`Role for ${mb.email}`} className="w-32" value={mb.role} onChange={(e) => change(mb.id, e.target.value)}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select>
                  ) : <Badge tone="violet">{mb.role}</Badge>}</Td>
                  <Td className="text-xs">{fmtDate(mb.created_at)}</Td>
                  <Td className="text-xs">{fmtRelative(mb.last_login_at)}</Td>
                  <Td>{manage && mb.user_id !== user?.id && (
                    <ConfirmButton size="sm" variant="destructive" title={`Remove ${mb.email}?`} confirmLabel="Remove" message="They lose access to this organization immediately."
                      onConfirm={async () => { await api(`/org/members/${mb.id}`, { method: "DELETE" }); reload(); }}>Remove</ConfirmButton>
                  )}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      {roles.data && (
        <Card className="mt-4" title="Role permissions">
          <div className="overflow-x-auto">
            <Table>
              <thead><tr><Th>Permission</Th>{roles.data.roles.map((r: any) => <Th key={r.name}>{r.name}</Th>)}</tr></thead>
              <tbody className="divide-y divide-slate-100">
                {(Array.isArray(roles.data.permissions) ? roles.data.permissions : Object.keys(roles.data.permissions)).map((p: string) => (
                  <tr key={p}><Td className="mono text-xs">{p}</Td>{roles.data.roles.map((r: any) => <Td key={r.name} className="text-center">{r.permissions.includes(p) ? "✓" : ""}</Td>)}</tr>
                ))}
              </tbody>
            </Table>
          </div>
        </Card>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="Add member"
        footer={<><Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button><Button loading={busy} onClick={add} disabled={!f.email}>Add</Button></>}>
        <div className="space-y-3">
          <Field label="Email" hint="The person must already have registered an account" id="me"><Input id="me" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Role" id="mr"><Select id="mr" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select></Field>
          <ErrorBox error={err} />
        </div>
      </Dialog>
    </>
  );
}
