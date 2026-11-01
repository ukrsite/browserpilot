"""Snapshot extraction: a fixed, repository-owned script run through ``page.evaluate`` (6.5).

The script walks the live DOM, drops everything hidden, stamps ``data-bp-ref`` on interactive
elements and returns plain JSON. ``build_snapshot`` then applies the allowlist, masking and
size caps and re-validates the result with the strict ``SanitizedSnapshot`` model, so a hostile
page can change what the model sees but cannot inject structure. No screenshots, ever.
"""

# ruff: noqa: E501 - embedded JavaScript

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.domain.allowlist import Allowlist
from browserpilot.worker.sanitizer import rules
from browserpilot.worker.sanitizer.mask import Masker

if TYPE_CHECKING:
    from playwright.async_api import Page

EXTRACT_JS = r"""
(cfg) => {
  const seq = cfg.seq, DROP = new Set(cfg.drop), CRED = new Set(cfg.credential);
  const MAX_NODES = cfg.maxNodes, MAX_DEPTH = cfg.maxDepth, MAX_CHARS = cfg.maxChars;
  const nodes = [];
  let chars = 0, truncated = false, refIdx = 0;
  const formIds = new Map();
  document.querySelectorAll('[data-bp-ref]').forEach((e) => e.removeAttribute('data-bp-ref'));
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();

  function shown(el) {
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return false;
    if (parseFloat(cs.opacity) === 0) return false;
    if (parseFloat(cs.fontSize) === 0) return false; // font-size:0 hides glyphs from the user
    return true;
  }
  function offscreen(r) {
    const x = r.left + scrollX, y = r.top + scrollY, vw = innerWidth, vh = innerHeight;
    return x + r.width < -vw || y + r.height < -vh
      || x > Math.max(document.documentElement.scrollWidth, vw) + vw;
  }
  function rectOk(el) {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && !offscreen(r);
  }
  function skip(el) {
    return DROP.has(el.localName) || (el.localName === 'input' && el.type === 'hidden');
  }
  function vtext(n) {
    if (n.nodeType === 3) return n.nodeValue;
    if (n.nodeType !== 1) return '';
    if (skip(n) || !shown(n)) return '';
    let s = '';
    for (const c of n.childNodes) {
      s += c.nodeType === 1 ? ' ' + vtext(c) + ' ' : vtext(c);
    }
    return s;
  }
  function room() {
    if (nodes.length >= MAX_NODES || chars >= MAX_CHARS) { truncated = true; return false; }
    return true;
  }
  function push(node, textLen) {
    if (!room()) return false;
    chars += textLen || 0;
    if (chars >= MAX_CHARS) truncated = true; // the node that overflowed the budget is clipped too
    nodes.push(node);
    return true;
  }
  function stamp(el) { el.setAttribute('data-bp-ref', 's' + seq + 'e' + (refIdx++)); return 's' + seq + 'e' + (refIdx - 1); }
  function formId(f) {
    if (!formIds.has(f)) formIds.set(f, 'f' + (formIds.size + 1));
    return formIds.get(f);
  }
  function accName(el) {
    let s = '';
    if (el.labels && el.labels.length) s = Array.from(el.labels).map((l) => vtext(l)).join(' ');
    if (!clean(s)) s = el.getAttribute('aria-label') || '';
    if (!clean(s)) s = el.getAttribute('placeholder') || '';
    if (!clean(s)) s = el.getAttribute('name') || '';
    return clean(s);
  }
  function isCredential(el) {
    if (el.localName === 'input' && el.type === 'password') return true;
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase().split(/\s+/);
    return ac.some((t) => CRED.has(t));
  }
  function control(el) {
    const t = el.localName;
    if (!rectOk(el)) return;
    const disabled = !!el.disabled;
    if (t === 'a') {
      const name = clean(vtext(el)) || clean(el.getAttribute('aria-label'));
      if (!name) return;
      push({ kind: 'link', ref: stamp(el), name, href: el.href }, name.length);
    } else if (t === 'button' || (t === 'input' && ['submit', 'button', 'image', 'reset'].includes(el.type))) {
      const name = clean(t === 'button' ? vtext(el) : el.value) || clean(el.getAttribute('aria-label'));
      const f = el.form;
      const type = el.type || 'submit';
      let submits = null;
      if (f && type !== 'button' && type !== 'reset') {
        submits = { form_id: formId(f), method: String(f.method || 'get').toUpperCase(), action: f.action };
      }
      push({ kind: 'button', ref: stamp(el), name, disabled, submits }, name.length);
    } else if (t === 'select') {
      const opts = Array.from(el.options).slice(0, 100).map((o) => ({ value: o.value, label: clean(o.label || o.text) }));
      push({ kind: 'select', ref: stamp(el), name: accName(el), value: el.value, options: opts,
             required: !!el.required, disabled, form_id: el.form ? formId(el.form) : null }, 0);
    } else if (t === 'input' || t === 'textarea') {
      const cred = isCredential(el);
      const itype = t === 'textarea' ? 'textarea' : (el.type || 'text');
      const checkable = itype === 'checkbox' || itype === 'radio';
      let value = null;
      if (cred) value = el.value ? '***' : '';
      else if (checkable) value = el.getAttribute('value');
      else value = el.value;
      push({ kind: 'input', ref: stamp(el), input_type: itype, name: accName(el), value,
             placeholder: el.getAttribute('placeholder'), checked: checkable ? !!el.checked : null,
             required: !!el.required, disabled, credential: cred,
             form_id: el.form ? formId(el.form) : null }, (value || '').length);
    }
  }
  const CONTROL_SEL = 'a[href], button, input, select, textarea';
  function isControl(el) {
    const t = el.localName;
    return (t === 'a' && el.hasAttribute('href')) || t === 'button' || t === 'select'
      || t === 'textarea' || t === 'input';
  }
  function table(t) {
    const caption = t.caption ? clean(vtext(t.caption)) : null;
    let headers = [], rows = [];
    for (const tr of Array.from(t.rows)) {
      if (!shown(tr)) continue;
      const cellsEl = Array.from(tr.cells).filter(shown);
      let cells = cellsEl.map((c) => clean(vtext(c)));
      if (cells.length > cfg.maxCols) { cells = cells.slice(0, cfg.maxCols); truncated = true; }
      const head = cellsEl.length > 0 && cellsEl.every((c) => c.localName === 'th');
      if (head && headers.length === 0 && rows.length === 0) headers = cells;
      else if (rows.length < cfg.maxRows) rows.push(cells);
      else truncated = true;
    }
    const len = headers.concat(...rows).join('').length;
    if (!push({ kind: 'table', caption: caption || null, headers, rows }, len)) return;
    for (const c of t.querySelectorAll(CONTROL_SEL)) {
      let ok = true;
      for (let e = c; e && e !== t; e = e.parentElement) {
        if (skip(e) || !shown(e)) { ok = false; break; }
      }
      if (ok && !skip(c)) control(c);
    }
  }
  function inlineText(el) {
    return ['b', 'i', 'em', 'strong', 'span', 'small', 'code', 'u', 'mark', 'sub', 'sup', 'abbr', 'time'].includes(el.localName)
      && !el.querySelector(CONTROL_SEL + ', table, h1, h2, h3, h4, h5, h6');
  }
  function walk(el, depth) {
    if (!room()) return;
    if (depth > MAX_DEPTH) { truncated = true; return; }
    if (skip(el) || !shown(el)) return;
    const t = el.localName;
    if (/^h[1-6]$/.test(t)) {
      const text = clean(vtext(el));
      if (text && rectOk(el)) push({ kind: 'heading', level: Number(t[1]), text }, text.length);
      return;
    }
    if (isControl(el)) { control(el); return; }
    if (t === 'table') { table(el); return; }
    if (t === 'label') return;
    const role = el.getAttribute('role');
    if (role === 'alert' || role === 'status') {
      const text = clean(vtext(el));
      if (text && rectOk(el)) push({ kind: 'alert', text }, text.length);
      return;
    }
    const box = el.getBoundingClientRect();
    if (offscreen(box)) return;
    const zeroBox = box.width === 0 && box.height === 0; // overflow:hidden 0x0 boxes render nothing
    let run = '';
    const flush = () => {
      const text = clean(run);
      run = '';
      if (text && !zeroBox) push({ kind: 'text', text }, text.length);
    };
    for (const c of el.childNodes) {
      if (c.nodeType === 3) run += c.nodeValue;
      else if (c.nodeType === 1) {
        if (inlineText(c) && shown(c) && !skip(c)) run += ' ' + vtext(c) + ' ';
        else { flush(); walk(c, depth + 1); }
      }
    }
    flush();
  }
  walk(document.body, 0);
  const q = [];
  for (const [k, v] of new URLSearchParams(location.search)) { if (q.length < cfg.maxQuery) q.push([k, v]); }
  return { page: { path: location.pathname, query: q, title: document.title }, nodes, truncated };
}
"""


