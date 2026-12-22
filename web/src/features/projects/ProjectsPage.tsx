import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";

export default function ProjectsPage() {
  return (
    <Page title="Projects">
      <NotBuilt task="T22">Every project with the live state of its runs. Drop a CSV here to create one.</NotBuilt>
    </Page>
  );
}
