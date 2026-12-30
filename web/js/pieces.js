// Self-contained SVG chess pieces (stone & forest palette).

const SHAPES = {
  p: `<circle class="pb" cx="50" cy="27" r="11.5"/>
    <path class="pb" d="M41 39.5 Q50 35.5 59 39.5 Q62.5 41 60 44.5 Q56 50.5 57 58 Q59 67 63.5 72.5 H36.5 Q41 67 43 58 Q44 50.5 40 44.5 Q37.5 41 41 39.5 Z"/>
    <path class="ph" d="M42.5 22 Q47 18 53.5 20.5 Q49 21.5 46 26.5 Q43.5 25.5 42.5 22 Z"/>
    <rect class="pb" x="36" y="71.5" width="28" height="6.5" rx="3.25"/>
    <path class="pb" d="M29 86.5 Q29 80.5 37 78.5 H63 Q71 80.5 71 86.5 V87.5 Q71 90.5 67 90.5 H33 Q29 90.5 29 87.5 Z"/>
    <path class="pd" d="M38 77.5 H62"/><rect class="pa" x="40" y="73" width="20" height="1.2" rx=".6"/>`,
  r: `<path class="pb" d="M31 22 H40 V29 H46 V22 H54 V29 H60 V22 H69 V37 Q69 40.5 65.5 42.5 L62 44.5 V66 Q62 69.5 65.5 71.5 L69 73.5 V78 H31 V73.5 L34.5 71.5 Q38 69.5 38 66 V44.5 L34.5 42.5 Q31 40.5 31 37 Z"/>
    <path class="ph" d="M34.5 25.5 H38.5 V31 H34.5 Z M61.5 25.5 H65.5 V31 H61.5 Z" opacity=".4"/>
    <rect class="pb" x="35" y="77.5" width="30" height="6.5" rx="3.25"/>
    <path class="pb" d="M28 86.5 Q28 81 36 79 H64 Q72 81 72 86.5 V87.5 Q72 90.5 68 90.5 H32 Q28 90.5 28 87.5 Z"/>
    <path class="pd" d="M43 52 H57 M43 58.5 H57 M38 83.5 H62"/><rect class="pa" x="40" y="79" width="20" height="1.2" rx=".6"/>`,
  n: `<path class="pb" d="M33.5 78 Q32.5 66 38 57 Q34 52.5 33 46.5 Q33 40 39 35.5 Q44 32 49 31 L51 22 Q52.5 18.5 56 20.5 L61.5 25.5 Q73.5 30.5 77 45.5 Q80 58.5 72 66 Q68 69.5 67 75.5 L66 78.5 Z"/>
    <path class="ph" d="M42.5 37 Q47.5 32.5 53 32.5 Q49 35.5 47 41 Q44 39.5 42.5 37 Z"/>
    <circle class="pe" cx="58.5" cy="43" r="2.2"/>
    <path class="pd" d="M52.5 24.5 Q55.5 27.5 55.5 31.5 M61.5 49 Q67.5 51.5 71.5 48.5 M46 60 Q55 57 63 62"/>
    <rect class="pb" x="35" y="77.5" width="30" height="6.5" rx="3.25"/>
    <path class="pb" d="M28 86.5 Q28 81 36 79 H64 Q72 81 72 86.5 V87.5 Q72 90.5 68 90.5 H32 Q28 90.5 28 87.5 Z"/>
    <path class="pd" d="M38 83.5 H62"/><rect class="pa" x="40" y="79" width="20" height="1.2" rx=".6"/>`,
  b: `<circle class="pb" cx="50" cy="15.5" r="5"/>
    <path class="pb" d="M50 22.5 Q64 31.5 66 46 Q67.5 57 59 63.5 Q55 66.5 50 67.5 Q45 66.5 41 63.5 Q32.5 57 34 46 Q36 31.5 50 22.5 Z"/>
    <path class="ph" d="M45.5 29.5 Q52 26 58 32.5 Q52 31 47.5 37 Q44.5 34 45.5 29.5 Z"/>
    <path class="pd" d="M50 32.5 V56 M43.5 42.5 H56.5"/>
    <rect class="pb" x="35.5" y="66" width="29" height="6.5" rx="3.25"/>
    <path class="pb" d="M29 86.5 Q29 81 37 79 H63 Q71 81 71 86.5 V87.5 Q71 90.5 67 90.5 H33 Q29 90.5 29 87.5 Z"/>
    <path class="pd" d="M38 83.5 H62"/><rect class="pa" x="40" y="79" width="20" height="1.2" rx=".6"/>`,
  q: `<circle class="pb" cx="26" cy="32.5" r="3.7"/><circle class="pb" cx="37" cy="25.5" r="3.7"/><circle class="pb" cx="50" cy="21.5" r="4.1"/><circle class="pb" cx="63" cy="25.5" r="3.7"/><circle class="pb" cx="74" cy="32.5" r="3.7"/>
    <path class="pb" d="M26 36.5 Q28 47 34 59.5 Q36 65.5 38 67.5 H62 Q64 65.5 66 59.5 Q72 47 74 36.5 L65 47.5 L59 30.5 L53 45.5 L50 28.5 L47 45.5 L41 30.5 L35 47.5 Z"/>
    <path class="ph" d="M42.5 41.5 Q50 35.5 57.5 41.5 Q50 39.5 44 47.5 Z"/>
    <path class="pd" d="M38 61.5 H62 M40 67.5 H60"/>
    <rect class="pb" x="35" y="66.5" width="30" height="6.5" rx="3.25"/>
    <path class="pb" d="M28 86.5 Q28 81 36 79 H64 Q72 81 72 86.5 V87.5 Q72 90.5 68 90.5 H32 Q28 90.5 28 87.5 Z"/>
    <path class="pd" d="M38 83.5 H62"/><rect class="pa" x="40" y="79" width="20" height="1.2" rx=".6"/>`,
  k: `<path class="pb" d="M46 9.5 H54 V17.5 H62 V25.5 H54 V33.5 H46 V25.5 H38 V17.5 H46 Z"/>
    <path class="pb" d="M31 39.5 Q40 32.5 50 36.5 Q60 32.5 69 39.5 Q71.5 41 70 44.5 L66 67.5 H34 L30 44.5 Q28.5 41 31 39.5 Z"/>
    <path class="ph" d="M38 42.5 Q45 38.5 50 41.5 Q45 42.5 40 48.5 Q37 46.5 38 42.5 Z"/>
    <path class="pd" d="M50 43.5 V61.5 M41 47.5 Q45 53.5 44 61.5 M59 47.5 Q55 53.5 56 61.5"/>
    <rect class="pb" x="35" y="66.5" width="30" height="6.5" rx="3.25"/>
    <path class="pb" d="M28 86.5 Q28 81 36 79 H64 Q72 81 72 86.5 V87.5 Q72 90.5 68 90.5 H32 Q28 90.5 28 87.5 Z"/>
    <path class="pd" d="M38 83.5 H62"/><rect class="pa" x="40" y="79" width="20" height="1.2" rx=".6"/>`,
};

