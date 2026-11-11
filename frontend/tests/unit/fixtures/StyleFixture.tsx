// [TC-12.6] seeded violation fixture: a JSX `style` attribute the no-restricted-syntax selector
// added in eslint.config.mjs must refuse. Like DangerousFixture.tsx, this file is excluded from
// the product walk by eslint.config.mjs `ignores` on purpose; eslint_style_guard.test.ts lints
// it with ESLint({ ignore: false }) to prove the gate fires. Do not import it from product code.
export default function StyleFixture() {
  return <div style={{ marginTop: 4 }}>seeded violation</div>;
}
