import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";

export default function FleetPage() {
  return (
    <Page title="Fleet">
      <NotBuilt task="T25">Hosts and machines: add, probe, trust and drain.</NotBuilt>
    </Page>
  );
}
