"use client";

import { useEffect, useId, useState } from "react";
import { useViewMode, type ViewMode } from "@/components/ViewModeProvider";
import { PerspectiveToggle } from "@/components/PerspectiveToggle";

interface DualViewBlockProps {
  user: React.ReactNode;
  agent: React.ReactNode;
  /** Optional local toggle so a reader can peek at the other mode without flipping globally. */
  allowLocalToggle?: boolean;
  /** Optional heading displayed beside the local toggle. */
  title?: string;
  className?: string;
}

export function DualViewBlock({
  user,
  agent,
  allowLocalToggle = false,
  title,
  className = "",
}: DualViewBlockProps) {
  const { mode: globalMode } = useViewMode();
  const [localOverride, setLocalOverride] = useState<ViewMode | null>(null);
  const toggleId = useId();

  // Reset any local override whenever the global perspective changes.
  useEffect(() => {
    setLocalOverride(null);
  }, [globalMode]);

  const activeMode = localOverride ?? globalMode;

  return (
    <div className={`space-y-3 ${className}`} data-view-mode={activeMode}>
      {(allowLocalToggle || title) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {title ? (
            <h3 className="text-sm font-semibold" style={{ color: "var(--text)" }}>
              {title}
            </h3>
          ) : (
            <span />
          )}
          {allowLocalToggle && (
            <PerspectiveToggle
              layoutId={`local-${toggleId}`}
              value={activeMode}
              onChange={(next) => setLocalOverride(next)}
              compact={false}
              label={title ? `Perspective for ${title}` : "Section perspective"}
            />
          )}
        </div>
      )}
      <div role="tabpanel" aria-label={activeMode === "user" ? "User view content" : "Agent view content"}>
        {activeMode === "user" ? user : agent}
      </div>
    </div>
  );
}
