import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";

export default function RunsPage() {
  return (
    <Page title="Runs">
      <NotBuilt task="T22">Past and current runs. Start a sample or a full run, and see which machines can take it.</NotBuilt>
    </Page>
  );
}
