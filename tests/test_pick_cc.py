"""pick_cc: the control-channel decision, case by case (power only, never 'decoded')."""
from sdr_aim.ccpick import is_alternate, pick_cc, split
from sdr_aim.config import VerifyConfig

VC = VerifyConfig()            # on_fraction 0.95, clear_db 3
U, A, B = 770_068_750, 771_043_750, 772_418_750


def test_usual_continuous_wins_even_against_a_stronger_alternate():
    f, st = pick_cc({U: (0.97, 8.0), A: (1.0, 25.0)}, U, VC)
    assert f == U and st == "carrier-checked, usual channel" and not is_alternate(st)


def test_long_voice_call_cannot_displace_the_usual_channel():
    # A long call can look continuous for the whole check window; the usual channel still wins.
    f, _ = pick_cc({U: (1.0, 6.0), A: (1.0, 30.0), B: (0.4, 20.0)}, U, VC)
    assert f == U


def test_usual_absent_single_continuous_is_alternate():
    f, st = pick_cc({U: (0.10, 1.0), A: (0.99, 12.0), B: (0.50, 18.0)}, U, VC)
    assert f == A and is_alternate(st)


def test_usual_absent_clear_leader_is_alternate():
    f, st = pick_cc({U: (0.0, 0.0), A: (1.0, 15.0), B: (1.0, 11.9)}, U, VC)
    assert f == A and is_alternate(st)


def test_two_lookalikes_are_ambiguous_and_unverified():
    f, st = pick_cc({U: (0.0, 0.0), A: (1.0, 15.0), B: (1.0, 12.5)}, U, VC)
    assert f is None and st.startswith("ambiguous: 771.04375 and 772.41875 MHz")


def test_nothing_continuous_is_unverified_with_best_named():
    f, st = pick_cc({U: (0.80, 9.0), A: (0.50, 20.0)}, U, VC)
    assert f is None and st == "no continuous carrier (best 770.06875 MHz on 80% of frames)"


def test_threshold_is_inclusive():
    assert pick_cc({U: (0.95, 3.0)}, U, VC)[0] == U
    assert pick_cc({U: (0.9499, 3.0)}, U, VC)[0] is None


def test_pinned_is_still_carrier_checked():
    assert pick_cc({A: (0.99, 5.0)}, U, VC, pinned=A) == (A, "carrier-checked, pinned")
    f, st = pick_cc({A: (0.60, 5.0)}, U, VC, pinned=A)
    assert f is None and st == "pinned 771.04375 MHz not continuously present (60% of frames)"


def test_site_without_usual_is_not_called_alternate():
    f, st = pick_cc({A: (1.0, 12.0)}, None, VC)
    assert f == A and st == "carrier-checked" and not is_alternate(st)


def test_split():
    ver = {"S1": (U, "carrier-checked, usual channel"), "S2": (None, "no continuous carrier (...)"),
           "S3": (A, "carrier-checked, ALTERNATE channel (usual one absent)")}
    cc, unv, labels = split(ver)
    assert cc == {"S1": U, "S3": A} and list(unv) == ["S2"] and is_alternate(labels["S3"])
