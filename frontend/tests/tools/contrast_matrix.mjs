#!/usr/bin/env node
/* global process, console */
// mistral-redesign S1 — WCAG contrast matrix over tokens.css (QA TC-10.2, plan D-2).
// Stdlib-only by mandate (zero npm imports): parses oklch()/hex/rgb()/color-mix() token values,
// converts through OKLab to WCAG relative luminance, and evaluates the QA pair set:
//   (a) hue-as-TEXT on {paper(--bg), white(--surface), own tint}  >= 4.5, with the plan's
//       Condition-8 fallback: a hue below 4.5 as text MAY pass if its `-on` ink partner clears
//       4.5 on the same background AND the hue itself clears 3.0 as a non-text (UI) element there
//       — the pair records mechanism "condition-8-fallback(-on as text)";
//   (b) `-on`-as-TEXT on {paper, white, own tint}                  >= 4.5;
//   (c) hue-as-UI (border/icon/graphic) on {paper, white, tint}    >= 3.0;
//   (d) ink tiers — --on-surface and --on-surface-muted as text >= 4.5; --on-surface-faint
//       >= 3.0 (decorative/meta tier). The muted-vs-faint threshold split is a documented choice:
//       QA names the pairs, not per-ink thresholds, and 40% ink cannot reach 4.5 on paper.
// Tint backgrounds composite over --surface (chips sit on the white card surface); translucent
// foregrounds composite over their measured background. Compositing is done in gamma-encoded
// sRGB (method recorded in the artifact — deviations stay far below the comparison thresholds).
// Usage: node contrast_matrix.mjs --tokens <path to tokens.css> --out <path to artifact.json>
// Exit: 0 all pairs pass · 1 one or more fail · 2 usage/parse error.

import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

// ---------------------------------------------------------------- color math

const DEG = Math.PI / 180;

