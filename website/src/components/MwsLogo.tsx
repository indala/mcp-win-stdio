export function MwsLogo({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <img
      src="/mws-logo.png"
      alt="mws logo"
      width={36}
      height={36}
      className={`rounded-[22%] object-cover ${className}`}
    />
  );
}
