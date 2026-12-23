import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/dom";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";
import { installMatchMedia, setViewport } from "./viewport";

// A busy machine can leave a query waiting longer than the 1 s default.
configure({ asyncUtilTimeout: 5000 });

installMatchMedia();

beforeEach(() => {
  setViewport(1440);
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
});

afterEach(cleanup);
