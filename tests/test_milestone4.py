"""Milestone 4 end-to-end tests for Modes 1-4 pipelines and CLI JSON-lines entrypoint."""

import json
from pathlib import Path
import subprocess
import sys

import chess
import chess.polyglot
import pytest

from deepscout_mimic.cli import main as cli_main
from deepscout_mimic.tuner import CustomEngineProfile

REPO_ROOT = Path(__file__).resolve().parents[1]
MIMIC_EXE = REPO_ROOT / "engines" / "sf_classical_mimic.exe"

requires_mimic_exe = pytest.mark.skipif(
    not MIMIC_EXE.is_file(),
    reason=f"Compiled SF_classical mimic binary not present at {MIMIC_EXE}",
)

_FIXTURE_PGN = """[Event "G1"]
[White "Kasparov"]
[Black "Opp1"]
[Result "1-0"]
[WhiteElo "2800"]
[BlackElo "2700"]

1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 8. c3 O-O 9. h3 Na5 10. Bc2 c5 11. d4 Qc7 12. Nbd2 cxd4 13. cxd4 Nc6 14. Nb3 a5 15. Be3 a4 16. Nbd2 Bd7 17. Rc1 Qb7 18. Nf1 Rfc8 19. Ng3 g6 1-0

[Event "G2"]
[White "Opp2"]
[Black "Kasparov"]
[Result "1-0"]
[WhiteElo "2750"]
[BlackElo "2800"]

1. d4 Nf6 2. c4 g6 3. Nc3 Bg7 4. e4 d6 5. Nf3 O-O 6. Be2 e5 7. O-O Nc6 8. d5 Ne7 9. Ne1 Nd7 10. Be3 f5 11. f3 f4 12. Bf2 g5 13. Rc1 Ng6 14. c5 Nxc5 15. b4 Na6 16. Nb5 Bd7 17. Nxa7 Rxa7 18. Bxa7 b6 1-0

[Event "G3"]
[White "Kasparov"]
[Black "Opp3"]
[Result "1-0"]
[WhiteElo "2800"]
[BlackElo "2720"]

1. e4 c5 2. Nf3 d6 3. d4 cxd4 4. Nxd4 Nf6 5. Nc3 a6 6. Be3 e5 7. Nb3 Be6 8. f3 Be7 9. Qd2 O-O 10. O-O-O Nbd7 11. g4 b5 12. g5 b4 13. Ne2 Ne8 14. f4 a5 15. f5 a4 16. Nbd4 exd4 17. Nxd4 Bxa2 18. Nc6 Qc7 19. Nxe7+ Kh8 1-0
"""


def _write_fixture_pgn(tmp_path: Path) -> Path:
    pgn = tmp_path / "kasparov_sample.pgn"
    pgn.write_text(_FIXTURE_PGN, encoding="utf-8")
    return pgn


