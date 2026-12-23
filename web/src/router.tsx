/**
 * Every screen has its own URL (DESIGN §13). Below 768 px the same URLs show
 * the phone views, and editing screens say to use a computer.
 *
 * Screens are lazy, so a phone does not download the cockpit. Later tasks add a
 * `features/<name>/route.tsx` (see shell/features.ts) and need not edit this one.
 */
import { lazy, Suspense, useEffect, useRef, type ReactNode } from "react";
import { Navigate, Outlet, useLocation, useNavigate, type RouteObject } from "react-router";
import { onUnauthorized } from "@/api/client";
import { LoadingState } from "@/components/states";
import { useIsPhone } from "@/lib/useMediaQuery";
import DesktopOnly from "@/pages/DesktopOnly";
import NotFound from "@/pages/NotFound";
import { RouteError } from "@/pages/RouteError";
import { featureRoutes } from "@/shell/features";

const AppShell = lazy(() => import("@/shell/AppShell"));
const PhoneShell = lazy(() => import("@/shell/PhoneShell"));
const LoginPage = lazy(() => import("@/pages/LoginPage"));
const ProjectsPage = lazy(() => import("@/features/projects/ProjectsPage"));
const DataPage = lazy(() => import("@/features/projects/DataPage"));
const RunsPage = lazy(() => import("@/features/projects/RunsPage"));
const ColumnsPage = lazy(() => import("@/features/columns/ColumnsPage"));
const RunPage = lazy(() => import("@/features/run/RunPage"));
const ReviewPage = lazy(() => import("@/features/review/ReviewPage"));
const FleetPage = lazy(() => import("@/features/fleet/FleetPage"));
const ModelsPage = lazy(() => import("@/features/models/ModelsPage"));
const PhoneRunList = lazy(() => import("@/features/phone/PhoneRunList"));
const PhoneRunStatus = lazy(() => import("@/features/phone/PhoneRunStatus"));
// The dev server only; the build drops the import.
const Gallery = import.meta.env.DEV ? lazy(() => import("@/dev/ComponentsGallery")) : null;

/** Sends a lost session to the login page, and back again afterwards. */
function Root() {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const here = useRef({ pathname, search });
  useEffect(() => {
    here.current = { pathname, search };
  });
  useEffect(
    () =>
      onUnauthorized(() => {
        const { pathname, search } = here.current;
        if (pathname === "/login") return;
        const next = encodeURIComponent(`${pathname}${search}`);
        void navigate(`/login?next=${next}`, { replace: true });
      }),
    [navigate],
  );
  return (
    <Suspense fallback={<LoadingState />}>
      <Outlet />
    </Suspense>
  );
}

function Layout() {
  return useIsPhone() ? <PhoneShell /> : <AppShell />;
}

/** `phone` is what a narrow screen gets at this URL. */
function Screen({
  desktop,
  phone = <DesktopOnly />,
}: {
  desktop: ReactNode;
  phone?: ReactNode;
}) {
  return useIsPhone() ? phone : desktop;
}

function screen(path: string, title: string, desktop: ReactNode, phone?: ReactNode): RouteObject {
  return {
    path,
    handle: { title },
    element: <Screen desktop={desktop} phone={phone} />,
    errorElement: <RouteError />,
  };
}

const toRuns = <Navigate to="/runs" replace />;
const toProjects = <Navigate to="/projects" replace />;

export const routes: RouteObject[] = [
  {
    element: <Root />,
    errorElement: <RouteError />,
    children: [
      { path: "/login", element: <LoginPage />, handle: { title: "Sign in" } },
      {
        element: <Layout />,
        children: [
          screen("/", "", toProjects, toRuns),
          screen("/projects", "Projects", <ProjectsPage />, toRuns),
          screen("/projects/:projectId", "", <Navigate to="data" replace />),
          screen("/projects/:projectId/data", "Data", <DataPage />),
          screen("/projects/:projectId/columns", "Columns", <ColumnsPage />),
          screen("/projects/:projectId/runs", "Runs", <RunsPage />),
          screen("/projects/:projectId/review", "Review", <ReviewPage />),
          screen("/runs", "Runs", toProjects, <PhoneRunList />),
          screen("/runs/:runId", "Run", <RunPage />, <PhoneRunStatus />),
          screen("/fleet", "Fleet", <FleetPage />),
          screen("/models", "Models", <ModelsPage />),
          // features/*/route.tsx
          ...featureRoutes.map((r) => screen(r.path, r.title, r.element, r.phone)),
          ...(Gallery ? [screen("/dev/components", "Components", <Gallery />, <Gallery />)] : []),
          screen("*", "Not found", <NotFound />, <NotFound />),
        ],
      },
    ],
  },
];
