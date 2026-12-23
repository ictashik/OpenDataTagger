import { lazy } from "react";
import type { Feature } from "@/shell/features";

const ReferencesPage = lazy(() => import("./ReferencesPage"));

export default {
  routes: [
    {
      path: "/projects/:projectId/references",
      title: "References",
      element: <ReferencesPage />,
    },
  ],
  rail: [{ label: "References", project: "references", order: 5 }],
} satisfies Feature;
