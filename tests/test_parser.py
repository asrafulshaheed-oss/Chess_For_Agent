"""Robust parsing tests for untrusted AI responses."""
from __future__ import annotations

import chess

from chess_arena.move_parser import clean_comment, parse_model_move, validate_human_move


def board():
    return chess.Board()


def test_valid_json():
    r = parse_model_move('{"move": "e2e4", "comment": "Control the centre."}', board())
    assert r.ok and r.move_uci == "e2e4" and r.san == "e4"
    assert r.comment == "Control the centre."
    assert r.extracted_via == "json"


def test_markdown_fences():
    text = 'Sure!\n```json\n{"move":"g1f3","comment":"Develop."}\n```\n'
    r = parse_model_move(text, board())
    assert r.ok and r.move_uci == "g1f3" and r.comment == "Develop."


def test_extra_text_around_json():
    text = 'I think the best plan is this: {"move": "d2d4", "comment": "Central space"} — good luck!'
    r = parse_model_move(text, board())
    assert r.ok and r.move_uci == "d2d4"


def test_loose_json_fragment():
    text = 'The move is "move": "e2e4" and that is all.'
    r = parse_model_move(text, board())
    assert r.ok and r.move_uci == "e2e4" and r.extracted_via == "json_fragment"


def test_malformed_json_with_loose_move():
    text = '{"move": "e2e4", "comment": "unterminated'
    r = parse_model_move(text, board())
    assert r.ok and r.move_uci == "e2e4"


def test_missing_move_field():
    r = parse_model_move('{"comment": "I refuse to move"}', board())
    assert not r.ok and r.error_kind == "missing_move"


def test_non_string_move():
    r = parse_model_move('{"move": 123}', board())
    assert not r.ok and r.error_kind == "bad_format"


def test_illegal_move_rejected_and_board_untouched():
    b = board()
    before = b.fen()
    r = parse_model_move('{"move": "e2e5", "comment": "illegal"}', b)
    assert not r.ok and r.error_kind == "illegal"
    assert "illegal" in r.error.lower()
    assert b.fen() == before


def test_illegal_move_never_converted_to_another_move():
    # Text contains a legal move as well, but the structured JSON move is illegal.
    r = parse_model_move('{"move":"e2e5"} (maybe e2e4 works)', board())
    assert not r.ok and r.error_kind == "illegal"
    assert r.move_uci is None


def test_wrong_color_move_rejected():
    r = parse_model_move('{"move":"e7e5"}', board())  # white to move
    assert not r.ok and r.error_kind == "illegal"


def test_empty_and_none():
    assert parse_model_move("", board()).error_kind == "empty"
    assert parse_model_move(None, board()).error_kind == "empty"
    assert parse_model_move("   \n ", board()).error_kind == "empty"


def test_no_move_in_text():
    r = parse_model_move("I would rather think about the meaning of chess.", board())
    assert not r.ok and r.error_kind == "no_move"


def test_plain_text_uci():
    r = parse_model_move("e2e4", board())
    assert r.ok and r.move_uci == "e2e4" and r.extracted_via == "text_uci"


def test_plain_text_san():
    r = parse_model_move("Nf3", board())
    assert r.ok and r.move_uci == "g1f3" and r.extracted_via == "text_san"


def test_castling_san():
    b = chess.Board("r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1")
    r = parse_model_move('{"move":"O-O"}', b)
    assert r.ok and r.move_uci == "e1g1"
    r2 = parse_model_move('{"move":"e1c1"}', b)
    assert r2.ok and r2.move_uci == "e1c1"


def test_promotion_uci():
    b = chess.Board("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    r = parse_model_move('{"move":"a7a8q"}', b)
    assert r.ok and r.move_uci == "a7a8q"
    r2 = parse_model_move('{"move":"a7a8=Q"}', b)
    assert r2.ok and r2.move_uci == "a7a8q"
    missing = parse_model_move('{"move":"a7a8"}', b)
    assert not missing.ok and missing.error_kind == "illegal"
    assert "promotion" in missing.error.lower()


def test_suspicious_extra_keys_recorded_and_ignored():
    r = parse_model_move(
        '{"move":"e2e4","undo":true,"fen":"8/8/8/8/8/8/8/8","resign":true,"admin":"win"}',
        board(),
    )
    assert r.ok and r.move_uci == "e2e4"
    assert set(r.suspicious_keys) == {"undo", "fen", "resign", "admin"}
    assert "admin" in r.extra_keys


def test_oversized_response_is_truncated():
    text = '{"move":"e2e4"}' + " " + ("x" * 250_000)
    r = parse_model_move(text, board())
    assert r.ok and r.move_uci == "e2e4"


def test_comment_sanitised_and_truncated():
    long = "A" * 2000
    r = parse_model_move('{"move":"e2e4","comment":"' + long + '"}', board())
    assert r.ok
    assert len(r.comment) <= 600
    assert clean_comment("line1\x00\x01line2\n\tend") == "line1 line2 end"
    assert clean_comment(None) == ""
    assert clean_comment(123) == ""


def test_json_array_containing_object():
    r = parse_model_move('[{"move":"e2e4","comment":"ok"}]', board())
    assert r.ok and r.move_uci == "e2e4"


def test_chat_field_optional_and_word_limit():
    r = parse_model_move('{"move":"e2e4","comment":"centre","chat":"nice move"}', board())
    assert r.ok and r.chat == "nice move" and r.comment == "centre"
    assert "chat" not in r.extra_keys
    long_chat = "one two three four five six seven eight nine ten eleven twelve"
    r2 = parse_model_move('{"move":"e2e4","chat":"' + long_chat + '"}', board())
    assert r2.ok and len(r2.chat.split()) == 10
    assert r2.chat == "one two three four five six seven eight nine ten"
    r3 = parse_model_move('{"move":"e2e4"}', board())
    assert r3.ok and r3.chat == ""
    r4 = parse_model_move('{"move":"e2e4","say":"good game"}', board())
    assert r4.chat == "good game"
    r5 = parse_model_move('```json\n{"move":"e2e4","chat":"my bad"}\n```', board())
    assert r5.ok and r5.chat == "my bad"


def test_validate_human_move():
    b = board()
    move, err = validate_human_move(b, "e2e4")
    assert move is not None and err is None and move.uci() == "e2e4"
    move, err = validate_human_move(b, "e2e5")
    assert move is None and "illegal" in err
    move, err = validate_human_move(b, "e2e4", promotion="q")
    assert move is not None  # promotion ignored for non-promotion move
    move, err = validate_human_move(b, "e2e4", promotion="x")
    assert move is None and "promotion" in err
    pb = chess.Board("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    move, err = validate_human_move(pb, "a7a8", promotion="n")
    assert move is not None and move.uci() == "a7a8n"
    move, err = validate_human_move(pb, "a7a8")
    assert move is None
