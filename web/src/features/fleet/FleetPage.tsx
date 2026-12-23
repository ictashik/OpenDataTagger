import { Page } from "@/components/page";
import { EmptyState, QueryState } from "@/components/states";
import { useHosts } from "./data";
import { AddHost, HostTable } from "./Hosts";
import { MachineTable } from "./MachineTable";

export default function FleetPage() {
  const hosts = useHosts();
  return (
    <Page title="Fleet">
      <p className="max-w-[90ch] font-sans text-muted">
        <strong className="text-ink">Trusted</strong> machines may be sent the rows of your data.
        A machine nobody has trusted is sent nothing. A{" "}
        <strong className="text-ink">drained</strong> machine finishes what it has and takes nothing
        new, as does one outside its <strong className="text-ink">hours</strong>. New hosts start
        untrusted, except Ollama or an image server on this computer.
      </p>
      <QueryState
        query={hosts}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState title="No hosts yet">
            Add the Ollama on this computer, or your router, below.
          </EmptyState>
        }
      >
        {(list) => (
          <>
            <h2 className="font-sans font-semibold">Machines</h2>
            {list.some((host) => host.machines.length > 0) ? (
              <>
                {!list.some((h) => h.machines.some((m) => m.trusted)) && (
                  <p className="text-attention">
                    No machine is trusted, so runs wait. Trust one to start work.
                  </p>
                )}
                <MachineTable hosts={list} />
              </>
            ) : (
              <p className="text-muted">No host has answered yet. Probe one to find its machines.</p>
            )}
            <h2 className="font-sans font-semibold">Hosts</h2>
            <HostTable hosts={list} />
          </>
        )}
      </QueryState>
      <AddHost />
    </Page>
  );
}
