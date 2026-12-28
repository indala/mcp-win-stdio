"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { usePathname } from "next/navigation";

export type ViewMode = "user" | "agent";

const STORAGE_KEY = "mws-view-mode";

function isValidViewMode(value: string | null | undefined): value is ViewMode {
  return value === "user" || value === "agent";
}

export function getDefaultViewForPath(pathname: string): ViewMode {
  if (
    pathname.startsWith("/docs/servers/") ||
    pathname === "/docs/demos" ||
    pathname.startsWith("/docs/demos/")
  ) {
    return "agent";
  }
  return "user";
}

interface ViewModeContextValue {
  mode: ViewMode;
  setMode: (next: ViewMode) => void;
  toggleMode: () => void;
  hasExplicitPreference: boolean;
}

const ViewModeContext = createContext<ViewModeContextValue | null>(null);

export function ViewModeProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || "/";
  const routeDefault = getDefaultViewForPath(pathname);

  // Initialize with route default for SSR-safe first paint (no hydration mismatch).
  const [explicitMode, setExplicitMode] = useState<ViewMode | null>(null);
  const [hydrated, setHydrated] = useState(false);

  // On mount, read ?view= first, then localStorage("mws-view-mode").
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const fromUrl = params.get("view");
      if (isValidViewMode(fromUrl)) {
        setExplicitMode(fromUrl);
        window.localStorage.setItem(STORAGE_KEY, fromUrl);
        setHydrated(true);
        return;
      }

      const fromStorage = window.localStorage.getItem(STORAGE_KEY);
      if (isValidViewMode(fromStorage)) {
        setExplicitMode(fromStorage);
      }
    } catch {
      // Ignore storage/URL access errors in restricted browsing contexts.
    }
    setHydrated(true);
  }, []);

  const syncUrlOnDocs = useCallback(
    (next: ViewMode) => {
      if (!pathname.startsWith("/docs")) return;
      try {
        const url = new URL(window.location.href);
        if (url.searchParams.get("view") === next) return;
        url.searchParams.set("view", next);
        window.history.replaceState(
          window.history.state,
          "",
          `${url.pathname}${url.search}${url.hash}`
        );
      } catch {
        // Ignore history errors.
      }
    },
    [pathname]
  );

  const setMode = useCallback(
    (next: ViewMode) => {
      setExplicitMode(next);
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch {
        // Ignore storage errors.
      }
      syncUrlOnDocs(next);
    },
    [syncUrlOnDocs]
  );

  const effectiveMode: ViewMode = hydrated && explicitMode ? explicitMode : routeDefault;

  const toggleMode = useCallback(() => {
    setMode(effectiveMode === "user" ? "agent" : "user");
  }, [effectiveMode, setMode]);

  const value = useMemo<ViewModeContextValue>(
    () => ({
      mode: effectiveMode,
      setMode,
      toggleMode,
      hasExplicitPreference: explicitMode !== null,
    }),
    [effectiveMode, setMode, toggleMode, explicitMode]
  );

  return <ViewModeContext.Provider value={value}>{children}</ViewModeContext.Provider>;
}

export function useViewMode(): ViewModeContextValue {
  const ctx = useContext(ViewModeContext);
  if (!ctx) {
    return {
      mode: "user",
      setMode: () => {},
      toggleMode: () => {},
      hasExplicitPreference: false,
    };
  }
  return ctx;
}
