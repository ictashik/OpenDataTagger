export function Kbd({ children }: { children: string }) {
  return (
    <kbd className="rounded-[3px] border border-line px-1 font-mono text-[10px] font-normal text-muted">
      {children}
    </kbd>
  );
}
