"use client";

import { motion } from "motion/react";
import { Bot, User } from "lucide-react";
import { useViewMode, type ViewMode } from "@/components/ViewModeProvider";

interface PerspectiveToggleProps {
  /** Unique layoutId prefix so multiple toggles on one page animate independently. */
  layoutId?: string;
  /** Compact variant for tight containers like the sidebar header. */
  compact?: boolean;
  /** Optional controlled mode for local overrides inside DualViewBlock. */
  value?: ViewMode;
  onChange?: (next: ViewMode) => void;
  label?: string;
  className?: string;
}

const OPTIONS: { id: ViewMode; label: string; shortLabel: string; hint: string; icon: typeof User }[] = [
  {
    id: "user",
    label: "User View",
    shortLabel: "User",
    hint: "Interactive menus & human-readable terminal walkthroughs",
    icon: User,
  },
  {
    id: "agent",
    label: "Agent View",
    shortLabel: "Agent",
    hint: "Non-interactive flags, structured outputs & error references",
    icon: Bot,
  },
];

export function PerspectiveToggle({
  layoutId = "perspective-toggle",
  compact = false,
  value,
  onChange,
  label = "Documentation perspective",
  className = "",
}: PerspectiveToggleProps) {
  const ctx = useViewMode();
  const active = value ?? ctx.mode;
  const handleSelect = onChange ?? ctx.setMode;

  return (
    <div
      role="tablist"
      aria-label={label}
      className={`inline-flex items-center rounded-xl border p-0.5 ${
        compact ? "w-full" : ""
      } ${className}`}
      style={{
        backgroundColor: "var(--surface-subtle)",
        borderColor: "var(--border)",
      }}
    >
      {OPTIONS.map((opt) => {
        const isActive = active === opt.id;
        const Icon = opt.icon;
        return (
          <button
            key={opt.id}
            type="button"
            role="tab"
            aria-selected={isActive}
            title={opt.hint}
            onClick={() => handleSelect(opt.id)}
            className={`relative inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 ${
              compact ? "flex-1 px-2 py-1.5 text-[11px]" : "px-3 py-1.5 text-xs"
            }`}
            style={{
              color: isActive ? "var(--accent-text)" : "var(--text-muted)",
              outlineColor: "var(--accent-brand)",
            }}
          >
            {isActive && (
              <motion.span
                layoutId={`${layoutId}-pill`}
                transition={{ type: "spring", stiffness: 460, damping: 36 }}
                className="absolute inset-0 rounded-lg border shadow-xs"
                style={{
                  backgroundColor: "var(--surface)",
                  borderColor: "var(--accent-border)",
                }}
              />
            )}
            <Icon className="relative z-10 h-3.5 w-3.5 shrink-0" />
            <span className="relative z-10 whitespace-nowrap">
              {compact ? opt.shortLabel : opt.label}
            </span>
          </button>
        );
      })}
    </div>
  );
}
