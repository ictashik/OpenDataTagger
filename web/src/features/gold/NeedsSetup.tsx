/** Gold and the Arena need data and at least one output column first. */
import { Link } from "react-router";
import { EmptyState } from "@/components/states";

export function NeedsSetup({ projectId, hasData }: { projectId: string; hasData: boolean }) {
  return hasData ? (
    <EmptyState title="This project has no output column yet">
      <Link to={`/projects/${projectId}/columns`} className="underline">
        Add a column
      </Link>{" "}
      to say what should be answered.
    </EmptyState>
  ) : (
    <EmptyState title="This project has no data yet">
      <Link to={`/projects/${projectId}/data`} className="underline">
        Add a data file
      </Link>{" "}
      first.
    </EmptyState>
  );
}
