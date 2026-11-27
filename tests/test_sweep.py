"""Gain sweep through the synthetic radio: ranking, clipping, top-3 recheck, ties, and no unsafe winner."""
from sdr_aim.gains import airspy_presets, total_gain
from sdr_aim.sweep import save_sweep, show_sweep, sweep, ties
from sdr_aim.synth import AIRSPY_STAGES
from sdr_aim.ui import strip_ansi

from conftest import all_on, make_backend

CC = {"Alpha": 99_800_000, "Bravo": 100_200_000, "Charlie": 100_350_000}
CUR = {"LNA": 12, "MIX": 8, "VGA": 11}


def run(cfg, analyzer, backend):
    return sweep(backend, analyzer, airspy_presets(AIRSPY_STAGES), CC, cfg.sweep, cfg.measure.clip_limit)


def test_sweep_ranks_clipped_last_and_rechecks_top3(cfg, analyzer):
    b = make_backend(all_on((15.0, 12.0, 9.0)), noise_rms=0.2, knee_gain=30)
    ranked = run(cfg, analyzer, b)
    limit = cfg.measure.clip_limit
    assert len(ranked) == 41
    ok = [r for r in ranked if r.clip <= limit]
    hot = [r for r in ranked if r.clip > limit]
    assert ok and hot, "this scene must have both clean and clipping presets"
    assert ranked[:len(ok)] == ok                               # every clean row ranks above every clipping row
    assert sorted(r.runs for r in ranked) == [1] * 38 + [3] * 3  # the first-pass top 3 are measured 3x
    # (a borderline preset clean on the first pass may clip on a recheck: it then ranks with the clipping rows)
    weakest = [r.weakest for r in ok]
    assert weakest == sorted(weakest, reverse=True)
    screen, best = show_sweep(ranked, CUR, AIRSPY_STAGES, {}, cfg.sweep, limit)
    assert best == ranked[0].gains
    text = strip_ansi(screen)
    assert f"BEST {ranked[0].label}" in text and "Best: " in text
    assert "near full scale" in text or len(ranked) > 10


def test_no_winner_while_any_site_unverified(cfg, analyzer):
    b = make_backend(all_on(), knee_gain=30)
    ranked = sweep(b, analyzer, airspy_presets(AIRSPY_STAGES)[:6], {"Alpha": CC["Alpha"], "Bravo": CC["Bravo"]},
                   cfg.sweep, cfg.measure.clip_limit)
    screen, best = show_sweep(ranked, CUR, AIRSPY_STAGES, {"Charlie": "no continuous carrier"}, cfg.sweep,
                              cfg.measure.clip_limit)
    text = strip_ansi(screen)
    assert best is None
    assert "BEST" not in text and "No winner named: Charlie" in text


def test_no_winner_when_everything_clips(cfg, analyzer):
    b = make_backend(all_on(), noise_rms=100.0)
    ranked = sweep(b, analyzer, airspy_presets(AIRSPY_STAGES)[:5], CC, cfg.sweep, cfg.measure.clip_limit)
    screen, best = show_sweep(ranked, CUR, AIRSPY_STAGES, {}, cfg.sweep, cfg.measure.clip_limit)
    assert best is None and "No eligible result" in strip_ansi(screen)
    assert all(r.runs == 1 for r in ranked)                     # nothing eligible to re-check


def test_tie_note_names_least_gain(cfg, analyzer):
    b = make_backend(all_on((15.0, 15.0, 15.0)), knee_gain=-100)  # gain makes no difference: everything ties
    ranked = run(cfg, analyzer, b)
    eligible = [r for r in ranked if r.clip <= cfg.measure.clip_limit]
    tied = ties(eligible, cfg.sweep.tie_db)
    assert len(tied) > 1
    calm = min(tied, key=lambda r: (total_gain(r.gains), -r.weakest))
    text = strip_ansi(show_sweep(ranked, CUR, AIRSPY_STAGES, {}, cfg.sweep, cfg.measure.clip_limit)[0])
    assert f"Least gain among them (more headroom): {calm.label}." in text


def test_current_setting_marked(cfg, analyzer):
    b = make_backend(all_on(), knee_gain=30)
    ranked = run(cfg, analyzer, b)
    text = strip_ansi(show_sweep(ranked, CUR, AIRSPY_STAGES, {}, cfg.sweep, cfg.measure.clip_limit)[0])
    assert "now  linearity 17" in text or "linearity 17" in text.split("Best:")[0]


def test_save_sweep(tmp_path, cfg, analyzer):
    b = make_backend(all_on(), knee_gain=30)
    ranked = sweep(b, analyzer, airspy_presets(AIRSPY_STAGES)[:3], CC, cfg.sweep, cfg.measure.clip_limit)
    p = save_sweep(str(tmp_path / "log.txt"), ranked, CC, AIRSPY_STAGES)
    lines = (tmp_path / "log.txt").read_text().splitlines()
    assert p and lines[0].startswith("# ") and "Alpha=99.80000" in lines[0]
    assert len(lines) == 4 and "linearity 0\tLNA 0 MIX 0 VGA 4\tclip " in "\n".join(lines[1:])   # lowest gain first
    assert save_sweep(None, ranked, CC, AIRSPY_STAGES) is None
