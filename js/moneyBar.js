// The Treasury statement's own lines under a measured unit, drawn as one bar.
//
// Shared by the inspector (js/ui.js) and the Directory (js/atlas.js). It has no
// imports, so it can sit under both without a cycle, and it reads exactly one
// published block: node.treasury_sum (data_pipeline/exporter/treasury_sums.py).
//
//   parts[]      the statement's direct items beneath the unit's header, in
//                print order: name as printed, exact amount, kind, and where
//                it landed in this graph: child | descendant | elsewhere | none
//   total        the Treasury's net figure for the unit (what the marker shows)
//   notAttributed  total - partsSum, the arithmetic gap (0 on all 57 today)
//   toNoNode     the unit's own printed lines this graph has no node for
//   estimatedChildren  names only; no amounts are published, so none are drawn
//
// Rules this file keeps, each pinned by scripts/frontend_money_check.mjs:
//   * One segment per part, from parts[] alone. The children's own figures are
//     never read. Two parts on one node stay two segments.
//   * Positive parts stack right of a zero line and negative parts left of it,
//     each at its own signed amount. Nothing is taken in absolute value for
//     what is printed; widths are lengths on the axis, never a printed figure.
//   * The net total is marked at the published `total`.
//   * Every segment is a figure from the statement, so every segment is filled (a header's is a sum of printed lines).
//     Estimates are not drawn: the block publishes their names, not amounts.
//   * "Not attributed" is the arithmetic gap and is never used for toNoNode.

const FINITE = (value) => {
  if (value === null || value === undefined || value === "") return null;
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
};

// The panel's whole-dollar format, with a true minus sign.
export function formatMoneyBarAmount(value) {
  const amount = FINITE(value);
  if (amount === null) return "amount not stated";
  return `${amount < 0 ? "\u2212" : ""}$${Math.round(Math.abs(amount)).toLocaleString("en-US")}`;
}


export const MONEY_BAR_TITLE = "The Treasury statement\u2019s figures under this unit, and where each landed in this graph";
export const MONEY_BAR_IDLE = "Tap or hover over a segment to read its line.";

const LANDING = {
  child: { cls: "is-landed", words: (name) => `landed on ${name}, a child of this unit` },
  descendant: { cls: "is-landed", words: (name) => `landed on ${name}, deeper in this unit` },
  elsewhere: { cls: "is-elsewhere", words: (name) => `measured as ${name}, drawn outside this unit; the money stays in this total` },
  none: { cls: "is-no-node", words: () => "this graph has no node for it" },
};
// What each kind of part IS. A line is printed by the statement; a header's
// figure is a sum this repository performed over printed lines; a receipts part
// is the section's receipts-type lines taken together. Never conflate them.
const KIND_WORDS = {
  line: "A line the statement prints",
  header: "The sum of the lines the statement prints beneath this header",
  receipts: "The section\u2019s receipts-type lines, taken together",
};

export function moneyBarParts(node) {
  const block = node && node.treasury_sum;
  if (!block || typeof block !== "object" || !Array.isArray(block.parts) || !block.parts.length) return null;
  return block;
}

// One part's label: the printed name and the exact amount, nothing else.
export function moneyBarLabel(part) {
  return `${String(part.name || "unnamed part")}: ${formatMoneyBarAmount(part.amount)}`;
}

function describePart(part) {
  const landing = LANDING[part.where] || LANDING.none;
  const name = String(part.nodeName || part.nodeId || "a node");
  // A kind this file does not know is given no description of what it is.
  const kind = KIND_WORDS[part.kind] || "A figure from the statement";
  return `${moneyBarLabel(part)}. ${kind}; ${landing.words(name)}.`;
}