@requires_mimic_exe
def test_mode1_and_mode4_cli_json_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Mode 1 (Player Emulator) & Mode 4 (Anti-Player Emulator) CLI produce valid DeepScout profiles."""
    pgn = _write_fixture_pgn(tmp_path)
    out1 = tmp_path / "m1"
    out4 = tmp_path / "m4"

    rc1 = cli_main([
        "emulator",
        "--source", str(pgn),
        "--player", "Kasparov",
        "--engine", str(MIMIC_EXE),
        "--output-dir", str(out1),
        "--trials", "2",
        "--workers", "1",
        "--depth", "4",
        "--elo", "2650",
        "--weights", "Weight_Pawns", "Weight_Mobility", "Weight_Trades",
        "--json",
    ])
    assert rc1 == 0
    lines1 = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    res1 = lines1[-1]
    assert res1["type"] == "result"
    prof1_path = Path(res1["data"]["profile_path"])
    assert prof1_path.is_file()
    prof1 = CustomEngineProfile.model_validate_json(prof1_path.read_text(encoding="utf-8"))
    assert prof1.id == "mimic_kasparov"
    assert prof1.options["UCI_LimitStrength"] is True
    assert prof1.options["UCI_Elo"] == 2650

    rc4 = cli_main([
        "anti-emulator",
        "--source", str(pgn),
        "--player", "Kasparov",
        "--engine", str(MIMIC_EXE),
        "--output-dir", str(out4),
        "--elo", "2600",
        "--json",
    ])
    assert rc4 == 0
    lines4 = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    res4 = lines4[-1]
    assert res4["type"] == "result"
    prof4_path = Path(res4["data"]["profile_path"])
    assert prof4_path.is_file()
    prof4 = CustomEngineProfile.model_validate_json(prof4_path.read_text(encoding="utf-8"))
    assert prof4.id == "anti_kasparov"
    assert prof4.options["UCI_Elo"] == 2600
    assert "Weight_KingDefense" in prof4.options and "Weight_Trades" in prof4.options


@requires_mimic_exe
def test_mode2_and_mode3_repertoire_books_and_cli_subprocess(tmp_path: Path) -> None:
    """Mode 2 (Player Repertoire) & Mode 3 (Anti-Player Repertoire) build valid Polyglot .bin books via CLI."""
    pgn = _write_fixture_pgn(tmp_path)
    bin2 = tmp_path / "kasparov_rep.bin"
    pgn2 = tmp_path / "kasparov_rep.pgn"
    bin3 = tmp_path / "anti_kasparov.bin"
    pgn3 = tmp_path / "anti_kasparov.pgn"

    # Run Mode 2 via real CLI subprocess (verifying python -m deepscout_mimic.cli)
    proc2 = subprocess.run(
        [
            sys.executable, "-m", "deepscout_mimic.cli", "repertoire",
            "--source", str(pgn),
            "--player", "Kasparov",
            "--output-bin", str(bin2),
            "--output-pgn", str(pgn2),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload2 = json.loads(proc2.stdout.strip().splitlines()[-1])
    assert payload2["type"] == "result"
    assert payload2["data"]["book_entries_written"] > 0
    assert bin2.is_file() and pgn2.is_file()

    # Verify Kasparov's 1. e4 is recorded in Mode 2 book with frequency weight = 2 * 10 = 20
    with chess.polyglot.open_reader(bin2) as reader:
        entries = list(reader.find_all(chess.Board()))
        assert len(entries) == 1
        assert entries[0].move == chess.Move.from_uci("e2e4")
        assert entries[0].weight == 20

    # Run Mode 3 (Anti-Player Repertoire) targeting Kasparov's loss (G2: 1. d4) with live engine reinforcement
    proc3 = subprocess.run(
        [
            sys.executable, "-m", "deepscout_mimic.cli", "anti-repertoire",
            "--source", str(pgn),
            "--player", "Kasparov",
            "--output-bin", str(bin3),
            "--output-pgn", str(pgn3),
            "--engine", str(MIMIC_EXE),
            "--depth", "4",
            "--max-win-rate", "0.50",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    payload3 = json.loads(proc3.stdout.strip().splitlines()[-1])
    assert payload3["type"] == "result"
    assert payload3["data"]["book_entries_written"] > 0
    assert bin3.is_file() and pgn3.is_file()

    # Verify 1. d4 (the line where Kasparov lost G2) is in the Mode 3 counter-repertoire book
    with chess.polyglot.open_reader(bin3) as reader:
        counter_moves = {e.move.uci() for e in reader.find_all(chess.Board())}
        assert "d2d4" in counter_moves


def test_three_axis_eas_confidence_damping_and_warm_start_prior() -> None:
    """3-axis EAS fingerprint separates simplifiers from sacrificial attackers and damps low-sample noise."""
    from deepscout_mimic.duckdb_source import EASStyleVector

    simplifier = EASStyleVector(
        player_name="Simplifier",
        games_analyzed=80,
        games_with_valid_result=80,
        wins=30,
        draws=40,
        losses=10,
        total_sacs=0,
        early_sacs=0,
        short_wins=4,
        bad_draws=2,
        trade_rate=0.10,
        equal_trade_rate=0.10,
        eas_score=40.0,
        sac_appetite=38.0,
        positional_pressure=46.0,
        trade_appetite=74.0,
        sample_confidence=0.80,
    )
    attacker = EASStyleVector(
        player_name="Attacker",
        games_analyzed=80,
        games_with_valid_result=80,
        wins=50,
        draws=10,
        losses=20,
        total_sacs=35,
        early_sacs=30,
        short_wins=42,
        bad_draws=0,
        trade_rate=0.05,
        equal_trade_rate=0.04,
        eas_score=78.0,
        sac_appetite=76.0,
        positional_pressure=80.0,
        trade_appetite=39.0,
        sample_confidence=0.80,
    )
    low_conf_attacker = attacker.model_copy(update={"games_analyzed": 3, "sample_confidence": 0.14})

    anti_simp = simplifier.suggested_anti_weights()
    anti_att = attacker.suggested_anti_weights()
    anti_low = low_conf_attacker.suggested_anti_weights()

    # Against a simplifier, Mode 4 refuses trades (< 100) and attacks; against an attacker, Mode 4 simplifies (> 100) and defends
    assert anti_simp["Weight_Trades"] < 95
    assert anti_simp["Weight_KingAttack"] > 105
    assert anti_att["Weight_Trades"] > 110
    assert anti_att["Weight_KingDefense"] > 115

    # Low sample confidence shrinks extreme weights back toward neutral 100
    assert abs(anti_low["Weight_KingDefense"] - 100) < abs(anti_att["Weight_KingDefense"] - 100)

    # Mimic priors move in the opposite direction of anti-weights
    mimic_simp = simplifier.suggested_mimic_weights()
    mimic_att = attacker.suggested_mimic_weights()
    assert mimic_simp["Weight_Trades"] > 105
    assert mimic_att["Weight_KingAttack"] > 115
    assert all(w % 5 == 0 for w in mimic_att.values())

    # Verify one-sided anti-deflation guard: mean > 100 must NOT discount gap; mean < 100 MUST rescale up
    from deepscout_mimic.duckdb_source import MiddlegameSample
    from deepscout_mimic.engine_manager import AnalysisResult
    from deepscout_mimic.tuner import evaluate_fen_batch

    b = chess.Board()
    sample = MiddlegameSample(
        game_id="g1",
        fen=b.fen(),
        player_move_uci="g2g4",
        fullmove_number=12,
        piece_count=32,
        zobrist_hash=0,
    )

    class FixedRawGapEval:
        def reconfigure(self, options: dict, clear_hash: bool = True) -> None:
            pass

        def analyze(self, board: chess.Board, depth_limit: int = 0, time_limit: float = 0.0, multipv: int = 1, root_moves=None):
            mv = root_moves[0] if root_moves else chess.Move.from_uci("e2e4")
            cp = 50 if root_moves else 100  # raw gap = 50 cp
            return [AnalysisResult(move=mv, pv=[mv], score_cp=cp, score_mate=None, depth=6)]

    ev = FixedRawGapEval()
    # Inflated weights (mean=170) with normalize_by_weight_scale=True must NOT get a denominator discount (stays 50.0)
    inflated = evaluate_fen_batch(ev, [sample], {"Weight_Pawns": 170}, depth=6, early_stop_enabled=False, normalize_by_weight_scale=True)
    assert inflated.mean_gap_cp == pytest.approx(50.0)

    # Deflated weights (mean=50) with normalize_by_weight_scale=True get rescaled up (50 / 0.50 = 100.0)
    deflated = evaluate_fen_batch(ev, [sample], {"Weight_Pawns": 50}, depth=6, early_stop_enabled=False, normalize_by_weight_scale=True)
    assert deflated.mean_gap_cp == pytest.approx(100.0)

    # Holdout mode (normalize_by_weight_scale=False) always reports fixed raw cp (50.0)
    raw_holdout = evaluate_fen_batch(ev, [sample], {"Weight_Pawns": 50}, depth=6, early_stop_enabled=False, normalize_by_weight_scale=False)
    assert raw_holdout.mean_gap_cp == pytest.approx(50.0)
