"""Golden cases for matching. Every past false match becomes a case here."""

from reprise.matcher import compare, find
from reprise.models import Prefs, Track
from reprise.normalize import parse_title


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
    # Same title by another artist: never added. Asked only when the length also matches to the second.
    assert score(src, T("Oiseau", "Django Santana", duration=230)) == 0
    assert 0.6 <= score(src, T("Oiseau", "Django Santana")) < 0.95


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
    assert score(T("Song", "Fire"), T("Song", "Earth, Wind & Fire")) < 0.95
    assert score(T("Song", "Fire"), T("Song", "Earth, Wind & Fire", duration=190)) == 0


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


# Albums

from reprise.matcher import compare_album  # noqa: E402
from reprise.models import Album, Artist  # noqa: E402


def A(title, *artists, id="a", **kw):
    kw.setdefault("tracks", 12)
    return Album(service="s", id=id, title=title, artists=tuple(artists) or ("Artist",), **kw)


class AlbumCatalog:
    def __init__(self, albums):
        self.albums = albums

    def by_upc(self, upc):
        return [a for a in self.albums if a.upc == upc]

    def search_albums(self, q):
        return self.albums


def test_album_upc_and_vetoes():
    src = A("Discovery", "Daft Punk", upc="0724384960650")
    assert compare_album(src, A("Discovery", "Daft Punk", upc="724384960650"), Prefs()).score == 0.99
    assert compare_album(src, A("Alive 2007", "Daft Punk"), Prefs()).score == 0
    assert compare_album(src, A("Discovery (Live)", "Daft Punk"), Prefs()).score == 0
    assert compare_album(src, A("Discovery", "Daft Punk", tracks=4), Prefs()).score == 0
    assert compare_album(src, A("Discovery", "Daft Punk Tribute Band"), Prefs()).score == 0


def test_album_edition_preference():
    src = A("Random Access Memories", "Daft Punk", tracks=13)
    std = A("Random Access Memories", "Daft Punk", id="std", tracks=13, bit_depth=16)
    dlx = A("Random Access Memories (10th Anniversary Edition)", "Daft Punk", id="dlx", tracks=22, bit_depth=24)
    assert find(src, AlbumCatalog([dlx, std]), Prefs()).best.id == "std"  # same edition as the source
    m = find(src, AlbumCatalog([dlx, std]), Prefs(edition="deluxe"))
    assert m.status == "matched" and m.best.id == "dlx"


# Artists


class ArtistCatalog:
    def __init__(self, artists, albums):
        self.artists, self.albums = artists, albums

    def search_artists(self, q):
        return self.artists

    def artist_albums(self, artist_id):
        return self.albums.get(artist_id, [])


def R(name, id):
    return Artist(service="s", id=id, title=name)


def test_artist_needs_same_name_and_catalog_evidence():
    src_cat = ArtistCatalog([], {"src": ["Oiseau", "Nuit", "Minuit", "Ciel"]})
    dst = ArtistCatalog([R("Django Santana", "x"), R("Django", "other"), R("Django", "real")],
                        {"real": ["Nuit", "Minuit (Deluxe)"], "other": ["Something Else"]})
    m = find(R("Django", "src"), dst, Prefs(), src_catalog=src_cat)
    assert m.status == "matched" and m.best.id == "real"
    assert {c.item.id: c.score for c in m.candidates}["x"] == 0


def test_artist_without_evidence_is_asked_and_known_mapping_wins():
    src_cat = ArtistCatalog([], {"src": ["A", "B"]})
    dst = ArtistCatalog([R("The Band", "1")], {"1": ["Z"]})
    assert find(R("Band", "src"), dst, Prefs(), src_catalog=src_cat).status == "review"
    assert find(R("Band", "src"), dst, Prefs(), src_catalog=src_cat, known_artist="1").status == "matched"


# Cases from the first live transfers (Spotify to TIDAL)


def test_version_field_counts_like_a_title_suffix():
    # TIDAL keeps "Episode 01" in a version field; Spotify writes "So What? - Episode 01".
    for title, version in [("So What? - Episode 01", "Episode 01"), ("Way Back Home - Original", "Original"),
                           ("Fother Mucker - Original Tat&Zat Mix", "Original Tat&Zat Mix"),
                           ("剪刀刺客 - 动画《刺客伍六七》主题曲", "动画《刺客伍六七》主题曲")]:
        src = T(title, "A", isrc="X1")
        assert score(src, T(title.split(" - ")[0], "A", isrc="X1", version=version)) >= 0.95, title
    assert score(T("Song (Pt. 2)", "A"), T("Song", "A", version="Pt. 1")) == 0


def test_same_isrc_and_length_accepts_label_differences():
    assert score(T("Rêve Lucide", "Silence", isrc="Q1"), T("Rêve Lucide", "LÜNE", isrc="Q1")) >= 0.95
    assert score(T("Endless Fantasy - WinWel Remix", "Flux Pavilion", isrc="G1"),
                 T("Endless Fantasy", "Flux Pavilion", isrc="G1")) >= 0.95
    # but not two different versions that both say so, nor a different length
    assert score(T("Song - Live", "A", isrc="I"), T("Song (Acoustic)", "A", isrc="I")) < 0.95
    assert score(T("Song", "B", isrc="I", duration=200), T("Song", "C", isrc="I", duration=206)) < 0.95


def test_featured_artist_left_out_still_matches():
    src = T("Nappeux", "Roméo Elvis", "Le Motel", "Grems", album="Morale 2", duration=242)
    assert score(src, T("Nappeux", "Roméo Elvis", "Le Motel", album="Morale 2", duration=245)) >= 0.95


