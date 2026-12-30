// Self-contained SVG chess pieces (stone & forest palette).

const SHAPES = {
  p: `
    <circle class="piece-body" cx="50" cy="29" r="11"/>
    <path class="piece-body" d="M39 42 Q50 38 61 42 L58 70 H42 Z"/>
    <rect class="piece-body" x="34" y="40" width="32" height="7" rx="3.5"/>
    <path class="piece-body" d="M31 86 Q31 75 41 73 H59 Q69 75 69 86 Z"/>
    <rect class="piece-body" x="28" y="85" width="44" height="6" rx="3"/>`,
  r: `
    <path class="piece-body" d="M29 23 H39 V31 H45 V23 H55 V31 H61 V23 H71 V39 L64 45 V72 L71 77 V86 H29 V77 L36 72 V45 L29 39 Z"/>
    <rect class="piece-body" x="27" y="85" width="46" height="6" rx="3"/>
    <path class="piece-detail" d="M42 50 H58 M42 58 H58"/>`,
  n: `
    <path class="piece-body" d="M34 85 Q33 68 42 57 Q36 52 34 44 Q40 35 48 33 L50 23 L59 29 Q73 34 77 50 Q79 62 70 68 L68 85 Z"/>
    <circle class="piece-dot" cx="57" cy="45" r="2.6"/>
    <path class="piece-detail" d="M44 46 Q50 40 54 36 M46 58 Q56 54 64 60"/>
    <rect class="piece-body" x="28" y="85" width="44" height="6" rx="3"/>`,
  b: `
    <circle class="piece-body" cx="50" cy="18" r="5"/>
    <path class="piece-body" d="M50 25 Q67 37 64 53 Q61 63 50 66 Q39 63 36 53 Q33 37 50 25 Z"/>
    <path class="piece-detail" d="M50 34 V53 M44 44 H56"/>
    <rect class="piece-body" x="35" y="64" width="30" height="7" rx="3.5"/>
    <path class="piece-body" d="M33 86 Q33 76 42 74 H58 Q67 76 67 86 Z"/>
    <rect class="piece-body" x="28" y="85" width="44" height="6" rx="3"/>`,
  q: `
    <circle class="piece-body" cx="27" cy="33" r="4"/>
    <circle class="piece-body" cx="38" cy="26" r="4"/>
    <circle class="piece-body" cx="50" cy="22" r="4.5"/>
    <circle class="piece-body" cx="62" cy="26" r="4"/>
    <circle class="piece-body" cx="73" cy="33" r="4"/>
    <path class="piece-body" d="M27 37 L37 66 H63 L73 37 L62 48 L56 31 L50 47 L44 31 L38 48 Z"/>
    <rect class="piece-body" x="35" y="65" width="30" height="7" rx="3.5"/>
    <path class="piece-body" d="M32 86 Q32 76 41 74 H59 Q68 76 68 86 Z"/>
    <rect class="piece-body" x="27" y="85" width="46" height="6" rx="3"/>`,
  k: `
    <path class="piece-body" d="M45 11 H55 V20 H64 V29 H55 V38 H45 V29 H36 V20 H45 Z"/>
    <path class="piece-body" d="M32 40 Q40 34 50 39 Q60 34 68 40 L64 68 H36 Z"/>
    <rect class="piece-body" x="35" y="66" width="30" height="7" rx="3.5"/>
    <path class="piece-body" d="M32 86 Q32 76 41 74 H59 Q68 76 68 86 Z"/>
    <rect class="piece-body" x="27" y="85" width="46" height="6" rx="3"/>`,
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
