import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/input";

const FORMATS = [
  { format: "csv", label: "CSV" },
  { format: "xlsx", label: "Excel (.xlsx)" },
  { format: "jsonl", label: "JSON lines" },
] as const;

export function ExportDialog({
  runId,
  open,
  onOpenChange,
}: {
  runId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [provenance, setProvenance] = useState(false);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Export this run"
        description="Unfinished and failed cells are left empty."
      >
        <label className="flex items-center gap-2">
          <Checkbox checked={provenance} onChange={(e) => setProvenance(e.target.checked)} />
          Include machine, model, tokens and time for each answer
        </label>
        <div className="flex flex-wrap gap-2">
          {FORMATS.map(({ format, label }) => (
            <Button key={format} asChild>
              {/* A download, not a call: the browser saves what the server sends. */}
              <a
                download
                href={`/api/runs/${encodeURIComponent(runId)}/export?format=${format}&provenance=${provenance ? 1 : 0}`}
              >
                {label}
              </a>
            </Button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
