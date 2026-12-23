import { lazy } from "react";
import type { Feature } from "@/shell/features";

const GraphPage = lazy(() => import("./GraphPage"));

/** Under /columns, so that the rail keeps "Columns" current: the same columns. */
export default {
  routes: [{ path: "/projects/:projectId/columns/graph", title: "Graph", element: <GraphPage /> }],
} satisfies Feature;
