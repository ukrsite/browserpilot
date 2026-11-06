import type { ReactNode } from "react";

// The mono fingerprint strip tying the displayed fields to the database decision (design signature).
// The rendered text is the payload_hash verbatim — TC-S.19 asserts byte equality with the API.
export function HashDisplay({ hash }: { hash: string | null | undefined }): ReactNode {
  if (!hash) return null;
  return (
    <p className="label" id={`hash-label-${hash.slice(0, 8)}`}>
      Payload hash (64-hex SHA-256)
      <code data-testid="hash-strip" className="hash-strip mono">
        {hash}
      </code>
    </p>
  );
}

export function shortHash(hash: string | null | undefined): string {
  return hash ? hash.slice(0, 6) : "";
}
