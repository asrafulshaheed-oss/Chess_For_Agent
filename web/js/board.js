// Interactive chessboard rendered from the authoritative FEN + legal move list.

import { createPieceSvg, fenToBoard, findKingSquare } from "./pieces.js";

const FILES = "abcdefgh";
const RANKS = [8, 7, 6, 5, 4, 3, 2, 1];

export class Board {
  constructor(el, { onMove, onSelectChange } = {}) {
    this.el = el;
    this.onMove = onMove || (() => {});
    this.onSelectChange = onSelectChange || (() => {});
    this.fen = null;
    this.legalMoves = [];
    this.orientation = "white";
    this.selected = null;
    this.lastMove = null;
    this.checkSquare = null;
    this.interactive = false;
    this.humanSide = null;
    this.turn = "white";
    this.squareEls = new Map();
    this._build();
  }

  _build() {
    this.el.innerHTML = "";
    this.squareEls.clear();
    const order = this._visualOrder();
    for (const sq of order) {
      const div = document.createElement("div");
      div.className = "square";
      div.dataset.square = sq;
      div.setAttribute("role", "gridcell");
      div.addEventListener("click", () => this._onSquareClick(sq));
      this.el.appendChild(div);
      this.squareEls.set(sq, div);
    }
  }

  _visualOrder() {
    const files = this.orientation === "white" ? FILES.split("") : FILES.split("").reverse();
    const ranks = this.orientation === "white" ? RANKS : [...RANKS].reverse();
    const order = [];
    for (const rank of ranks) {
      for (const file of files) {
        order.push(`${file}${rank}`);
      }
    }
    return order;
  }

  setOrientation(orientation) {
    if (orientation !== "white" && orientation !== "black") return;
    if (this.orientation === orientation) return;
    this.orientation = orientation;
    this._build();
    this.render();
  }

  flip() {
    this.setOrientation(this.orientation === "white" ? "black" : "white");
  }

  /** Update from a server state snapshot. */
  setState(state) {
    this.fen = state.fen || this.fen;
    this.legalMoves = Array.isArray(state.legal_moves) ? state.legal_moves : [];
    this.turn = state.turn || "white";
    this.humanSide = state.human_side || null;
    const history = state.history || [];
    this.lastMove = history.length
      ? { from: history[history.length - 1].uci.slice(0, 2), to: history[history.length - 1].uci.slice(2, 4) }
      : null;
    this.checkSquare = state.in_check ? findKingSquare(this.fen, this.turn) : null;
    this.interactive =
      state.mode === "human_vs_ai" &&
      state.state === "running" &&
      this.humanSide === this.turn;
    if (!this.interactive) {
      this.selected = null;
    } else if (this.selected) {
      const from = this.selected;
      const hasAny = this.legalMoves.some((m) => m.startsWith(from));
      if (!hasAny) this.selected = null;
    }
    this.render();
  }

  clearSelection() {
    if (this.selected) {
      this.selected = null;
      this.render();
      this.onSelectChange(null);
    }
  }

  _pieceAt(square) {
    const rows = fenToBoard(this.fen);
    const file = FILES.indexOf(square[0]);
    const rank = Number(square[1]);
    const row = 8 - rank;
    if (row < 0 || row > 7 || file < 0 || file > 7) return null;
    return rows[row][file];
  }

  _isOwnPiece(square) {
    const piece = this._pieceAt(square);
    if (!piece) return false;
    const whitePiece = piece === piece.toUpperCase();
    return (this.turn === "white") === whitePiece;
  }

  _targetsFrom(square) {
    return this.legalMoves
      .filter((m) => m.startsWith(square))
      .map((m) => m.slice(2, 4));
  }

  _onSquareClick(square) {
    if (!this.interactive) return;
    if (this.selected) {
      const targets = this._targetsFrom(this.selected);
      if (targets.includes(square) && square !== this.selected) {
        const from = this.selected;
        this.selected = null;
        this.render();
        this.onSelectChange(null);
        this.onMove(from, square);
        return;
      }
    }
    if (this._isOwnPiece(square)) {
      if (this.selected === square) {
        this.selected = null;
        this.render();
        this.onSelectChange(null);
      } else {
        this.selected = square;
        this.render();
        this.onSelectChange(square);
      }
      return;
    }
    if (this.selected) {
      this.selected = null;
      this.render();
      this.onSelectChange(null);
    }
  }

  render() {
    if (!this.fen) return;
    const rows = fenToBoard(this.fen);
    const targets = this.selected ? this._targetsFrom(this.selected) : [];
    const order = this._visualOrder();
    // Re-create squares if orientation changed (order mismatch).
    if (order.some((sq, i) => this.el.children[i]?.dataset.square !== sq)) {
      this._build();
    }
    const bottomRank = this.orientation === "white" ? 1 : 8;
    const leftFile = this.orientation === "white" ? "a" : "h";

    for (const sq of order) {
      const div = this.squareEls.get(sq);
      if (!div) continue;
      const fileIdx = FILES.indexOf(sq[0]);
      const rank = Number(sq[1]);
      // Standard: a1 is dark. (fileIdx + rank) odd => dark.
      const dark = (fileIdx + rank) % 2 === 1;
      div.className = "square " + (dark ? "dark" : "light");
      const piece = rows[8 - rank]?.[fileIdx] || null;

      const classes = ["square", dark ? "dark" : "light"];
      if (this.lastMove && (sq === this.lastMove.from || sq === this.lastMove.to)) classes.push("last-move");
      if (this.selected === sq) classes.push("selected");
      if (this.selected && sq === this.lastMove?.to) classes.push("last-move");
      if (targets.includes(sq)) {
        if (piece) classes.push("legal-capture");
        else classes.push("legal-target");
      }
      if (this.checkSquare === sq) classes.push("check");
      if (this.interactive && (this._isOwnPiece(sq) || targets.includes(sq))) classes.push("interactive");
      if (this.lastMove && sq === this.lastMove.to) classes.push("just-moved");
      div.className = classes.join(" ");

      // Coordinates.
      const coordParts = [];
      if (rank === bottomRank) coordParts.push(`<span class="coord file">${sq[0]}</span>`);
      if (sq[0] === leftFile) coordParts.push(`<span class="coord rank">${sq[1]}</span>`);
      div.innerHTML = coordParts.join("");
      if (piece) {
        div.appendChild(createPieceSvg(piece));
      }
      div.setAttribute(
        "aria-label",
        sq + (piece ? ` ${piece}` : " empty")
      );
    }
    this._animateLastMove();
  }

  _animateLastMove() {
    if (!this.lastMove || !this.squareEls.size) return;
    const key = `${this.lastMove.from}-${this.lastMove.to}-${this.turn}`;
    if (key === this._lastAnimatedKey) return;
    this._lastAnimatedKey = key;
    if (document.body.classList.contains("animations-off")) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const toEl = this.squareEls.get(this.lastMove.to);
    const fromEl = this.squareEls.get(this.lastMove.from);
    if (!toEl || !fromEl) return;
    const piece = toEl.querySelector(".piece");
    if (!piece || !piece.animate) return;
    try {
      const a = toEl.getBoundingClientRect(), b = fromEl.getBoundingClientRect();
      piece.animate(
        [{ transform: `translate(${b.left - a.left}px,${b.top - a.top}px)` }, { transform: "translate(0,0)" }],
        { duration: 190, easing: "cubic-bezier(.22,.61,.36,1)" }
      );
    } catch { /* animation optional */ }
  }
}
