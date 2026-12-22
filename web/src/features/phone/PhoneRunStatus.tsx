import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";

export default function PhoneRunStatus() {
  return (
    <Page title="Run status">
      <NotBuilt task="T26">Progress, time left, machines working, and pause, resume, stop and retry.</NotBuilt>
    </Page>
  );
}
