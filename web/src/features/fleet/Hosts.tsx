import { useState, type FormEvent } from "react";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { DataTable } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { patchHost, probeHost, useFleetMutation, type Host, type Kind } from "./data";

const URL_HINT: Record<Kind, string> = {
  ollama: "For Ollama on this computer: http://127.0.0.1:11434",
  router: "The address of the fleet router.",
  sd: "For the image server on this computer: http://127.0.0.1:7860",
};

/** Adds the host, then probes it to find its machines. */
export function AddHost() {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Kind>("ollama");
  const [url, setUrl] = useState("");
  const [slots, setSlots] = useState("1");
  const add = useFleetMutation(async () => {
    const host = await unwrap(
      api.POST("/api/hosts", {
        body: { name: name.trim(), kind, base_url: url.trim(), max_concurrency: Number(slots) },
      }),
    );
    return probeHost(host.id);
  });
  const valid = name.trim() && url.trim() && Number.isInteger(Number(slots)) && Number(slots) >= 1;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!valid || add.isPending) return;
    add.mutate(undefined, {
      onSuccess: () => {
        setName("");
        setUrl("");
      },
    });
  };
  return (
    <form
      aria-label="Add a host"
      onSubmit={submit}
      className="grid gap-2 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">Add a host</h2>
      <div className="grid items-start gap-2 sm:grid-cols-[1fr_10rem_2fr_6rem]">
        <Field label="Host name">
          {(control) => (
            <Input {...control} value={name} onChange={(e) => setName(e.target.value)} />
          )}
        </Field>
        <Field label="Kind">
          {(control) => (
            <Select {...control} value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
              <option value="ollama">Ollama</option>
              <option value="router">router</option>
              <option value="sd">image server</option>
            </Select>
          )}
        </Field>
        <Field label="Address" hint={URL_HINT[kind]}>
          {(control) => (
            <Input
              {...control}
              placeholder="http://"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          )}
        </Field>
        <Field label="At once">
          {(control) => (
            <Input
              {...control}
              type="number"
              min={1}
              value={slots}
              onChange={(e) => setSlots(e.target.value)}
            />
          )}
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" disabled={!valid || add.isPending}>
          {add.isPending ? "Adding and probing…" : "Add and probe"}
        </Button>
        <InlineError error={add.error} />
        {add.data && !add.data.ok && (
          <p role="alert" className="text-failed">
            ✕ {add.data.host.name} was added but did not answer: {add.data.error}
          </p>
        )}
        {add.data?.ok && (
          <p role="status" className="text-accent">
            ✓ {add.data.host.name} answered: {add.data.host.machines.length} machine(s)
          </p>
        )}
      </div>
    </form>
  );
}

function EditHost({ host, onDone }: { host: Host; onDone: () => void }) {
  const [url, setUrl] = useState(host.base_url);
  const [slots, setSlots] = useState(String(host.max_concurrency));
  const save = useFleetMutation(() =>
    patchHost(host.id, { base_url: url.trim(), max_concurrency: Number(slots) }),
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate(undefined, { onSuccess: onDone });
  };
  return (
    <form onSubmit={submit} className="grid gap-3">
      <Field
        label="Address"
        hint="A new address that is not on this computer removes the trust of its machines."
      >
        {(control) => <Input {...control} value={url} onChange={(e) => setUrl(e.target.value)} />}
      </Field>
      <Field label="Requests at once">
        {(control) => (
          <Input
            {...control}
            type="number"
            min={1}
            value={slots}
            onChange={(e) => setSlots(e.target.value)}
          />
        )}
      </Field>
      <InlineError error={save.error} />
      <div className="flex justify-end gap-2">
        <Button onClick={onDone}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={save.isPending}>
          Save
        </Button>
      </div>
    </form>
  );
}

export function HostTable({ hosts }: { hosts: Host[] }) {
  const [editing, setEditing] = useState<Host | null>(null);
  const [removing, setRemoving] = useState<Host | null>(null);
  const probe = useFleetMutation(probeHost);
  const enable = useFleetMutation(({ id, enabled }: { id: string; enabled: boolean }) =>
    patchHost(id, { enabled }),
  );
  const remove = useFleetMutation((id: string) =>
    api.DELETE("/api/hosts/{host_id}", { params: { path: { host_id: id } } }),
  );
  return (
    <>
      <InlineError error={probe.error ?? enable.error} />
      <DataTable
        label="Hosts"
        rows={hosts}
        rowKey={(host) => host.id}
        columns={[
          {
            id: "name",
            header: "Host",
            cell: (host) => <span className="font-semibold">{host.name}</span>,
          },
          { id: "kind", header: "Kind", cell: (host) => host.kind },
          {
            id: "url",
            header: "Address",
            cell: (host) => <div className="max-w-[48ch] break-all">{host.base_url}</div>,
          },
          { id: "slots", header: "At once", numeric: true, cell: (h) => h.max_concurrency },
          {
            id: "state",
            header: "Last probe",
            cell: (host) => {
              const result = probe.data?.host.id === host.id ? probe.data : null;
              if (probe.isPending && probe.variables === host.id) return "probing…";
              if (result && !result.ok) {
                return <div className="max-w-[40ch] text-failed">✕ {result.error}</div>;
              }
              if (result) return <span className="text-accent">✓ answered</span>;
              if (host.machines.length === 0) {
                return <span className="text-attention">never answered</span>;
              }
              return <span className="text-muted">{host.machines.length} machine(s)</span>;
            },
          },
          {
            id: "actions",
            header: "Actions",
            cell: (host) => (
              <span className="flex gap-1 whitespace-nowrap">
                <Button
                  size="sm"
                  aria-label={`Probe ${host.name}`}
                  disabled={probe.isPending}
                  onClick={() => probe.mutate(host.id)}
                >
                  Probe
                </Button>
                <Button
                  size="sm"
                  aria-label={`${host.enabled ? "Disable" : "Enable"} ${host.name}`}
                  disabled={enable.isPending}
                  onClick={() => enable.mutate({ id: host.id, enabled: !host.enabled })}
                >
                  {host.enabled ? "Disable" : "Enable"}
                </Button>
                <Button size="sm" aria-label={`Edit ${host.name}`} onClick={() => setEditing(host)}>
                  Edit…
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  aria-label={`Remove ${host.name}`}
                  onClick={() => setRemoving(host)}
                >
                  Remove…
                </Button>
              </span>
            ),
          },
        ]}
      />
      <Dialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent title={`Edit ${editing?.name}`}>
          {editing && <EditHost host={editing} onDone={() => setEditing(null)} />}
        </DialogContent>
      </Dialog>
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent
          title={`Remove ${removing?.name}?`}
          description="Its machines are forgotten, with their trust. Answers already stored keep their machine names."
        >
          <InlineError error={remove.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setRemoving(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() =>
                removing && remove.mutate(removing.id, { onSuccess: () => setRemoving(null) })
              }
            >
              Remove host
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