// options.select(id): opens a node; called only by the readout's Open button.
// options.canSelect(id): false when this view cannot open that node.
// options.listBelow: true when the caller also draws the parts as a list.
export function buildMoneyBar(node, options = {}) {
  const block = moneyBarParts(node);
  if (!block) return null;
  const select = typeof options.select === "function" ? options.select : null;
  const canSelect = typeof options.canSelect === "function" ? options.canSelect : () => true;
  const parts = block.parts;

  // Axis geometry only: the longest negative run and the longest positive run
  // fix where the zero line sits. No figure derived here is ever printed.
  let positive = 0;
  let negative = 0;
  for (const part of parts) {
    const amount = FINITE(part.amount);
    if (amount === null) continue;
    if (amount < 0) negative += -amount;
    else positive += amount;
  }
  const net = FINITE(block.total);
  const low = Math.min(-negative, net === null ? 0 : net, 0);
  const high = Math.max(positive, net === null ? 0 : net, 0);
  const span = high - low || 1;
  const at = (value) => ((value - low) / span) * 100;

  const root = document.createElement("figure");
  root.className = "money-bar";
  root.setAttribute("data-money-bar", "");

  const title = document.createElement("figcaption");
  title.className = "money-bar-title";
  title.textContent = MONEY_BAR_TITLE;
  root.appendChild(title);

  const track = document.createElement("div");
  track.className = "money-bar-track";
  track.setAttribute("role", "group");
  track.setAttribute("aria-label", MONEY_BAR_TITLE);

  // The readout: a chosen segment stays here until another is chosen; hover
  // previews on a mouse. The Open button lives here, never on the segment.
  const read = document.createElement("div");
  read.className = "money-bar-read";
  read.setAttribute("aria-live", "polite");
  const readText = document.createElement("span");
  readText.className = "money-bar-read-text";
  const readOpen = document.createElement("button");
  readOpen.type = "button";
  readOpen.className = "money-open";
  readOpen.hidden = true;
  read.appendChild(readText);
  read.appendChild(readOpen);
  readText.textContent = MONEY_BAR_IDLE;

  const segs = [];
  let chosen = -1;
  const openableIndex = (part) => Boolean(select) && (part.where === "child" || part.where === "descendant") && part.nodeId && canSelect(part.nodeId);
  const showChosen = () => {
    if (chosen < 0) {
      readText.textContent = MONEY_BAR_IDLE;
      readOpen.hidden = true;
      return;
    }
    const part = parts[chosen];
    readText.textContent = describePart(part);
    if (openableIndex(part)) {
      readOpen.hidden = false;
      readOpen.textContent = `Open ${part.nodeName || part.nodeId}`;
      readOpen.setAttribute("data-select-id", String(part.nodeId));
    } else {
      readOpen.hidden = true;
      readOpen.removeAttribute("data-select-id");
    }
  };
  const choose = (index) => {
    chosen = index;
    segs.forEach((el, i) => {
      el.classList.toggle("is-chosen", i === index);
      el.setAttribute("aria-pressed", i === index ? "true" : "false");
    });
    showChosen();
  };
  readOpen.addEventListener("click", () => {
    if (chosen < 0 || !select) return;
    const part = parts[chosen];
    if (openableIndex(part)) select(part.nodeId);
  });

  let cursorPositive = 0;
  let cursorNegative = 0;
  parts.forEach((part, index) => {
    const amount = FINITE(part.amount);
    const landing = LANDING[part.where] || LANDING.none;
    const text = describePart(part);
    const seg = document.createElement("button");
    seg.type = "button";
    seg.className = `money-seg ${landing.cls}${amount !== null && amount < 0 ? " is-negative" : ""}`;
    seg.setAttribute("data-part-index", String(index));
    seg.setAttribute("data-where", String(part.where));
    seg.setAttribute("data-kind", String(part.kind));
    seg.setAttribute("data-label", moneyBarLabel(part));
    seg.setAttribute("data-side", amount !== null && amount < 0 ? "negative" : "positive");
    seg.setAttribute("aria-label", text);
    seg.setAttribute("aria-pressed", "false");
    seg.title = text;
    let start = 0;
    let width = 0;
    if (amount !== null && amount < 0) {
      start = at(-cursorNegative + amount);
      width = (-amount / span) * 100;
      cursorNegative += -amount;
    } else if (amount !== null) {
      start = at(cursorPositive);
      width = (amount / span) * 100;
      cursorPositive += amount;
    }
    seg.style.left = `${start.toFixed(4)}%`;
    seg.style.width = `${width.toFixed(4)}%`;
    seg.addEventListener("mouseenter", () => { readText.textContent = text; readOpen.hidden = true; });
    seg.addEventListener("mouseleave", showChosen);
    seg.addEventListener("focus", () => choose(index));
    seg.addEventListener("click", () => choose(index));
    segs.push(seg);
    track.appendChild(seg);
  });

  const zero = document.createElement("div");
  zero.className = "money-zero";
  zero.setAttribute("aria-hidden", "true");
  zero.style.left = `${at(0).toFixed(4)}%`;
  track.appendChild(zero);

  if (net !== null) {
    const mark = document.createElement("div");
    mark.className = "money-net";
    mark.setAttribute("data-net-total", String(net));
    mark.setAttribute("role", "img");
    mark.tabIndex = 0;
    const netText = `Net total of this unit: ${formatMoneyBarAmount(net)}. This is the Treasury\u2019s own figure for it.`;
    mark.setAttribute("aria-label", netText);
    mark.title = netText;
    mark.style.left = `${at(net).toFixed(4)}%`;
    mark.addEventListener("focus", () => { readText.textContent = netText; readOpen.hidden = true; });
    mark.addEventListener("blur", showChosen);
    track.appendChild(mark);
  }
  root.appendChild(track);
  root.appendChild(read);

  const key = document.createElement("ul");
  key.className = "money-key";
  const entry = (cls, label) => {
    const li = document.createElement("li");
    const swatch = document.createElement("span");
    swatch.className = `money-swatch ${cls}`;
    swatch.setAttribute("aria-hidden", "true");
    li.appendChild(swatch);
    li.appendChild(document.createTextNode(label));
    key.appendChild(li);
  };
  const used = new Set(parts.map((p) => (LANDING[p.where] || LANDING.none).cls));
  if (used.has("is-landed")) entry("is-landed", "landed on a node in this unit (choose it, then open it from the readout)");
  if (used.has("is-no-node")) entry("is-no-node", "this unit\u2019s own figure, no node in this graph for it");
  if (used.has("is-elsewhere")) entry("is-elsewhere", "measured under a unit drawn elsewhere (outlined)");
  const zeroKey = document.createElement("li");
  const zeroSwatch = document.createElement("span");
  zeroSwatch.className = "money-swatch is-zero";
  zeroSwatch.setAttribute("aria-hidden", "true");
  zeroKey.appendChild(zeroSwatch);
  zeroKey.appendChild(document.createTextNode("zero line: negative amounts sit to its left"));
  key.appendChild(zeroKey);
  if (net !== null) {
    const netKey = document.createElement("li");
    const netSwatch = document.createElement("span");
    netSwatch.className = "money-swatch is-net";
    netSwatch.setAttribute("aria-hidden", "true");
    netKey.appendChild(netSwatch);
    netKey.appendChild(document.createTextNode(`net total ${formatMoneyBarAmount(net)}`));
    key.appendChild(netKey);
  }
  root.appendChild(key);

  const notes = document.createElement("p");
  notes.className = "money-bar-notes";
  const gap = FINITE(block.notAttributed) || 0;
  const bits = ["Every segment is a figure from the statement (a header\u2019s segment is the sum of its printed lines); none is an estimate."];
  if (Array.isArray(block.estimatedChildren) && block.estimatedChildren.length) {
    bits.push("This block carries no amounts for this unit\u2019s unlined children: their shares are apportioned from the parts that reach no node, and they are not drawn here.");
  }
  const smallest = Math.min(...parts.map((p) => (FINITE(p.amount) === null ? Infinity : Math.abs(FINITE(p.amount)))));
  if (smallest / span < 0.01) {
    bits.push(`A part too small to see at this scale is still a segment, drawn at its true width: reach it with the Tab key${options.listBelow ? ", or read it in the list below" : ""}.`);
  }
  if (Math.abs(gap) > 0.005) bits.push(`Not attributed: ${formatMoneyBarAmount(gap)} \u2014 the parts do not sum to the total by this amount, so the net marker does not meet the end of the stack.`);
  notes.textContent = bits.join(" ");
  root.appendChild(notes);
  return root;
}
