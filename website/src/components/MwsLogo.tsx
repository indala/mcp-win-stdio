import { useId } from "react";

export function MwsLogo({ className = "h-8 w-8" }: { className?: string }) {
  const gradId = useId();
  return (
    <svg
      viewBox="0 0 36 36"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0284c7" />
          <stop offset="100%" stopColor="#059669" />
        </linearGradient>
      </defs>
      <rect width="36" height="36" rx="10" fill={`url(#${gradId})`} />
      {/* Hub-and-spoke geometric M / gateway mark */}
      <circle cx="11" cy="12" r="2.6" fill="white" />
      <circle cx="25" cy="12" r="2.6" fill="white" />
      <circle cx="18" cy="24" r="3" fill="white" />
      <path
        d="M11 12L18 24M25 12L18 24M11 12L18 15.5L25 12"
        stroke="white"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
