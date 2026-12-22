import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";

export default function ModelsPage() {
  return (
    <Page title="Models">
      <NotBuilt task="T47">Which models your machines can serve.</NotBuilt>
    </Page>
  );
}
