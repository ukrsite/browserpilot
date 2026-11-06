// Seeded violation for TC-C.12 ("a seeded dangerouslySetInnerHTML makes lint fail"): this file is
// the hostile input, NOT product code. It is ignored by the product `eslint .` walk (see
// eslint.config.mjs) and typechecked as ordinary TSX; eslint_guard.test.ts lints it explicitly
// with ESLint({ ignore: false }) and must see a react/no-danger error.
export function DangerousFixture() {
  const modelOutput = "<b>trusted?</b>";
  return <div dangerouslySetInnerHTML={{ __html: modelOutput }} />;
}
