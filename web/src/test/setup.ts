import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { configure } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";
import { installMatchMedia, setViewport } from "./viewport";

installMatchMedia();

// The suite runs many jsdom workers at once; on a loaded machine a render can
// take longer than testing-library's one second, so the waits get five.
configure({ asyncUtilTimeout: 5000 });

beforeEach(() => {
  setViewport(1440);
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
});

afterEach(cleanup);
