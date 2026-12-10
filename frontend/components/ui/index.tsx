"use client";

// shadcn/ui-style primitives (Tailwind + class-variance-authority), kept dependency-light.
import { cva, type VariantProps } from "class-variance-authority";
import { clsx } from "clsx";
import { AlertTriangle, ChevronLeft, ChevronRight, Inbox, Loader2 } from "lucide-react";
import React, { forwardRef, useEffect, useRef, useState } from "react";
import { twMerge } from "tailwind-merge";

export function cx(...a: any[]) {
  return twMerge(clsx(a));
}

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-md text-sm font-medium transition-colors disabled:opacity-50 disabled:pointer-events-none whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "bg-brand-600 text-white hover:bg-brand-700 shadow-sm",
        secondary: "bg-white text-slate-800 border border-slate-300 hover:bg-slate-50 shadow-sm",
        destructive: "bg-red-600 text-white hover:bg-red-700 shadow-sm",
        ghost: "text-slate-700 hover:bg-slate-100",
        link: "text-brand-600 hover:underline px-0",
      },
      size: { default: "h-9 px-4", sm: "h-8 px-3 text-xs", lg: "h-10 px-6", icon: "h-8 w-8" },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export const Button = forwardRef<
  HTMLButtonElement,
  React.ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants> & { loading?: boolean }
>(({ className, variant, size, loading, children, disabled, ...p }, ref) => (
  <button ref={ref} className={cx(buttonVariants({ variant, size }), className)} disabled={disabled || loading} {...p}>
    {loading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
    {children}
  </button>
));
Button.displayName = "Button";

export const Input = forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => (
  <input
    ref={ref}
    className={cx(
      "h-9 w-full rounded-md border border-slate-300 bg-white px-3 text-sm shadow-sm placeholder:text-slate-400 focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100 disabled:bg-slate-100",
      className,
    )}
    {...p}
  />
));
Input.displayName = "Input";

export const Textarea = forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...p }, ref) => (
    <textarea
      ref={ref}
      className={cx(
        "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100",
        className,
      )}
      {...p}
    />
  ),
);
Textarea.displayName = "Textarea";

export const Select = forwardRef<HTMLSelectElement, React.SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, children, ...p }, ref) => (
    <select
      ref={ref}
      className={cx(
        "h-9 w-full rounded-md border border-slate-300 bg-white px-2 text-sm shadow-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-100",
        className,
      )}
      {...p}
    >
      {children}
    </select>
  ),
);
Select.displayName = "Select";

export function Label({ children, htmlFor, hint }: { children: React.ReactNode; htmlFor?: string; hint?: string }) {
  return (
    <label htmlFor={htmlFor} className="mb-1 block text-sm font-medium text-slate-700">
      {children}
      {hint && <span className="ml-1 font-normal text-slate-400">{hint}</span>}
    </label>
  );
}

export function Field({ label, hint, children, id }: { label: string; hint?: string; children: React.ReactNode; id?: string }) {
  return (
    <div>
      <Label htmlFor={id} hint={hint}>
        {label}
      </Label>
      {children}
    </div>
  );
}

