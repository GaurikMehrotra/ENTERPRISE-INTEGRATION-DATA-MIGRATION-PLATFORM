"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, getActiveOrg, refreshSession, setAccessToken, setActiveOrg } from "./api";

export type Org = { id: string; name: string; slug: string; role: string; is_demo: boolean; permissions: string[]; settings: any };
export type User = { id: string; email: string; full_name: string };

type Ctx = {
  ready: boolean;
  user: User | null;
  orgs: Org[];
  org: Org | null;
  can: (perm: string) => boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, full_name: string) => Promise<void>;
  logout: () => Promise<void>;
  switchOrg: (id: string) => void;
  refreshOrgs: () => Promise<Org[]>;
};

const SessionCtx = createContext<Ctx | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [ready, setReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [orgs, setOrgs] = useState<Org[]>([]);
  const [orgId, setOrgId] = useState<string | null>(null);

  const refreshOrgs = useCallback(async () => {
    const list = await api<Org[]>("/orgs", { org: false });
    setOrgs(list);
    let active = getActiveOrg();
    if (!active || !list.find((o) => o.id === active)) {
      active = list[0]?.id ?? null;
      setActiveOrg(active);
    }
    setOrgId(active);
    return list;
  }, []);

  const bootstrap = useCallback(async () => {
    try {
      const me = await api<User>("/auth/me", { org: false });
      setUser(me);
      await refreshOrgs();
    } catch {
      setUser(null);
    }
  }, [refreshOrgs]);

  useEffect(() => {
    (async () => {
      if (await refreshSession()) await bootstrap();
      setReady(true);
    })();
  }, [bootstrap]);

  const login = async (email: string, password: string) => {
    const r = await api("/auth/login", { method: "POST", body: { email, password }, org: false });
    setAccessToken(r.access_token);
    await bootstrap();
  };
  const register = async (email: string, password: string, full_name: string) => {
    const r = await api("/auth/register", { method: "POST", body: { email, password, full_name }, org: false });
    setAccessToken(r.access_token);
    await bootstrap();
  };
  const logout = async () => {
    try {
      await api("/auth/logout", { method: "POST", org: false });
    } finally {
      setAccessToken(null);
      setUser(null);
      setOrgs([]);
      setOrgId(null);
    }
  };
  const switchOrg = (id: string) => {
    setActiveOrg(id);
    setOrgId(id);
  };

  const org = useMemo(() => orgs.find((o) => o.id === orgId) ?? null, [orgs, orgId]);
  const can = useCallback(
    (perm: string) => !!org && (org.role === "owner" || org.permissions.includes(perm)),
    [org],
  );

  return (
    <SessionCtx.Provider value={{ ready, user, orgs, org, can, login, register, logout, switchOrg, refreshOrgs }}>
      {children}
    </SessionCtx.Provider>
  );
}

export function useSession() {
  const c = useContext(SessionCtx);
  if (!c) throw new Error("useSession outside provider");
  return c;
}
