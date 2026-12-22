import { render } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { createQueryClient } from "@/api/query";
import { App } from "@/App";
import { routes } from "@/router";

/** The whole app at a URL, with a router the test can read. */
export function renderApp(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const queryClient = createQueryClient();
  return { router, queryClient, ...render(<App router={router} queryClient={queryClient} />) };
}