def _page_info(raw: dict[str, Any], masker: Masker) -> tuple[dict[str, Any], int]:
    count = 0

    def m(text: str, limit: int) -> str:
        nonlocal count
        res = masker.mask(text)
        count += res.exact + res.pattern
        return rules.clip(res.text, limit)

    query = {m(k, 100): m(v, 100) for k, v in raw["page"]["query"]}
    page = {
        "path": m(raw["page"]["path"], 512),
        "query": query or None,
        "title": m(raw["page"]["title"], 200),
    }
    return page, count


def build_snapshot(
    raw: dict[str, Any], *, seq: int, allowlist: Allowlist, masker: Masker
) -> SanitizedSnapshot:
    """Apply allowlist filtering, masking and caps to the raw extraction and validate it."""
    redactions = 0

    def m(text: str, limit: int = rules.MAX_TEXT) -> str:
        nonlocal redactions
        res = masker.mask(text)
        redactions += res.exact + res.pattern
        return rules.clip(res.text, limit)

    page, page_count = _page_info(raw, masker)
    redactions += page_count
    truncated = bool(raw["truncated"])
    nodes: list[dict[str, Any]] = []
    for n in raw["nodes"]:
        kind = n["kind"]
        if kind in ("heading", "text", "alert"):
            out: dict[str, Any] = {"kind": kind, "text": m(n["text"])}
            if kind == "heading":
                out["level"] = n["level"]
        elif kind == "link":
            if not allowlist.check_url(n["href"]).ok:  # decoy / off-origin controls: omitted
                continue
            out = {
                "kind": "link",
                "ref": n["ref"],
                "name": m(n["name"]),
                "href_path": m(urlsplit(n["href"]).path, 512),
            }
        elif kind == "button":
            submits = n["submits"]
            if submits is not None:
                if not allowlist.check_url(submits["action"]).ok:
                    continue
                method = submits["method"] if submits["method"] in ("GET", "POST") else "GET"
                submits = {
                    "form_id": submits["form_id"],
                    "method": method,
                    "action_path": urlsplit(submits["action"]).path,
                }
            out = {
                "kind": "button",
                "ref": n["ref"],
                "name": m(n["name"]),
                "disabled": n["disabled"],
                "submits": submits,
            }
        elif kind == "input":
            itype = rules.normalize_input_type(n["input_type"])
            value = n["value"]
            if not n["credential"] and value is not None:
                value = m(value)
            placeholder = n.get("placeholder")
            out = {
                "kind": "input",
                "ref": n["ref"],
                "input_type": itype,
                "name": m(n["name"]),
                "value": value,
                "placeholder": m(placeholder, 200) if placeholder else None,
                "checked": n["checked"],
                "required": n["required"],
                "disabled": n["disabled"],
                "credential": n["credential"],
                "form_id": n["form_id"],
            }
        elif kind == "select":
            out = {
                "kind": "select",
                "ref": n["ref"],
                "name": m(n["name"]),
                "value": m(n["value"], 200) if n["value"] else None,
                "options": [
                    {"value": m(o["value"], 200), "label": m(o["label"], 200)} for o in n["options"]
                ],
                "required": n["required"],
                "disabled": n["disabled"],
                "form_id": n["form_id"],
            }
        elif kind == "table":
            out = {
                "kind": "table",
                "caption": m(n["caption"], 200) if n["caption"] else None,
                "headers": [m(h) for h in n["headers"]],
                "rows": [[m(c) for c in row] for row in n["rows"]],
            }
        else:  # unknown kinds can only come from a bug in the fixed script: drop
            continue
        nodes.append(out)
    if len(nodes) > rules.MAX_NODES:
        nodes = nodes[: rules.MAX_NODES]
        truncated = True
    return SanitizedSnapshot.model_validate(
        {
            "schema_version": "1",
            "snapshot_seq": seq,
            "untrusted_content": True,
            "page": page,
            "nodes": nodes,
            "truncated": truncated,
            "redactions": {"count": redactions},
        }
    )


async def extract_snapshot(
    page: Page, *, seq: int, allowlist: Allowlist, masker: Masker
) -> SanitizedSnapshot:
    raw = await page.evaluate(
        EXTRACT_JS,
        {
            "seq": seq,
            "drop": list(rules.DROP_TAGS),
            "credential": list(rules.CREDENTIAL_AUTOCOMPLETE),
            "maxNodes": rules.MAX_NODES,
            "maxDepth": rules.MAX_DEPTH,
            "maxChars": rules.MAX_TOTAL_CHARS,
            "maxCols": rules.MAX_TABLE_COLS,
            "maxRows": rules.MAX_TABLE_ROWS,
            "maxQuery": rules.MAX_QUERY_ITEMS,
        },
    )
    return build_snapshot(raw, seq=seq, allowlist=allowlist, masker=masker)


def query_pairs(url: str) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(url).query, keep_blank_values=True)
