import { NavLink, useLocation, useParams } from "react-router";
import { useShellSlots } from "@/components/shell-slots";
import { cn } from "@/lib/cn";
import { featureRail } from "./features";

interface Item {
  to: string;
  label: string;
  end?: boolean;
  /** Also current while the path starts with this. */
  alsoUnder?: string;
  count?: number;
}

function RailLink({ to, label, end, alsoUnder, count }: Item) {
  const { pathname } = useLocation();
  const under = alsoUnder !== undefined && pathname.startsWith(alsoUnder);
  return (
    <li>
      <NavLink
        to={to}
        end={end}
        aria-current={under ? "page" : undefined}
        className={({ isActive }) =>
          cn(
            "flex items-center justify-between gap-2 rounded-[5px] px-2 py-1 text-muted hover:text-ink",
            // A filled container with a full border: a one-sided bar reads as a glitch on a rounded item (#86).
            (isActive || under) && "bg-panel text-ink shadow-[inset_0_0_0_1px_var(--accent)]",
          )
        }
      >
        {label}
        {!!count && <span className="text-attention">{count}</span>}
      </NavLink>
    </li>
  );
}

export function Rail() {
  const project = useShellSlots()?.project;
  const { projectId } = useParams();
  // The run screen has no project in its URL; it names one with useShellProject.
  const id = projectId ?? project?.id;

  return (
    <nav aria-label="Main" className="overflow-auto border-r border-line px-1.5 py-2">
      {id && (
        <ul aria-label="Project" className="mb-2 grid gap-px border-b border-line pb-2">
          <RailLink to={`/projects/${id}/data`} label="Data" />
          <RailLink to={`/projects/${id}/columns`} label="Columns" />
          <RailLink to={`/projects/${id}/runs`} label="Runs" alsoUnder="/runs/" />
          <RailLink to={`/projects/${id}/review`} label="Review" count={project?.reviewCount} />
          {featureRail.map(
            (entry) =>
              "project" in entry && (
                <RailLink
                  key={entry.label}
                  to={`/projects/${id}/${entry.project}`}
                  label={entry.label}
                />
              ),
          )}
        </ul>
      )}
      <ul className="grid gap-px">
        <RailLink to="/projects" label="Projects" end />
        <RailLink to="/fleet" label="Fleet" />
        <RailLink to="/models" label="Models" />
        {featureRail.map(
          (entry) => "to" in entry && <RailLink key={entry.label} to={entry.to} label={entry.label} />,
        )}
      </ul>
    </nav>
  );
}
