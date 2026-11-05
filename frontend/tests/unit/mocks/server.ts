// MSW server for the vitest jsdom layer. Component tests that mount fetch-driven providers hit
// these handlers instead of the network (vitest.setup keeps onUnhandledRequest: "error", so an
// endpoint the unit layer needs without a handler here fails loudly rather than hanging).
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

export const handlers = [
  http.get("*/api/auth/session", () =>
    HttpResponse.json({
      user: { id: "u-1", username: "olivia", role: "operator" },
      csrf_token: "csrf-test",
      session_expires_at: null,
      idle_expires_at: null,
    }),
  ),
  http.get("*/api/tasks", () => HttpResponse.json({ items: [], next_cursor: null })),
  http.get("*/api/approvals", () => HttpResponse.json({ items: [], next_cursor: null })),
  http.get("*/api/audit", () => HttpResponse.json({ items: [], next_cursor: null })),
  http.get("*/api/profiles", () => HttpResponse.json({ items: [] })),
];

export const server = setupServer(...handlers);
