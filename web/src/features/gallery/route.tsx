import { lazy } from "react";
import type { Feature } from "@/shell/features";

const GalleryPage = lazy(() => import("./GalleryPage"));

export default {
  routes: [
    { path: "/gallery", title: "Gallery", element: <GalleryPage /> },
    { path: "/projects/:projectId/gallery", title: "Gallery", element: <GalleryPage /> },
  ],
  rail: [
    { label: "Gallery", project: "gallery", order: 10 },
    { label: "All images", to: "/gallery", order: 10 },
  ],
} satisfies Feature;
