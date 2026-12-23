/** The list behind ⌘K: what this screen offers, and everywhere to go. */
import { useQuery } from "@tanstack/react-query";
import { Command as Cmd } from "cmdk";
import { useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { useShellSlots } from "@/components/shell-slots";
import { InlineError } from "@/components/states";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Kbd } from "@/components/ui/kbd";
import { featureRail } from "@/shell/features";
import { setTheme } from "@/theme/theme";
import { registeredCommands, type Command } from "./registry";

export function PaletteDialog({
  onClose,
  onHelp,
}: {
  onClose: () => void;
  onHelp: () => void;
}) {
  const navigate = useNavigate();
  const project = useShellSlots()?.project;
  const { projectId = project?.id } = useParams();
  const input = useRef<HTMLInputElement>(null);
  // What the screen offered when the palette opened.
  const [here] = useState(registeredCommands);
  const projects = useQuery({
    queryKey: ["cockpit", "projects"],
    queryFn: () => unwrap(api.GET("/api/projects")),
  });

  const go = (id: string, group: string, label: string, to: string): Command => ({
    id,
    group,
    label,
    run: () => void navigate(to),
  });
  const commands: Command[] = [
    ...here,
    ...(projectId
      ? (["data", "columns", "runs", "review"] as const).map((screen) =>
          go(
            `screen-${screen}`,
            "This project",
            `Go to ${screen[0].toUpperCase()}${screen.slice(1)}`,
            `/projects/${projectId}/${screen}`,
          ),
        )
      : []),
    ...featureRail.flatMap((entry) => {
      if ("to" in entry) return [go(`rail-${entry.label}`, "Go to", entry.label, entry.to)];
      if (!projectId) return [];
      const to = `/projects/${projectId}/${entry.project}`;
      return [go(`screen-${entry.project}`, "This project", `Go to ${entry.label}`, to)];
    }),
    go("projects", "Go to", "Projects", "/projects"),
    go("fleet", "Go to", "Fleet", "/fleet"),
    go("models", "Go to", "Models", "/models"),
    ...(projects.data ?? []).flatMap((p) => [
      go(`project-${p.id}`, "Projects", `Open ${p.name}`, `/projects/${p.id}/data`),
      ...(p.latest_run
        ? [
            go(
              `run-${p.latest_run.id}`,
              "Runs",
              `Open run ${p.latest_run.number} of ${p.name}`,
              `/runs/${p.latest_run.id}`,
            ),
          ]
        : []),
    ]),
    { id: "theme-light", group: "Theme", label: "Light theme", run: () => setTheme("light") },
    { id: "theme-dark", group: "Theme", label: "Dark theme", run: () => setTheme("dark") },
    { id: "theme-system", group: "Theme", label: "System theme", run: () => setTheme("system") },
    { id: "help", group: "Help", label: "Keyboard shortcuts", keys: "?", run: onHelp },
  ];
  const groups = [...new Set(commands.map((command) => command.group))];

  const choose = (command: Command) => {
    onClose();
    // After the dialog has closed and given the focus back (it does that on a timer).
    setTimeout(command.run, 30);
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        title="Commands"
        className="top-[20%] max-w-lg translate-y-0"
        // Typing goes to the search box, not to the close button before it.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          input.current?.focus();
        }}
      >
        <Cmd label="Commands" loop className="grid gap-2">
          <Cmd.Input
            ref={input}
            placeholder="Type a command or a project…"
            className="w-full rounded-md border border-line bg-bg px-2.5 py-1.5"
          />
          <Cmd.List className="max-h-[50dvh] overflow-auto">
            <Cmd.Empty className="p-3 text-center text-muted">Nothing matches.</Cmd.Empty>
            {groups.map((group) => (
              <Cmd.Group
                key={group}
                heading={group}
                className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:text-muted"
              >
                {commands
                  .filter((command) => command.group === group)
                  .map((command) => (
                    <Cmd.Item
                      key={command.id}
                      value={`${command.id} ${command.label}`}
                      keywords={[command.label, group]}
                      onSelect={() => choose(command)}
                      className="flex cursor-pointer items-center justify-between gap-3 rounded-md px-2 py-1 data-[selected=true]:bg-accent-soft"
                    >
                      {command.label}
                      {command.keys && <Kbd>{command.keys}</Kbd>}
                    </Cmd.Item>
                  ))}
              </Cmd.Group>
            ))}
          </Cmd.List>
          <InlineError error={projects.error} />
        </Cmd>
      </DialogContent>
    </Dialog>
  );
}