export const PIECE_NAMES = {
  p: "Pawn",
  r: "Rook",
  n: "Knight",
  b: "Bishop",
  q: "Queen",
  k: "King",
};

const SVG_NS = "http://www.w3.org/2000/svg";

export function isWhiteSymbol(symbol) {
  return symbol === symbol.toUpperCase();
}

/** Create an SVG element for a FEN piece symbol (e.g. "P", "n"). */
export function createPieceSvg(symbol, extraClass = "") {
  const isWhite = isWhiteSymbol(symbol);
  const type = symbol.toLowerCase();
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute(
    "class",
    `piece ${isWhite ? "piece-white" : "piece-black"} ${extraClass}`.trim()
  );
  svg.innerHTML = SHAPES[type] || "";
  return svg;
}

/** Parse a FEN board field into an 8x8 array of piece symbols or null. */
export function fenToBoard(fen) {
  const rows = [];
  const placement = (fen || "").split(" ")[0];
  for (const rankStr of placement.split("/")) {
    const row = [];
    for (const ch of rankStr) {
      if (/\d/.test(ch)) {
        const n = Number(ch);
        for (let i = 0; i < n; i++) row.push(null);
      } else {
        row.push(ch);
      }
    }
    while (row.length < 8) row.push(null);
    rows.push(row);
  }
  while (rows.length < 8) rows.push(new Array(8).fill(null));
  return rows;
}

/** Find the square name of a side's king in a FEN (or null). */
export function findKingSquare(fen, side) {
  const target = side === "white" ? "K" : "k";
  const rows = fenToBoard(fen);
  for (let r = 0; r < 8; r++) {
    for (let f = 0; f < 8; f++) {
      if (rows[r][f] === target) {
        return "abcdefgh"[f] + (8 - r);
      }
    }
  }
  return null;
}
