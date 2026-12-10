"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { AuthShell } from "@/components/auth-shell";
import { useSession } from "@/lib/session";

export default function RegisterPage() {
  const { register } = useSession();
  const router = useRouter();
  const [form, setForm] = useState({ full_name: "", email: "", password: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <AuthShell title="Create your account" subtitle="You'll set up or join an organization next.">
      <form
        className="space-y-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr(null);
          try {
            await register(form.email, form.password, form.full_name);
            router.replace("/onboarding");
          } catch (x) {
            setErr(x);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Field label="Full name" id="name"><Input id="name" required autoComplete="name" value={form.full_name} onChange={set("full_name")} /></Field>
        <Field label="Work email" id="email"><Input id="email" type="email" required autoComplete="email" value={form.email} onChange={set("email")} /></Field>
        <Field label="Password" id="pw" hint="10+ chars, upper & lower case, a digit">
          <Input id="pw" type="password" required autoComplete="new-password" minLength={10} value={form.password} onChange={set("password")} />
        </Field>
        <ErrorBox error={err} />
        <Button type="submit" className="w-full" loading={busy}>Create account</Button>
        <p className="text-center text-sm text-slate-500">
          Already registered? <Link className="text-brand-600 hover:underline" href="/login">Sign in</Link>
        </p>
      </form>
    </AuthShell>
  );
}
