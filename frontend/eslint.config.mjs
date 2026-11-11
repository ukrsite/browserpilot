// Flat ESLint config. Two Slice-8 gates live here:
//   - react/no-danger: error  (TC-C.12 — a seeded dangerouslySetInnerHTML must fail lint)
//   - NEXT_PUBLIC_* is allowed only as NEXT_PUBLIC_API_ORIGIN (C-12).
import js from "@eslint/js";
import tseslint from "typescript-eslint";
import react from "eslint-plugin-react";

export default tseslint.config(
  {
    // tests/unit/fixtures/** holds the seeded TC-C.12 violation: excluded from the product walk on
    // purpose; eslint_guard.test.ts lints it with ESLint({ ignore: false }) to prove the gate fires.
    ignores: ["node_modules/**", ".next/**", "coverage/**", "playwright-report/**", "test-results/**", "next-env.d.ts", "tests/unit/fixtures/**"],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    plugins: { react },
    settings: { react: { version: "detect" } },
    rules: {
      "react/no-danger": "error",
      "react/jsx-key": "error",
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_" }],
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "MemberExpression[object.object.name='process'][object.property.name='env'][property.name=/^NEXT_PUBLIC_/]:not([property.name='NEXT_PUBLIC_API_ORIGIN'])",
          message: "Only NEXT_PUBLIC_API_ORIGIN may be referenced (contract C12).",
        },
        {
          // ui-modernization S2 (TC-12.6): the CSP has no style-src exception, so an inline
          // style attribute can never work — design.md: token-driven classes only.
          selector: "JSXAttribute[name.name='style']",
          message: "Inline style attributes are forbidden — use token-driven classes (design.md).",
        },
      ],
    },
  },
);
