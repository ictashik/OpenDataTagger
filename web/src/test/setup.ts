import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";
import { installMatchMedia, setViewport } from "./viewport";

installMatchMedia();

beforeEach(() => {
  setViewport(1440);
  delete document.documentElement.dataset.theme;
  window.localStorage.clear();
});

afterEach(cleanup);
