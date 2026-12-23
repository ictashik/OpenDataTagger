/** The two views of a project's columns. */
import { NavLink } from "react-router";
import { cn } from "@/lib/cn";

export function ViewSwitch({ projectId }: { projectId: string }) {
  const list = `/projects/${projectId}/columns`;
  return (
    <nav aria-label="Column views" className="flex gap-px rounded-md border border-line p-px">
      {[
        { to: list, label: "List" },
        { to: `${list}/graph`, label: "Graph" },
      ].map(({ to, label }) => (
        <NavLink
          key={to}
          to={to}
          end
          className={({ isActive }) =>
            cn("rounded px-2 py-0.5", isActive ? "bg-panel text-ink" : "text-muted hover:text-ink")
          }
        >
          {label}
        </NavLink>
      ))}
    </nav>
  );
}
