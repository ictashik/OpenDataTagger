import js from "@eslint/js";
import jsxA11y from "eslint-plugin-jsx-a11y";
import reactHooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";
import tseslint from "typescript-eslint";

// DESIGN §11/§13: components talk to the server only through src/api, and
// never block the page with a browser dialog.
const RESTRICTED = [
  ...["fetch", "XMLHttpRequest", "EventSource", "WebSocket"].map((name) => ({
    name,
    message: "Talk to the server through @/api only.",
  })),
  ...["alert", "confirm", "prompt"].map((name) => ({
    name,
    message: "Show errors and questions inline or in a Dialog (DESIGN §13).",
  })),
];

export default defineConfig(
  globalIgnores(["dist", "coverage", "test-results", "playwright-report", "src/api/schema.d.ts"]),
  js.configs.recommended,
  tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    extends: [reactHooks.configs.flat.recommended, jsxA11y.flatConfigs.recommended],
    languageOptions: { globals: globals.browser },
    settings: {
      // So the accessibility rules see through the shared controls.
      "jsx-a11y": {
        components: { Checkbox: "input", Input: "input", Select: "select", Textarea: "textarea" },
      },
    },
    rules: {
      "no-restricted-globals": ["error", ...RESTRICTED],
      "no-restricted-properties": [
        "error",
        ...RESTRICTED.flatMap(({ name, message }) =>
          ["window", "globalThis"].map((object) => ({ object, property: name, message })),
        ),
      ],
    },
  },
  {
    files: ["src/api/**", "src/test/**", "src/**/*.test.{ts,tsx}"],
    rules: { "no-restricted-globals": "off", "no-restricted-properties": "off" },
  },
  {
    files: ["public/**/*.js"],
    languageOptions: { sourceType: "script", globals: globals.browser },
  },
  {
    files: ["scripts/**/*.mjs", "*.config.{js,ts}", "e2e/**/*.ts"],
    languageOptions: { globals: globals.node },
  },
);
