import { lazy } from "react";
import type { Feature } from "@/shell/features";

const GoldPage = lazy(() => import("./GoldPage"));

export default {
  routes: [{ path: "/projects/:projectId/gold", title: "Gold", element: <GoldPage /> }],
  rail: [{ label: "Gold", project: "gold", order: 10 }],
} satisfies Feature;
