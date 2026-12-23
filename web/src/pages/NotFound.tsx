import { Link } from "react-router";
import { EmptyState } from "@/components/states";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <EmptyState
      title="No such page"
      action={
        <Button asChild>
          <Link to="/">Go to the start</Link>
        </Button>
      }
    />
  );
}
