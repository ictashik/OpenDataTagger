import { Monitor, Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";
import { cn } from "@/lib/cn";
import { getTheme, setTheme, subscribeTheme, type Theme } from "./theme";

const CHOICES: { value: Theme; label: string; Icon: typeof Sun }[] = [
  { value: "system", label: "System theme", Icon: Monitor },
  { value: "light", label: "Light theme", Icon: Sun },
  { value: "dark", label: "Dark theme", Icon: Moon },
];

export function ThemeSwitch() {
  const theme = useSyncExternalStore(subscribeTheme, getTheme);
  return (
    <div role="group" aria-label="Theme" className="flex gap-px rounded-md border border-line p-px">
      {CHOICES.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          aria-label={label}
          aria-pressed={theme === value}
          title={label}
          onClick={() => setTheme(value)}
          className={cn(
            "rounded-[5px] p-1 text-muted hover:text-ink",
            theme === value && "bg-panel text-ink shadow-[inset_0_0_0_1px_var(--line)]",
          )}
        >
          <Icon aria-hidden className="size-3.5" />
        </button>
      ))}
    </div>
  );
}
