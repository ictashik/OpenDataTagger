import { useShellSlots } from "@/components/shell-slots";
import { Kbd } from "@/components/ui/kbd";

export function KeyHintBar() {
  const hints = useShellSlots()?.hints ?? [];
  return (
    <footer
      aria-label="Keyboard shortcuts"
      className="col-span-2 flex min-h-6 flex-wrap items-center gap-x-4 gap-y-1 border-t border-line px-3 py-1 text-[11px] text-muted"
    >
      {hints.map(({ keys, label }) => (
        <span key={`${keys} ${label}`} className="whitespace-nowrap">
          <Kbd>{keys}</Kbd> {label}
        </span>
      ))}
    </footer>
  );
}