def test_tag_only_in_the_source_title_is_asked_but_karaoke_on_the_other_side_is_refused():
    assert 0.6 <= score(T("Immaculate (Juice WRLD Tribute)", "Dibyo"), T("immaculate", "Dibyo")) < 0.95
    assert score(T("Song", "A"), T("Song (Karaoke Version)", "A")) == 0


def test_untitled_source_track_is_not_searched():
    searched = []

    class Spy(FakeCatalog):
        def search(self, q):
            searched.append(q)
            return []

    assert find(T("", "", duration=None), Spy([]), Prefs()).status == "missing" and searched == []


def test_artist_recognized_by_its_recordings_not_its_name():
    class Src(ArtistCatalog):
        def search(self, q):
            return [T("Pompeii", "Bastille", id="t1", isrc="GB1", artist_ids=("bastille-spotify",)),
                    T("Other band song", "Bastille Day", id="t2", isrc="XX", artist_ids=("someone-else",))]

    class Dst(ArtistCatalog):
        def by_isrc(self, isrc):
            return [T("Pompeii", "Bastille", id="d1", isrc=isrc, artist_ids=("bastille-tidal",))] if isrc == "GB1" else []

    dst = Dst([R("Bastille", "bastille-other"), R("Bastille", "bastille-tidal")], {})
    m = find(R("Bastille", "bastille-spotify"), dst, Prefs(), src_catalog=Src([], {}))
    assert m.status == "matched" and m.best.id == "bastille-tidal"


def recordings(holder_id, holder_name, src_id):
    """Source catalog with 3 tracks by src_id, destination filing them under holder_id."""
    class Src(ArtistCatalog):
        def artist_tracks(self, artist_id, name):
            return [T(f"Track {i}", name, id=f"t{i}", isrc=f"I{i}", artist_ids=(src_id,)) for i in range(3)]

    class Dst(ArtistCatalog):
        def by_isrc(self, isrc):
            return [T("Track", holder_name, id="d" + isrc, isrc=isrc, artist_ids=(holder_id,))]

    return Src, Dst


def test_the_artist_holding_the_recordings_wins_over_a_namesake():
    # Spotify NOEL is not TIDAL "Noel": NOEL's recordings sit under another TIDAL artist named NOEL.
    Src, Dst = recordings("noel-real", "NOEL", "noel-spotify")
    m = find(R("NOEL", "noel-spotify"), Dst([R("Noel", "noel-other")], {}), Prefs(), src_catalog=Src([], {}))
    assert m.status == "matched" and m.best.id == "noel-real"
    assert {c.item.id: c.score for c in m.candidates}["noel-other"] < 0.6


def test_namesake_without_the_recordings_is_missing():
    Src, Dst = recordings("someone", "Someone Else", "silence-spotify")
    dst = Dst([R("Silence", "silence-other")], {})
    m = find(R("Silence", "silence-spotify"), dst, Prefs(), src_catalog=Src([], {}))
    other = {c.item.id: c for c in m.candidates}["silence-other"]
    assert other.score < 0.6 and "recordings are under another artist" in other.reasons[0]
    # the artist that holds them, under another name, is offered for you to confirm
    assert m.status == "review" and m.best.id == "someone"


def test_common_name_found_through_its_own_tracks():
    Src, Dst = recordings("stephen-tidal", "STEPHEN", "stephen-spotify")
    m = find(R("Stephen", "stephen-spotify"), Dst([R("STEPHEN", "stephen-tidal")], {}), Prefs(), src_catalog=Src([], {}))
    assert m.status == "matched" and m.best.id == "stephen-tidal"


def test_album_lists_of_different_lengths_still_compare():
    src_cat = ArtistCatalog([], {"src": [f"Single {i}" for i in range(17)] + ["Bad Blood", "Wild World", "Doom Days"]})
    dst = ArtistCatalog([R("Bastille", "b")], {"b": ["Bad Blood", "Wild World", "Doom Days", "Give Me The Future"]})
    assert find(R("Bastille", "src"), dst, Prefs(), src_catalog=src_cat).status == "matched"


def test_artist_reason_says_what_was_tried():
    class Src(ArtistCatalog):
        def artist_tracks(self, artist_id, name):
            raise RuntimeError("500 Internal Server Error")

        def artist_albums(self, artist_id):
            raise RuntimeError("400 Bad Request - Invalid limit")

    m = find(R("Stephen", "s"), ArtistCatalog([R("STEPHEN", "t")], {}), Prefs(), src_catalog=Src([], {}))
    reason = m.candidates[0].reasons[0]
    assert "recordings not checked" in reason and "500" in reason and "albums not read" in reason

    class Refusing(Src):
        def artist_tracks(self, artist_id, name):
            raise RuntimeError("429 api.spotify.com asks to wait about 40 min")

    import pytest
    with pytest.raises(RuntimeError, match="429"):  # a refusal stops the job, it is not "no evidence"
        find(R("Stephen", "s"), ArtistCatalog([R("STEPHEN", "t")], {}), Prefs(), src_catalog=Refusing([], {}))


def test_equal_copies_prefer_the_source_album():
    from reprise.matcher import rank
    from reprise.models import Candidate, Prefs, Track

    src = Track(service="s", id="1", title="Song", artists=("A",), album="The Album", isrc="X")
    single = Track(service="d", id="single", title="Song", artists=("A",), album="Song", isrc="X")
    album = Track(service="d", id="album", title="Song", artists=("A",), album="The Album", isrc="X")
    assert rank(src, [Candidate(single, 0.99), Candidate(album, 0.99)], Prefs()).best.id == "album"
