"use client";

import { create } from "zustand";
import type { Me, Session } from "./types";

const STORAGE_KEY = "atlas.hcm.session";

interface AuthState {
  session: Session | null;
  me: Me | null;
  hydrated: boolean;
  hydrate: () => void;
  setSession: (session: Session | null) => void;
  setMe: (me: Me | null) => void;
  clear: () => void;
}

function loadSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

export const useAuth = create<AuthState>((set) => ({
  session: null,
  me: null,
  hydrated: false,
  hydrate: () => {
    if (typeof window === "undefined") return;
    set({ session: loadSession(), hydrated: true });
  },
  setSession: (session) => {
    if (typeof window !== "undefined") {
      if (session) {
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session));
        void import("./session-idle").then((m) => m.touchSessionActivity());
      } else {
        sessionStorage.removeItem(STORAGE_KEY);
        void import("./session-idle").then((m) => m.clearSessionActivity());
      }
    }
    set({ session });
  },
  setMe: (me) => set({ me }),
  clear: () => {
    if (typeof window !== "undefined") {
      sessionStorage.removeItem(STORAGE_KEY);
      void import("./session-idle").then((m) => m.clearSessionActivity());
    }
    set({ session: null, me: null });
  },
}));

export function hasRole(me: Me | null, ...roles: string[]): boolean {
  if (!me) return false;
  const owned = new Set(me.roles.map((r) => r.toLowerCase()));
  return roles.some((role) => owned.has(role.toLowerCase()));
}

export const isAdmin = (me: Me | null) => hasRole(me, "admin", "system_admin");
export const canManage = (me: Me | null) =>
  hasRole(me, "admin", "system_admin", "hr", "hr_manager", "finance", "finance_manager", "manager");

/** True when JWT has no ACL gate, or the object grants the activity. */
export function canAcl(
  me: Me | null,
  kind: "screen" | "report",
  key: string,
  activity: "read" | "write" | "delete"
): boolean {
  if (!me) return false;
  const acl = me.acl;
  if (!acl || (!acl.screens && !acl.reports)) return true;
  const bucket = kind === "screen" ? acl.screens : acl.reports;
  return (bucket?.[key] ?? []).includes(activity);
}

export const canScreen = (
  me: Me | null,
  screen: string,
  activity: "read" | "write" | "delete" = "read"
) => canAcl(me, "screen", screen, activity);

export const canReport = (
  me: Me | null,
  reportId: string,
  activity: "read" | "write" | "delete" = "read"
) => canAcl(me, "report", reportId, activity);
