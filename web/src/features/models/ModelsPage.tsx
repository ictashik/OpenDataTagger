import { useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Page } from "@/components/page";
import { EmptyState, ErrorState, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { useHosts, type Host } from "@/features/fleet/data";
import { cn } from "@/lib/cn";
import { ActivityPanel } from "./ActivityPanel";
import { useHostModels } from "./data";
import { Downloads } from "./Downloads";
import { Available, Installed } from "./ModelTables";
import { PullForm, type Draft } from "./PullForm";
import { SystemCard } from "./SystemCard";

const KINDS: Record<Host["kind"], string> = {
  ollama: "Ollama",
  router: "router",
  sd: "image server",
};

function HostPanel({ host }: { host: Host }) {
  const query = useHostModels(host.id);
  const [draft, setDraft] = useState<Draft>({ name: "", kind: "model" });
  const tokenInput = useRef<HTMLInputElement>(null);
  const image = host.kind === "sd";
  return (
    <div className="grid content-start gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto break-all text-muted">
          {KINDS[host.kind]} at {host.base_url}
        </p>
        <Button size="sm" disabled={query.isFetching} onClick={() => void query.refetch()}>
          {query.isFetching ? "Asking…" : "Refresh"}
        </Button>
      </div>
      <QueryState query={query}>
        {(listing) => (
          <>
            {listing.error && (
              <ErrorState
                title={`${host.name} could not be asked`}
                error={listing.error}
                onRetry={() => void query.refetch()}
              />
            )}
            {(listing.system || image) && (
              <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
                {listing.system && <SystemCard system={listing.system} />}
                {image && <ActivityPanel hostId={host.id} />}
              </div>
            )}
            {host.kind === "ollama" && !listing.system && !listing.error && (
              <p className="font-sans text-muted">
                Ollama does not report the memory or disk of a computer elsewhere.
              </p>
            )}
            {host.kind === "router" && (
              <p className="font-sans text-muted">
                A router's models are managed on the machines behind it.
              </p>
            )}
            <Downloads hostId={host.id} jobs={listing.jobs} />
            {listing.can_pull && (
              <PullForm
                hostId={host.id}
                image={image}
                draft={draft}
                onDraft={setDraft}
                suggestions={listing.models.filter((model) => !model.installed)}
                tokenInput={tokenInput}
              />
            )}
            {!listing.error && (
              <>
                <Installed hostId={host.id} hostName={host.name} listing={listing} />
                <Available
                  hostId={host.id}
                  listing={listing}
                  onNeedsToken={(model) => {
                    setDraft({
                      name: model.name,
                      kind: model.kind === "lora" ? "lora" : "model",
                    });
                    tokenInput.current?.focus();
                  }}
                />
              </>
            )}
          </>
        )}
      </QueryState>
    </div>
  );
}

export default function ModelsPage() {
  const hosts = useHosts();
  const [params] = useSearchParams();
  return (
    <Page title="Models">
      <p className="max-w-[90ch] font-sans text-muted">
        What each host has, and what can be added to it. The files live on the host: ODT only asks
        it to fetch or remove them.
      </p>
      <QueryState
        query={hosts}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState
            title="No hosts yet"
            action={
              <Button asChild>
                <Link to="/fleet">Add one on Fleet</Link>
              </Button>
            }
          />
        }
      >
        {(list) => {
          const current = list.find((host) => host.id === params.get("host")) ?? list[0];
          return (
            <>
              <nav aria-label="Hosts" className="flex flex-wrap gap-1.5">
                {list.map((host) => (
                  <Link
                    key={host.id}
                    to={`?host=${host.id}`}
                    aria-current={host.id === current.id ? "page" : undefined}
                    className={cn(
                      "rounded-md border border-line px-2.5 py-1 text-muted hover:text-ink",
                      host.id === current.id && "border-accent bg-panel text-ink",
                    )}
                  >
                    {host.name} <span className="text-muted">· {KINDS[host.kind]}</span>
                    {!host.enabled && <span className="text-muted"> · disabled</span>}
                  </Link>
                ))}
              </nav>
              <HostPanel key={current.id} host={current} />
            </>
          );
        }}
      </QueryState>
    </Page>
  );
}
