import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { keys, uploadDataset } from "./data";
import { FileDrop } from "./FileDrop";

const nameFrom = (filename: string) => filename.replace(/\.[^.]+$/, "").slice(0, 200) || "Untitled";

/** Drop a file, name the project, and it exists with its data in one step. */
export function NewProject() {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const create = useMutation({
    mutationFn: async ({ file, name }: { file: File; name: string }) => {
      const project = await unwrap(api.POST("/api/projects", { body: { name, mode: "text" } }));
      try {
        await uploadDataset(project.id, file);
      } catch (error) {
        // Without its data the project is only litter; take it back.
        await api
          .DELETE("/api/projects/{project_id}", { params: { path: { project_id: project.id } } })
          .catch(() => undefined);
        throw error;
      }
      return project;
    },
    onSuccess: (project) => navigate(`/projects/${project.id}/data`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.projects }),
  });

  const choose = (chosen: File) => {
    create.reset();
    setFile(chosen);
    setName(nameFrom(chosen.name));
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (file && name.trim()) create.mutate({ file, name: name.trim() });
  };

  return (
    <section aria-label="New project" className="grid gap-2">
      <FileDrop onFile={choose} disabled={create.isPending}>
        Drop a data file here to start a project
      </FileDrop>
      {file && (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <div className="min-w-64 flex-1">
            <Field label="Project name" hint={`File: ${file.name}`}>
              {(control) => (
                <Input {...control} value={name} onChange={(e) => setName(e.target.value)} />
              )}
            </Field>
          </div>
          <Button type="submit" variant="primary" disabled={create.isPending || !name.trim()}>
            {create.isPending ? "Uploading…" : "Create project"}
          </Button>
          <Button variant="ghost" onClick={() => setFile(null)} disabled={create.isPending}>
            Cancel
          </Button>
        </form>
      )}
      <InlineError error={create.error} />
    </section>
  );
}
