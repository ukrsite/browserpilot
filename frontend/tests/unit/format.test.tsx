// Presentation-lib checks behind the report/verification views: whitespace marker policy, the
// countdown copy, and scalar rendering. These rules are asserted visually by the Playwright suite
// (TC-22.7 etc.); here they are pinned at unit speed with exact inputs. All exotic codepoints are
// written as escape sequences — never raw bytes — so the source stays readable in any diff tool.
import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { expiresLabel, fmtDateTime, hasWhitespaceAnomaly, outcomeLabel, scalarText, withWhitespaceMarkers } from "@/lib/format";

describe("hasWhitespaceAnomaly", () => {
  test("plain prose with single inner spaces is NOT marked", () => {
    expect(hasWhitespaceAnomaly("Beta Heating Ltd")).toBe(false);
  });
  test("tabs, NBSP and other exotic spaces are marked", () => {
    expect(hasWhitespaceAnomaly("Beta\tHeating")).toBe(true); // tab
    expect(hasWhitespaceAnomaly("Beta Heating")).toBe(true); // NBSP
    expect(hasWhitespaceAnomaly("Beta Heating")).toBe(true); // thin space
  });
  test("leading, trailing and doubled spaces are marked", () => {
    expect(hasWhitespaceAnomaly(" Beta")).toBe(true);
    expect(hasWhitespaceAnomaly("Beta ")).toBe(true);
    expect(hasWhitespaceAnomaly("Beta  Heating")).toBe(true);
  });
  test("control characters are marked", () => {
    expect(hasWhitespaceAnomaly("BetaHeating")).toBe(true); // SOH in the middle of the value
  });
  test("empty strings are not anomalies", () => {
    expect(hasWhitespaceAnomaly("")).toBe(false);
  });
});

describe("withWhitespaceMarkers", () => {
  test("returns the plain string when nothing is consequential", () => {
    expect(withWhitespaceMarkers("Beta Heating Ltd")).toBe("Beta Heating Ltd");
  });

  test("renders marker spans only for the whitespace characters", () => {
    const { container } = render(<div>{withWhitespaceMarkers("Beta\tHeating ")}</div>);
    expect(container.textContent).toBe("Beta⇥Heating·");
    expect(container.querySelectorAll(".ws-marker")).toHaveLength(2);
  });

  test("NBSP gets its own distinct marker", () => {
    const { container } = render(<div>{withWhitespaceMarkers("Beta Heating")}</div>);
    expect(container.textContent).toBe("Beta⍽Heating");
  });

  test("a doubled space marks both spaces and the prose stays intact", () => {
    const { container } = render(<div>{withWhitespaceMarkers("Beta  Heating")}</div>);
    expect(container.textContent).toBe("Beta··Heating");
    expect(container.querySelectorAll(".ws-marker")).toHaveLength(2);
  });
});

describe("expiresLabel / outcomeLabel / scalarText / fmtDateTime", () => {
  test("countdown copy formats minutes and seconds, clamps at expired", () => {
    expect(expiresLabel(754)).toBe("expires in 12m 34s");
    expect(expiresLabel(45)).toBe("expires in 0m 45s");
    expect(expiresLabel(0)).toBe("expired");
    expect(expiresLabel(-5)).toBe("expired");
  });
  test("attempt outcomes read as words", () => {
    expect(outcomeLabel("record_not_found")).toBe("record not found");
  });
  test("nulls render as the em dash", () => {
    expect(scalarText(null)).toBe("—");
    expect(scalarText(undefined)).toBe("—");
    expect(scalarText(450)).toBe("450");
    expect(fmtDateTime(null)).toBe("—");
  });
  test("timestamps normalize to 'YYYY-MM-DD HH:MM:SS UTC'", () => {
    expect(fmtDateTime("2026-11-04T09:08:07+00:00")).toBe("2026-11-04 09:08:07 UTC");
    expect(fmtDateTime("not-a-date")).toBe("not-a-date");
  });
});
