import { AlertTriangle, Info, SlidersHorizontal } from "lucide-react";

interface ConditionalNoteProps {
  condition: string;
  detail: string;
  variant?: "conditional" | "warning" | "info";
}

export function ConditionalNote({
  condition,
  detail,
  variant = "conditional",
}: ConditionalNoteProps) {
  const Icon =
    variant === "warning"
      ? AlertTriangle
      : variant === "info"
        ? Info
        : SlidersHorizontal;

  const style =
    variant === "warning"
      ? {
          borderColor: "color-mix(in srgb, var(--signal) 45%, var(--border))",
          backgroundColor: "color-mix(in srgb, var(--signal) 10%, var(--surface))",
          iconColor: "var(--signal)",
        }
      : variant === "info"
        ? {
            borderColor: "var(--border)",
            backgroundColor: "var(--surface-subtle)",
            iconColor: "var(--accent-text)",
          }
        : {
            borderColor: "var(--accent-border)",
            backgroundColor: "var(--accent-soft)",
            iconColor: "var(--accent-text)",
          };

  return (
    <div
      className="flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs leading-relaxed"
      style={{
        borderColor: style.borderColor,
        backgroundColor: style.backgroundColor,
      }}
    >
      <Icon
        className="mt-0.5 h-4 w-4 shrink-0"
        style={{ color: style.iconColor }}
        aria-hidden="true"
      />
      <div className="min-w-0">
        <p className="font-mono text-[11px] font-semibold" style={{ color: "var(--text)" }}>
          {condition}
        </p>
        <p className="mt-0.5" style={{ color: "var(--text-secondary)" }}>
          {detail}
        </p>
      </div>
    </div>
  );
}