/** sRGB triple (0..1 per channel) → WCAG relative luminance. */
export function relativeLuminance([r, g, b]) {
  const lin = (c) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

/** WCAG contrast ratio between two opaque sRGB triples (0..1 per channel). */
export function contrastRatio(a, b) {
  const [l1, l2] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (l1 + 0.05) / (l2 + 0.05);
}

/** OKLab (L,a,b) → linear sRGB (may leave gamut; clamped at the 8-bit boundary). */
export function oklabToLinearSrgb(L, A, B) {
  const l_ = L + 0.3963377774 * A + 0.2158037573 * B;
  const m_ = L - 0.1055613458 * A - 0.0638541728 * B;
  const s_ = L - 0.0894841775 * A - 1.291485548 * B;
  const [l, m, s] = [l_, m_, s_].map((x) => x * x * x);
  return [
    +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}

const gammaEncode = (c) => {
  const v = c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(Math.max(c, 0), 1 / 2.4) - 0.055;
  return Math.min(255, Math.max(0, Math.round(v * 255)));
};

/** oklch(L C H) → 8-bit [r,g,b]. */
export function oklchToRgb(L, C, H) {
  return oklabToLinearSrgb(L, C * Math.cos(H * DEG), C * Math.sin(H * DEG)).map(gammaEncode);
}

/** perceptual hue of an oklch-parsed triple, degrees 0..360 (null for achromatic input). */
export function hueOf(H, C) {
  return C <= 0.02 ? null : ((H % 360) + 360) % 360;
}

/** 8-bit sRGB → {L, C, H} in oklch (the inverse used by the state-color purity scans). */
export function rgbToOklch([r8, g8, b8]) {
  const lin = [r8, g8, b8].map((c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  const l = Math.cbrt(0.4122214708 * lin[0] + 0.5363325363 * lin[1] + 0.0051845561 * lin[2]);
  const m = Math.cbrt(0.2119034982 * lin[0] + 0.6806995451 * lin[1] + 0.1073969566 * lin[2]);
  const s = Math.cbrt(0.0883024619 * lin[0] + 0.2817188376 * lin[1] + 0.6299787005 * lin[2]);
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return { L, C: Math.hypot(A, B), H: (((Math.atan2(B, A) / DEG) % 360) + 360) % 360 };
}

function hexToRgb255(hex) {
  let h = hex.replace("#", "");
  if (h.length === 3 || h.length === 4) h = [...h].map((c) => c + c).join("");
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}

function parseAlpha(t) {
  return String(t).trim().endsWith("%") ? parseFloat(t) / 100 : parseFloat(t);
}

/**
 * Parse one CSS color value into {rgb255, alpha, hue, chroma} (hue/chroma are the raw oklch
 * numbers, null otherwise). Handles oklch(), hex, rgb()/rgba(), white/black and color-mix()
 * (approximated in gamma sRGB; oklab/oklch midpoints deviate slightly — recorded in `method`).
 */
export function parseColor(value) {
  const v = String(value).trim();
  const KEYWORDS = { white: [255, 255, 255], black: [0, 0, 0], transparent: [0, 0, 0] };
  const kw = KEYWORDS[v.toLowerCase()];
  if (kw) return { rgb255: kw, alpha: v.toLowerCase() === "transparent" ? 0 : 1, hue: null, chroma: null };
  let m = /^oklch\(\s*([\d.]+)(?:deg)?\s+([\d.]+)(?:\s+(-?[\d.]+)(?:deg)?)?(\s*\/\s*[\d.]+%?)?\s*\)$/.exec(v);
  if (m) {
    const L = Number(m[1]);
    const C = m[2] === undefined ? 0 : Number(m[2]);
    const H = m[3] === undefined ? 0 : Number(m[3]);
    return { rgb255: oklchToRgb(L, C, H), alpha: m[4] ? parseAlpha(m[4].split("/")[1]) : 1, hue: H, chroma: C };
  }
  m = /^#([0-9a-fA-F]{3,8})$/.exec(v);
  if (m) {
    const h = m[1];
    return { rgb255: hexToRgb255(h), alpha: h.length === 8 || h.length === 4 ? parseInt(h.slice(-2), 16) / 255 : 1, hue: null, chroma: null };
  }
  m = /^rgba?\(([^)]+)\)$/.exec(v);
  if (m) {
    const parts = m[1].split(/[\s,/]+/).filter((p) => p.length > 0);
    return { rgb255: parts.slice(0, 3).map(Number), alpha: parts.length > 3 ? parseAlpha(parts[3]) : 1, hue: null, chroma: null };
  }
  m = /^color-mix\(\s*in\s+[\w\s-]+\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*(.+?)\s*\)$/.exec(v);
  if (m) {
    const c1 = parseColor(m[1]);
    const c2 = parseColor(m[3]);
    if (!c1 || !c2) return null;
    const p = Number(m[2]) / 100;
    return {
      rgb255: c1.rgb255.map((c, i) => Math.round(c * p + c2.rgb255[i] * (1 - p))),
      alpha: c1.alpha * p + c2.alpha * (1 - p),
      hue: null,
      chroma: null,
    };
  }
  return null;
}

/** Composite a possibly-translucent 8-bit color over an opaque 8-bit backdrop (gamma space). */
export function composite(fg255, alpha, bg255) {
  if (alpha >= 1) return fg255;
  return fg255.map((c, i) => Math.round(c * alpha + bg255[i] * (1 - alpha)));
}

const norm = (rgb255) => rgb255.map((c) => c / 255);

// ---------------------------------------------------------------- token file

/** Map of custom-property name → declared value text (first declaration wins). */
export function readTokens(text) {
  const tokens = new Map();
  for (const m of text.matchAll(/(--[\w-]+)\s*:\s*([^;{}]+?)\s*[;}]/g)) {
    if (!tokens.has(m[1])) tokens.set(m[1], m[2]);
  }
  return tokens;
}

/** Resolve var() alias chains (depth-bounded); returns color text or null. */
export function resolve(tokens, name, depth = 0) {
  if (depth > 8) return null;
  const raw = tokens.get(name);
  if (raw === undefined) return null;
  const ref = /^var\((--[\w-]+)\)$/.exec(raw);
  if (ref) return resolve(tokens, ref[1], depth + 1);
  return raw.replace(/var\((--[\w-]+)\)/g, (_, n) => resolve(tokens, n) ?? "black");
}

export function resolveColor(tokens, name) {
  const raw = resolve(tokens, name);
  if (raw === null) return null;
  const parsed = parseColor(raw);
  if (!parsed) return null;
  return { token: name, declared: raw, ...parsed };
}

// ---------------------------------------------------------------- pair set

const FAMILIES = ["ok", "warn", "err", "info", "neutral", "violet"];
const round = (x) => Math.round(x * 100) / 100;

/** Solid (alpha-resolved) 0..1 triple for a token color laid over a solid backdrop triple. */
function solid(c, backdropNorm) {
  return c.alpha >= 1 ? norm(c.rgb255) : norm(composite(c.rgb255, c.alpha, backdropNorm.map((x) => Math.round(x * 255))));
}

export function buildMatrix(tokens) {
  const paper = resolveColor(tokens, "--bg");
  const surface = resolveColor(tokens, "--surface");
  const paperSolid = paper ? solid(paper, [1, 1, 1]) : null;
  const surfaceSolid = surface ? solid(surface, paperSolid ?? [1, 1, 1]) : null;
  const pairs = [];
  const missing = [];

  const backdropFor = (bname, famTint) => {
    if (bname === "bg") return paperSolid;
    if (bname === "surface") return surfaceSolid;
    if (!famTint) return null;
    // tint sits on the card surface; if the tint itself is translucent, flatten over white surface
    const onSurface = famTint.alpha >= 1 ? norm(famTint.rgb255) : norm(composite(famTint.rgb255, famTint.alpha, (surfaceSolid ?? paperSolid ?? [1, 1, 1]).map((x) => Math.round(x * 255))));
    return onSurface;
  };

  for (const fam of FAMILIES) {
    const hue = resolveColor(tokens, `--state-${fam}`);
    const on = resolveColor(tokens, `--state-${fam}-on`);
    const tint = resolveColor(tokens, `--state-${fam}-tint`);
    if (!hue) missing.push(`--state-${fam}`);
    for (const bname of ["bg", "surface", "tint"]) {
      const bg = backdropFor(bname, tint);
      if (!hue || !bg) {
        pairs.push({ id: `state.${fam}.text-on-${bname}`, kind: "text", threshold: 4.5, pass: false, mechanism: "token-missing" });
        pairs.push({ id: `state.${fam}.ui-on-${bname}`, kind: "ui", threshold: 3.0, pass: false, mechanism: "token-missing" });
        continue;
      }
      const fg = solid(hue, bg);
      const ratio = contrastRatio(fg, bg);
      const onRatio = on ? contrastRatio(solid(on, bg), bg) : null;
      let textPass = ratio >= 4.5;
      let mechanism = textPass ? "direct" : "fail";
      // Condition-8: where the hue misses 4.5 as text, the recorded resolution may pass the pair
      // — text uses the -on ink partner (which must clear 4.5 here) and the hue stays non-text
      // only, which requires the hue to clear 3.0 as UI on the same background.
      if (!textPass && onRatio !== null && onRatio >= 4.5 && ratio >= 3.0) {
        textPass = true;
        mechanism = "condition-8-fallback(-on as text)";
      }
      pairs.push({
        id: `state.${fam}.text-on-${bname}`, kind: "text", fgToken: hue.token, fgOnToken: on ? on.token : null,
        threshold: 4.5, hueRatio: round(ratio), onRatio: onRatio === null ? null : round(onRatio),
        pass: textPass, mechanism,
      });
      if (on) {
        pairs.push({ id: `state.${fam}.on-text-on-${bname}`, kind: "text", fgToken: on.token, threshold: 4.5, ratio: round(onRatio), pass: onRatio >= 4.5, mechanism: "direct" });
      } else {
        pairs.push({ id: `state.${fam}.on-text-on-${bname}`, kind: "text", fgToken: `--state-${fam}-on`, threshold: 4.5, pass: false, mechanism: "token-missing" });
        missing.push(`--state-${fam}-on`);
      }
      pairs.push({ id: `state.${fam}.ui-on-${bname}`, kind: "ui", fgToken: hue.token, threshold: 3.0, ratio: round(ratio), pass: ratio >= 3.0, mechanism: "direct" });
    }
  }

  for (const [bname, bg] of [["bg", paperSolid], ["surface", surfaceSolid]]) {
    for (const [token, threshold, label] of [
      ["--on-surface", 4.5, "ink"],
      ["--on-surface-muted", 4.5, "muted"],
      ["--on-surface-faint", 3.0, "faint"],
    ]) {
      const c = resolveColor(tokens, token);
      if (!c) {
        pairs.push({ id: `ink.${label}-on-${bname}`, kind: "text", fgToken: token, threshold, pass: false, mechanism: "token-missing" });
        missing.push(token);
        continue;
      }
      if (!bg) {
        pairs.push({ id: `ink.${label}-on-${bname}`, kind: "text", fgToken: token, threshold, pass: false, mechanism: "backdrop-missing" });
        continue;
      }
      const ratio = contrastRatio(solid(c, bg), bg);
      pairs.push({ id: `ink.${label}-on-${bname}`, kind: "text", fgToken: token, threshold, ratio: round(ratio), pass: ratio >= threshold, mechanism: "direct" });
    }
  }

  // --state-proposed must alias --state-violet exactly (role law: proposed == violet, one value)
  const proposed = resolveColor(tokens, "--state-proposed");
  const violet = resolveColor(tokens, "--state-violet");
  const aliasPass = Boolean(proposed && violet && proposed.rgb255.join() === violet.rgb255.join());
  pairs.push({ id: "alias.proposed-is-violet", kind: "governance", threshold: null, pass: aliasPass, mechanism: "alias-chain" });
  if (!proposed) missing.push("--state-proposed");

  return { pairs, missing };
}

// ---------------------------------------------------------------- main

export function generate(tokensText) {
  const tokens = readTokens(tokensText);
  const paper = resolveColor(tokens, "--bg");
  const surface = resolveColor(tokens, "--surface");
  const { pairs, missing } = buildMatrix(tokens);
  const failures = pairs.filter((p) => !p.pass);
  // Per-token color stats (the machine-readable surface for the TC-2.5 purity scans): every token
  // that resolves to a parsable color gets its 8-bit rgb + oklch L/C/H + WCAG luminance, with
  // translucent values flattened over paper/white as measured.
  const stats = {};
  for (const name of tokens.keys()) {
    const c = resolveColor(tokens, name);
    if (!c) continue;
    const flat = composite(c.rgb255, c.alpha, [255, 255, 255]);
    const { L, C, H } = rgbToOklch(flat);
    stats[name] = { declared: c.declared, rgb: flat, L: round(L), C: round(C * 1000) / 1000, H: round(H), luminance: round(relativeLuminance(norm(flat))) };
  }
  return {
    tool: "frontend/tests/tools/contrast_matrix.mjs",
    method: "oklab -> linear sRGB -> WCAG relative luminance; translucent values composited in gamma sRGB; Condition-8 fallback rule encoded in buildMatrix",
    surfaces: {
      bg: paper ? { declared: paper.declared, rgb: composite(paper.rgb255, paper.alpha, [255, 255, 255]), luminance: round(relativeLuminance(solid(paper, [1, 1, 1]))) } : null,
      surface: surface ? { declared: surface.declared, rgb: composite(surface.rgb255, surface.alpha, [255, 255, 255]), luminance: round(relativeLuminance(solid(surface, [1, 1, 1]))) } : null,
    },
    inkThresholdChoice: "muted 4.5 (text tier), faint 3.0 (decorative/meta tier): QA names the pairs, not per-ink thresholds; 40% ink cannot reach 4.5 on paper",
    pairs,
    stats,
    missingTokens: [...new Set(missing)],
    namedRisks: {
      amberAsText: pairs.filter((p) => p.id.startsWith("state.warn.text-on-")),
      violetOnTint: pairs.filter((p) => p.id === "state.violet.text-on-tint"),
    },
    allPass: failures.length === 0,
    failures: failures.map((f) => f.id),
    generatedAtUtc: new Date().toISOString(),
  };
}

function main() {
  const args = process.argv.slice(2);
  const getOpt = (flag) => (args.includes(flag) ? args[args.indexOf(flag) + 1] : undefined);
  const tokensPath = getOpt("--tokens");
  const outPath = getOpt("--out");
  if (!tokensPath || !outPath) {
    console.error("usage: contrast_matrix.mjs --tokens <tokens.css> --out <artifact.json>");
    process.exit(2);
  }
  let artifact;
  try {
    artifact = generate(fs.readFileSync(tokensPath, "utf8"));
  } catch (err) {
    console.error(`cannot read ${tokensPath}: ${err.message}`);
    process.exit(2);
  }
  fs.mkdirSync(path.dirname(path.resolve(outPath)) || ".", { recursive: true });
  fs.writeFileSync(outPath, `${JSON.stringify(artifact, null, 2)}\n`);
  for (const id of artifact.failures) console.log(`FAIL ${id}`);
  const total = artifact.pairs.length;
  console.log(`${artifact.allPass ? "PASS" : "FAIL"} — ${total - artifact.failures.length}/${total} pairs -> ${outPath}`);
  process.exit(artifact.allPass ? 0 : 1);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
