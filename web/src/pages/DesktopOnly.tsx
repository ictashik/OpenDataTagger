import { Link } from "react-router";
import { EmptyState } from "@/components/states";
import { Button } from "@/components/ui/button";

export default function DesktopOnly() {
  return (
    <EmptyState
      title="Open on a computer to edit"
      action={
        <Button asChild>
          <Link to="/runs">See runs</Link>
        </Button>
      }
    >
      A phone shows the status of runs. Data, columns and machines need a larger screen.
    </EmptyState>
  );
}
