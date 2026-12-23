import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";

const ACCEPT = ".csv,.tsv,.jsonl,.xlsx";

/** A place to drop a data file, with a button for the keyboard and for touch. */
export function FileDrop({
  onFile,
  disabled,
  children,
}: {
  onFile: (file: File) => void;
  disabled?: boolean;
  children: string;
}) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      data-testid="file-drop"
      className={cn(
        "grid justify-items-center gap-2 rounded-lg border border-dashed p-5 text-center font-sans",
        over ? "border-accent bg-accent-soft" : "border-line",
      )}
      onDragOver={(event) => {
        event.preventDefault();
        setOver(!disabled);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        const file = event.dataTransfer.files[0];
        if (file && !disabled) onFile(file);
      }}
    >
      <p className="font-semibold">{children}</p>
      <p className="text-muted">CSV, TSV, JSONL or XLSX. It stays on this server.</p>
      <Button disabled={disabled} onClick={() => input.current?.click()}>
        Choose a file
      </Button>
      <input
        ref={input}
        type="file"
        accept={ACCEPT}
        aria-label="Data file"
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) onFile(file);
        }}
      />
    </div>
  );
}
