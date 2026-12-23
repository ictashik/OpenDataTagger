import { useState, type ReactNode } from "react";
import { InlineError } from "@/components/states";
import { DataTable, type Column } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import {
  isActive,
  useDelete,
  useJobSeen,
  usePull,
  type HostModel,
  type HostModels,
  type PullJob,
} from "./data";
import { formatBytes, formatMemory } from "./format";

const KINDS: Record<HostModel["kind"], string> = {
  chat: "chat",
  embedding: "embeddings",
  image: "image",
  lora: "LoRA",
};

const rowKey = (model: HostModel) => `${model.kind}:${model.name}`;

function NameCell({ model }: { model: HostModel }) {
  return (
    <div className="max-w-[60ch] break-words">
      <span className="font-semibold break-all">{model.name}</span>
      {model.label !== model.name && <span className="text-muted"> · {model.label}</span>}
      {model.notes && <p className="font-sans text-muted">{model.notes}</p>}
      {model.blocked && <p className="text-attention">! {model.blocked}</p>}
    </div>
  );
}

const nameColumn: Column<HostModel> = {
  id: "name",
  header: "Model",
  cell: (model) => <NameCell model={model} />,
};
const kindColumn: Column<HostModel> = {
  id: "kind",
  header: "Kind",
  cell: (model) => KINDS[model.kind],
};
const sizeColumn: Column<HostModel> = {
  id: "size",
  header: "Size",
  numeric: true,
  cell: (model) => <span className="whitespace-nowrap">{formatBytes(model.size_bytes)}</span>,
};

function Fit({ model }: { model: HostModel }) {
  const needs = model.min_memory_mb ? `needs ${formatMemory(model.min_memory_mb)}` : "";
  let word: ReactNode = "—";
  if (model.fit === "gpu") word = <span className="text-accent">✓ fits the GPU</span>;
  if (model.fit === "slow") word = <span className="text-muted">○ fits in memory, slow</span>;
  if (model.fit === "no") word = <span className="text-attention">! too big</span>;
  return (
    <div className="whitespace-nowrap">
      {word}
      {needs && <p className="text-muted">{needs}</p>}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="grid content-start gap-1">
      <h2 className="font-sans font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function Installed({
  hostId,
  hostName,
  listing,
}: {
  hostId: string;
  hostName: string;
  listing: HostModels;
}) {
  const [removing, setRemoving] = useState<HostModel | null>(null);
  const remove = useDelete(hostId);
  const columns: Column<HostModel>[] = [
    nameColumn,
    kindColumn,
    sizeColumn,
    {
      id: "details",
      header: "Details",
      cell: (model) =>
        [model.family, model.parameter_size, model.quantization].filter(Boolean).join(" · ") ||
        "—",
    },
  ];
  if (listing.can_delete) {
    columns.push({
      id: "actions",
      header: "Actions",
      cell: (model) => (
        <Button
          size="sm"
          variant="danger"
          aria-label={`Delete ${model.name}`}
          onClick={() => {
            remove.reset();
            setRemoving(model);
          }}
        >
          Delete…
        </Button>
      ),
    });
  }
  return (
    <Section title={`On ${hostName}`}>
      <DataTable
        label={`On ${hostName}`}
        columns={columns}
        rows={listing.models.filter((model) => model.installed)}
        rowKey={rowKey}
        empty={<p className="text-muted">No model is here yet.</p>}
      />
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent
          title={`Delete ${removing?.name} from ${hostName}?`}
          description="Its files are removed from that computer. A run that needs it waits until a machine has it again."
        >
          <InlineError error={remove.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setRemoving(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() =>
                removing && remove.mutate(removing.name, { onSuccess: () => setRemoving(null) })
              }
            >
              {remove.isPending ? "Deleting…" : "Delete model"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </Section>
  );
}

/** A download under way, said where it was asked for. */
function Going({ hostId, job }: { hostId: string; job: PullJob }) {
  const seen = useJobSeen(hostId, job);
  return (
    <span className="whitespace-nowrap text-working tabular-nums">
      ● downloading{seen.percent !== null && ` ${Math.floor(seen.percent)} %`}
    </span>
  );
}

export function Available({
  hostId,
  listing,
  onNeedsToken,
}: {
  hostId: string;
  listing: HostModels;
  /** A gated repository: the form above takes the token. */
  onNeedsToken: (model: HostModel) => void;
}) {
  const pull = usePull(hostId);
  const rows = listing.models.filter((model) => !model.installed);
  if (rows.length === 0) return null;
  const image = listing.kind === "sd";
  const verb = image ? "Download" : "Pull";
  const going = new Map(listing.jobs.filter(isActive).map((job) => [job.name, job]));
  const action = (model: HostModel) => {
    if (model.blocked) return "—";
    const job = going.get(model.name);
    if (job) return <Going hostId={hostId} job={job} />;
    if (model.gated) {
      return (
        <Button
          size="sm"
          aria-label={`${verb} ${model.name} with a token`}
          onClick={() => onNeedsToken(model)}
        >
          With a token…
        </Button>
      );
    }
    return (
      <Button
        size="sm"
        aria-label={`${verb} ${model.name}`}
        disabled={pull.isPending}
        onClick={() =>
          pull.mutate({ name: model.name, kind: model.kind === "lora" ? "lora" : "model" })
        }
      >
        {verb}
      </Button>
    );
  };
  return (
    <Section title="Can be added">
      <InlineError error={pull.error} />
      <DataTable
        label="Can be added"
        columns={[
          nameColumn,
          kindColumn,
          sizeColumn,
          { id: "fit", header: "This machine", cell: (model) => <Fit model={model} /> },
          { id: "actions", header: "Actions", cell: action },
        ]}
        rows={rows}
        rowKey={rowKey}
      />
    </Section>
  );
}
