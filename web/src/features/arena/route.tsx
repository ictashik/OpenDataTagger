import { lazy } from "react";
import type { Feature } from "@/shell/features";

const ArenaPage = lazy(() => import("./ArenaPage"));
const ArenaReportPage = lazy(() => import("./ArenaReportPage"));

export default {
  routes: [
    { path: "/projects/:projectId/arena", title: "Arena", element: <ArenaPage /> },
    { path: "/projects/:projectId/arena/:arenaId", title: "Arena", element: <ArenaReportPage /> },
  ],
  rail: [{ label: "Arena", project: "arena", order: 20 }],
} satisfies Feature;