export function Card({ className, children, title, actions, description }: {
  className?: string; children?: React.ReactNode; title?: React.ReactNode; actions?: React.ReactNode; description?: string;
}) {
  return (
    <section className={cx("rounded-lg border border-slate-200 bg-white shadow-sm", className)}>
      {(title || actions) && (
        <header className="flex items-start justify-between gap-4 border-b border-slate-100 px-4 py-3">
          <div>
            {title && <h2 className="text-sm font-semibold text-slate-900">{title}</h2>}
            {description && <p className="mt-0.5 text-xs text-slate-500">{description}</p>}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

const badgeTone: Record<string, string> = {
  gray: "bg-slate-100 text-slate-700 ring-slate-200",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  blue: "bg-blue-50 text-blue-700 ring-blue-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
};

export function Badge({ tone = "gray", children, className }: { tone?: keyof typeof badgeTone | string; children: React.ReactNode; className?: string }) {
  return (
    <span className={cx("inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset", badgeTone[tone] || badgeTone.gray, className)}>
      {children}
    </span>
  );
}

const STATUS_TONE: Record<string, string> = {
  completed: "green", created: "green", updated: "green", healthy: "green", processed: "green", resolved: "green",
  replayed: "green", reprocessed: "green", valid: "green", success: "green",
  running: "blue", queued: "gray", processing: "blue", replaying: "blue", reprocessing: "blue", received: "gray",
  unchanged: "gray", duplicate: "gray", stale: "gray", unknown: "gray", discarded: "gray", dismissed: "gray", open: "amber",
  retry_waiting: "amber", partially_completed: "amber", quarantined: "amber", degraded: "amber", conflict: "violet",
  failed: "red", dead_lettered: "red", unhealthy: "red", cancelled: "gray", invalid: "red", denied: "red", failure: "red",
};

export function StatusBadge({ status }: { status?: string | null }) {
  if (!status) return <Badge>—</Badge>;
  return <Badge tone={STATUS_TONE[status] || "gray"}>{status.replaceAll("_", " ")}</Badge>;
}

export function DemoBadge({ show = true }: { show?: boolean }) {
  return show ? <Badge tone="violet">DEMO DATA</Badge> : null;
}

export function Table({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={cx("overflow-x-auto", className)}>
      <table className="min-w-full divide-y divide-slate-200 text-sm">{children}</table>
    </div>
  );
}
export function Th({ children, className }: { children?: React.ReactNode; className?: string }) {
  return <th scope="col" className={cx("whitespace-nowrap px-3 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-500", className)}>{children}</th>;
}
export function Td({ children, className, colSpan }: { children?: React.ReactNode; className?: string; colSpan?: number }) {
  return <td colSpan={colSpan} className={cx("px-3 py-2 align-top text-slate-700", className)}>{children}</td>;
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-8 text-sm text-slate-500 justify-center">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {label}
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: any; onRetry?: () => void }) {
  if (!error) return null;
  const details = Array.isArray(error.details) ? error.details : null;
  return (
    <div role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        <div className="flex-1">
          <p className="font-medium">{error.message || "Something went wrong"}</p>
          {details && (
            <ul className="mt-1 list-disc pl-5 text-xs">
              {details.slice(0, 10).map((d: any, i: number) => (
                <li key={i}>{typeof d === "string" ? d : `${d.path ? d.path + ": " : ""}${d.message}`}</li>
              ))}
            </ul>
          )}
          {error.correlationId && <p className="mt-1 text-xs text-red-600">Reference: <span className="mono">{error.correlationId}</span></p>}
        </div>
        {onRetry && <Button size="sm" variant="secondary" onClick={onRetry}>Retry</Button>}
      </div>
    </div>
  );
}

export function Empty({ title, description, action, icon }: { title: string; description?: string; action?: React.ReactNode; icon?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
      <div className="mb-2 text-slate-400">{icon || <Inbox className="h-8 w-8" aria-hidden />}</div>
      <p className="font-medium text-slate-800">{title}</p>
      {description && <p className="mt-1 max-w-md text-sm text-slate-500">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Pagination({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <nav aria-label="Pagination" className="flex items-center justify-between border-t border-slate-100 px-3 py-2 text-xs text-slate-500">
      <span>
        {total === 0 ? "No results" : `${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} of ${total}`}
      </span>
      <div className="flex items-center gap-1">
        <Button size="icon" variant="ghost" aria-label="Previous page" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <ChevronLeft className="h-4 w-4" />
        </Button>
        <span>
          Page {page} / {pages}
        </span>
        <Button size="icon" variant="ghost" aria-label="Next page" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          <ChevronRight className="h-4 w-4" />
        </Button>
      </div>
    </nav>
  );
}

/** Accessible modal based on the native <dialog> element (focus trap + Esc handled by the browser). */
export function Dialog({ open, onClose, title, children, footer, wide }: {
  open: boolean; onClose: () => void; title: string; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="dialog-title"
      className={cx("m-auto rounded-lg p-0 shadow-xl", wide ? "w-[min(90vw,56rem)]" : "w-[min(90vw,32rem)]")}
    >
      <div className="border-b border-slate-100 px-5 py-3">
        <h2 id="dialog-title" className="text-base font-semibold">{title}</h2>
      </div>
      <div className="max-h-[70vh] overflow-y-auto px-5 py-4 text-sm">{children}</div>
      {footer && <div className="flex justify-end gap-2 border-t border-slate-100 bg-slate-50 px-5 py-3">{footer}</div>}
    </dialog>
  );
}

/** Confirmation for consequential operator actions. */
export function ConfirmButton({ children, title, message, onConfirm, variant = "default", disabled, confirmLabel = "Confirm", requireReason, size }: {
  children: React.ReactNode; title: string; message: React.ReactNode; onConfirm: (reason?: string) => Promise<unknown> | void;
  variant?: "default" | "destructive" | "secondary"; disabled?: boolean; confirmLabel?: string; requireReason?: boolean; size?: "sm" | "default";
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  return (
    <>
      <Button variant={variant} size={size} disabled={disabled} onClick={() => { setErr(null); setOpen(true); }}>
        {children}
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={title}
        footer={
          <>
            <Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant={variant === "destructive" ? "destructive" : "default"}
              loading={busy}
              disabled={requireReason && reason.trim().length < 3}
              onClick={async () => {
                setBusy(true);
                setErr(null);
                try {
                  await onConfirm(reason);
                  setOpen(false);
                  setReason("");
                } catch (e) {
                  setErr(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {confirmLabel}
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <div className="text-slate-700">{message}</div>
          {requireReason && (
            <Field label="Reason (recorded in the audit log)" id="confirm-reason">
              <Textarea id="confirm-reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
          )}
          <ErrorBox error={err} />
        </div>
      </Dialog>
    </>
  );
}

export function Tabs({ tabs, active, onChange }: { tabs: { id: string; label: React.ReactNode }[]; active: string; onChange: (id: string) => void }) {
  return (
    <div role="tablist" className="mb-4 flex gap-1 border-b border-slate-200">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={active === t.id}
          onClick={() => onChange(t.id)}
          className={cx(
            "-mb-px border-b-2 px-3 py-2 text-sm font-medium",
            active === t.id ? "border-brand-600 text-brand-700" : "border-transparent text-slate-500 hover:text-slate-800",
          )}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Stat({ label, value, tone, hint, href }: { label: string; value: React.ReactNode; tone?: string; hint?: string; href?: string }) {
  const color = tone === "red" ? "text-red-600" : tone === "amber" ? "text-amber-600" : tone === "green" ? "text-emerald-600" : "text-slate-900";
  const inner = (
    <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition hover:border-slate-300">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className={cx("mt-1 text-2xl font-semibold", color)}>{value}</p>
      {hint && <p className="mt-0.5 text-xs text-slate-400">{hint}</p>}
    </div>
  );
  return href ? <a href={href} className="block focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 rounded-lg">{inner}</a> : inner;
}

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre className={cx("mono max-h-96 overflow-auto rounded-md bg-slate-900 p-3 text-xs leading-relaxed text-slate-100", className)}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function PageHeader({ title, description, actions, badge }: { title: string; description?: string; actions?: React.ReactNode; badge?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-900">{title} {badge}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-slate-500">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Toolbar({ children }: { children: React.ReactNode }) {
  return <div className="mb-3 flex flex-wrap items-end gap-2">{children}</div>;
}

export function Notice({ tone = "blue", children }: { tone?: "blue" | "amber" | "green" | "violet"; children: React.ReactNode }) {
  const t = { blue: "border-blue-200 bg-blue-50 text-blue-900", amber: "border-amber-200 bg-amber-50 text-amber-900", green: "border-emerald-200 bg-emerald-50 text-emerald-900", violet: "border-violet-200 bg-violet-50 text-violet-900" }[tone];
  return <div className={cx("rounded-md border p-3 text-sm", t)}>{children}</div>;
}
