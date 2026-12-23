import { Smartphone } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link } from "react-router";
import { useShellSlots } from "@/components/shell-slots";
import { Button } from "@/components/ui/button";
import { NotifyButton } from "@/features/notify/NotifyButton";
import { ThemeSwitch } from "@/theme/ThemeSwitch";
import { useScreenTitle } from "./useScreenTitle";

const ConnectPhoneDialog = lazy(() => import("@/features/phone/ConnectPhoneDialog"));

export function TopBar() {
  const slots = useShellSlots();
  const title = useScreenTitle();
  const [connecting, setConnecting] = useState(false);
  const project = slots?.project;

  return (
    <header className="col-span-2 flex items-center gap-3 whitespace-nowrap border-b border-line px-3 py-1.5">
      <Link to="/projects" className="rounded font-semibold text-accent">
        ODT
      </Link>
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5">
        {project && (
          <>
            <Link
              to={`/projects/${project.id}/data`}
              title={project.name}
              className="max-w-[22ch] truncate rounded font-semibold"
            >
              {project.name ?? project.id.slice(0, 8)}
            </Link>
            <span aria-hidden className="text-muted">
              /
            </span>
          </>
        )}
        <span className="text-muted">{title}</span>
      </nav>
      {/* Screens portal into this with <TopBarContent>. When it does not fit it
          takes another line, so a button is never cut off. */}
      <div
        ref={slots?.setTopBarNode}
        className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1 p-1 *:shrink-0"
      />
      <NotifyButton />
      <Button
        variant="ghost"
        size="sm"
        title="Connect a phone"
        aria-label="Connect a phone"
        onClick={() => setConnecting(true)}
        className="py-1"
      >
        <Smartphone aria-hidden className="size-3.5" />
      </Button>
      <ThemeSwitch />
      {connecting && (
        <Suspense>
          <ConnectPhoneDialog open onOpenChange={setConnecting} />
        </Suspense>
      )}
    </header>
  );
}
