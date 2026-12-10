"""Golden cases for matching. Every past false match becomes a case here."""

from moover.matcher import compare, find
from moover.models import Prefs, Track
from moover.normalize import parse_title


def T(title, *artists, id="x", **kw):
    kw.setdefault("duration", 200)
    return Track(service="s", id=id, title=title, artists=tuple(artists) or ("Artist",), **kw)


class FakeCatalog:
    def __init__(self, tracks):
        self.tracks = tracks

    def by_isrc(self, isrc):
        return [t for t in self.tracks if t.isrc == isrc]

    def search(self, query):
        return self.tracks


def score(a, b):
    return compare(a, b).score


# Identity: must NOT match


def test_extra_title_words_and_other_artist_are_missing():
    src = T("Oiseau", "Django")
    m = find(src, FakeCatalog([T("Oiseau de minuit", "Django Santana")]), Prefs())
    assert m.status == "missing"
    assert score(src, T("Oiseau de minuit", "Django")) == 0
    assert score(src, T("Oiseau", "Django Santana")) == 0


def test_strict_version_tags_veto():
    studio = T("Song", "A")
    for other in ["Song - Live at Wembley", "Song (Acoustic)", "Song (Instrumental)",
                  "Song (Sped Up)", "Song (Karaoke Version)", "Song [Demo]", "Song (Taylor's Version)",
                  "Song (Originally Performed by A) [Karaoke]", "Song (French Version)"]:
        assert score(studio, T(other, "A")) == 0, other


def test_remixer_must_match():
    assert score(T("Song - X Remix", "A"), T("Song (Y Remix)", "A")) == 0
    assert score(T("Song - X Remix", "A"), T("Song (X Remix)", "A")) >= 0.95


def test_part_numbers_differ():
    assert score(T("Song (Pt. 2)", "A"), T("Song (Part 1)", "A")) == 0


def test_duration_far_off_vetoes():
    assert score(T("Song", "A", duration=200), T("Song", "A", duration=245)) == 0


def test_artist_substring_is_not_enough():
    assert score(T("Song", "Fire"), T("Song", "Earth, Wind & Fire")) == 0


# Identity: must match


def test_remaster_suffix_vs_version_field():
    assert score(T("Song - 2011 Remaster", "A"), T("Song", "A", version="Remastered 2011")) >= 0.95


def test_feat_in_title_vs_artist_list():
    assert score(T("Song (feat. B)", "A"), T("Song", "A", "B")) >= 0.95


def test_joined_artist_string():
    assert score(T("One Kiss", "Calvin Harris", "Dua Lipa"), T("One Kiss", "Calvin Harris & Dua Lipa")) >= 0.95


def test_accents_and_punctuation():
    assert score(T("Café Don't Stop!", "Beyoncé"), T("Cafe Dont Stop", "Beyonce")) >= 0.95


def test_same_isrc_other_script_goes_to_review_not_missing():
    src = T("First Love", "Hikaru Utada", isrc="JPTO09901234")
    cand = T("ファースト・ラブ", "宇多田ヒカル", isrc="JPTO09901234")
    m = find(src, FakeCatalog([cand]), Prefs())
    assert m.status == "review"


def test_unknown_duration_asks_user():
    src = T("Song", "A", duration=None)
    assert find(src, FakeCatalog([T("Song", "A")]), Prefs()).status == "review"


def test_radio_edit_is_soft():
    c = compare(T("Song", "A", duration=240), T("Song (Radio Edit)", "A", duration=200))
    assert 0 < c.score < 0.95 and c.reasons


# Preference: pick the best version


def test_prefers_hires_then_explicit_then_album():
    src = T("Song", "A", isrc="ISRC1")
    lo = T("Song", "A", id="lo", isrc="ISRC1", bit_depth=16, sample_rate=44.1, explicit=True)
    hi = T("Song", "A", id="hi", isrc="ISRC1", bit_depth=24, sample_rate=96, explicit=True)
    clean_hi = T("Song", "A", id="clean", isrc="ISRC1", bit_depth=24, sample_rate=192, explicit=False)
    comp = T("Song", "A", id="comp", isrc="ISRC1", bit_depth=24, sample_rate=96, explicit=True,
             album_type="compilation")
    m = find(src, FakeCatalog([lo, comp, clean_hi, hi]), Prefs())
    assert m.status == "matched" and m.best.id == "hi"
    assert find(src, FakeCatalog([lo, clean_hi]), Prefs(explicit="avoid")).best.id == "clean"


def test_clean_and_explicit_with_different_isrc_both_found_by_search():
    src = T("Song", "A", isrc="EXPL")
    clean = T("Song", "A", id="clean", isrc="CLEAN", explicit=False)
    expl = T("Song", "A", id="expl", isrc="OTHER", explicit=True)
    assert find(src, FakeCatalog([clean, expl]), Prefs()).best.id == "expl"


def test_parse_title():
    p = parse_title("Song (feat. B & C) - 2011 Remaster")
    assert p.core == "song" and p.tags == {"remaster"} and set(p.feats) == {"b", "c"}
    assert parse_title("Song (Interlude)").core == "song interlude"
