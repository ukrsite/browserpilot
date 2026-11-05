// ValueCell branches behind the approval fields table: secret refs become ref-chips (the literal
// never renders, TC-6.25), hidden/present-only fields show presence, and >COLLAPSE_AT values are
// truncated with an expander (TC-20.11/12/13). The Playwright suite proves the same on the wire;
// this pins the component contract at unit speed.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { ValueCell } from "@/components/ValueCell";
import type { ApprovalField } from "@/lib/schemas";

function row(field: ApprovalField): HTMLElement {
  const { container } = render(
    <table>
      <tbody>
        <tr>
          <ValueCell field={field} />
        </tr>
      </tbody>
    </table>,
  );
  return container;
}

describe("ValueCell", () => {
  test("renders plain values verbatim with the field name", () => {
    const el = row({ name: "amount", value: "450.00" });
    expect(el.textContent).toContain("amount");
    expect(el.textContent).toContain("450.00");
  });

  test("a [secret:ref] value renders only the ref, never the brackets content verbatim", () => {
    const el = row({ name: "password", value: "[secret:mock_app_password]" });
    expect(el.textContent).toContain("mock_app_password");
    expect(el.textContent).not.toContain("[secret:mock_app_password]");
  });

  test("hidden fields show presence only", () => {
    const el = row({ name: "csrf_token", hidden: true, value: "abcd" });
    expect(el.textContent).toContain("present — value withheld");
    expect(el.textContent).not.toContain("abcd");
  });

  test("present-only fields (no value) show presence", () => {
    const el = row({ name: "attachment", present: true });
    expect(el.textContent).toContain("present — value withheld");
  });

  test("null values render the em dash", () => {
    const el = row({ name: "note", value: null });
    expect(el.textContent).toContain("—");
  });

  test("long values collapse behind a Show/Hide expander", () => {
    const long = "x".repeat(200);
    const el = row({ name: "memo", value: long });
    expect(el.textContent).toContain("…");
    fireEvent.click(screen.getByRole("button", { name: "Show full value" }));
    expect(el.textContent).not.toContain("…");
    expect(el.textContent).toContain(long);
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(el.textContent).toContain("…");
  });

  test("the name renders as its own element for exact-text queries", () => {
    const el = row({ name: "csrf_token", value: "x" });
    const codes = el.querySelectorAll("code");
    expect(Array.from(codes).some((c) => c.textContent === "csrf_token")).toBe(true);
  });
});
