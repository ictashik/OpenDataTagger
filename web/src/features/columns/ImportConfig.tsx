/** Adds the output columns of a v1 config file to a project that exists. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { useLocation } from "react-router";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { keys, uploadConfig } from "@/features/projects/data";
import { SchemaLink } from "@/features/projects/SchemaLink";

export function ImportConfig({ projectId }: { projectId: string }) {
  const input = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();
  // What the import that made this project had to say.
  const arrived = (useLocation().state as { warnings?: string[] } | null)?.warnings;
  const upload = useMutation({
    mutationFn: (file: File) => uploadConfig(projectId, file),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.project(projectId) }),
  });
  const warnings = upload.data?.warnings ?? (upload.isIdle ? arrived : undefined) ?? [];
  const added = upload.data?.columns.length;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Button disabled={upload.isPending} onClick={() => input.current?.click()}>
        {upload.isPending ? "Importing…" : "Import config…"}
      </Button>
      <input
        ref={input}
        type="file"
        accept=".csv,.xlsx"
        aria-label="Config file"
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) upload.mutate(file);
        }}
      />
      <span className="text-muted">
        <SchemaLink />
      </span>
      {added !== undefined && (
        <span role="status">
          Added {added} {added === 1 ? "column" : "columns"}.
        </span>
      )}
      {warnings.length > 0 && (
        <ul aria-label="Import warnings" className="basis-full text-attention">
          {warnings.map((warning) => (
            <li key={warning}>! {warning}</li>
          ))}
        </ul>
      )}
      <InlineError error={upload.error} />
    </div>
  );
}
