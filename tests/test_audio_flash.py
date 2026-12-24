"""ACE Music V1 Flash (`--model flash`), adopted 2026-12 for songs with lyrics."""
from pathlib import Path
import pytest
from scripts import generate
from scripts.brandkit import audio, replay
from scripts.brandkit.manifest import load_manifest
from scripts.brandkit.nodes import find_node_by_title
from scripts.brandkit.sidecar import graph_prompts, graph_values

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures" / "brand.yaml"
SONG = "[Verse 1]\nsteel and fire\n[Chorus]\nhold the line"


def _in(wf, title):
    return find_node_by_title(wf, title)[1]["inputs"]


def _build(seed=21, **kw):
    return audio.build(ROOT, load_manifest(FIX), positive="arena rock", seed=seed, mode="music", model="flash", **kw)


def test_flash_sends_the_brief_lyrics_length_and_seed_to_both_stages():
    wf = _build(lyrics=SONG, duration=90.0)
    assert _in(wf, "brand:ckpt")["ckpt_name"] == audio.FLASH_MODEL == "ace_music_v1_flash_int8_convrot.safetensors"
    assert _in(wf, "brand:prompt")["value"] == "arena rock" and _in(wf, "brand:lyrics")["value"] == SONG
    prompt, lyrics = (find_node_by_title(wf, t)[0] for t in ("brand:prompt", "brand:lyrics"))
    for stage in ("brand:score", "brand:encode"):
        i = _in(wf, stage)
        assert (i["caption"], i["lyrics"], i["duration"], i["seed"]) == ([prompt, 0], [lyrics, 0], 90.0, 21)
    assert _in(wf, "brand:sampler")["seed"] == 21
    # the song's real length, which can be under the ceiling, sizes the latent
    assert _in(wf, "brand:latent")["seconds"] == [find_node_by_title(wf, "brand:encode")[0], 1]


def test_lyrics_get_sixty_seconds_and_an_instrumental_keeps_the_brands_length():
    m = load_manifest(FIX)
    assert _in(_build(lyrics=SONG), "brand:encode")["duration"] == 60.0
    assert _in(_build(), "brand:encode")["duration"] == m.audio.music_duration
    assert _in(_build(), "brand:lyrics")["value"] == ""
    assert audio.music_seconds(m, SONG, "acestep") == 40.0          # ACE-Step keeps its own


def test_a_brand_can_pin_flash(tmp_path):
    p = tmp_path / "b.yaml"
    p.write_text("name: B\naudio: { music_model: flash }\n")
    m = load_manifest(p)
    assert audio.resolved_model(m, "music") == audio.FLASH_MODEL
    audio.check_options(m, "music", lyrics=SONG)
    assert audio.music_seconds(m, SONG) == 60.0


def test_bpm_and_key_join_the_brief_and_replay_can_take_them_off_again():
    wf = _build(bpm=140, keyscale="E minor")
    assert graph_prompts(wf, "audio", "music")[0] == "arena rock, 140 BPM, in E minor"
    ace = {"model": audio.ACESTEP_MODEL, "prompt": "arena rock", "inputs": {"bpm": 140, "keyscale": "E minor"}}
    assert replay.replay_drift(ace, model=audio.FLASH_MODEL, wf=wf, modality="audio", mode="music",
                               model_override="flash") == []


def test_a_reseed_is_not_drift_but_new_words_are():
    assert graph_values(_build(lyrics=SONG), "audio", "music") == graph_values(_build(99, lyrics=SONG), "audio", "music")
    assert graph_values(_build(lyrics=SONG), "audio", "music") != graph_values(_build(lyrics="la"), "audio", "music")


def test_flash_refuses_what_it_cannot_render():
    m = load_manifest(FIX)
    for bad in (0.5, 601.0):
        with pytest.raises(ValueError, match="1 to 600 s"):
            audio.check_options(m, "music", model="flash", duration=bad)
    with pytest.raises(ValueError, match="no words"):
        audio.check_options(m, "music", model="flash", lyrics="[Verse 1]\n[Chorus]\n")
    for mode, msg in (("sfx", "Stable Audio"), ("foley", "makes music")):
        with pytest.raises(ValueError, match=msg):
            audio.check_options(m, mode, model="flash")


def test_text_flash_would_cut_off_is_an_error():
    # its tokenizer keeps the first 4096 characters of "# Caption\n...\n\n# Lyric\n...\n" and drops the rest
    room = 4096 - len("# Caption\narena rock\n\n# Lyric\n\n")
    _build(lyrics="a" * room)
    with pytest.raises(ValueError, match="shorten the lyrics by 1$"):
        _build(lyrics="a" * (room + 1))


def test_the_cli_says_the_length_is_a_ceiling_and_skips_ace_steps_seed_advice(tmp_path, capsys):
    import argparse
    args = argparse.Namespace(mode="music", model="flash", duration=None, bpm=None, keyscale=None, lyrics=SONG)
    fkw = generate._prepare_audio(args, load_manifest(FIX), tmp_path, None, None)
    err = capsys.readouterr().err
    assert fkw["model"] == "flash" and "up to 60 s" in err and "ACE-Step" not in err


def test_the_licence_credit_is_in_the_help_the_docs_and_the_readme(monkeypatch, capsys):
    # required by the ACE Music V1 Flash Community License (section 3) of any tool offered to others
    monkeypatch.setattr("sys.argv", ["generate.py", "audio", "--help"])
    with pytest.raises(SystemExit):
        generate.main()
    assert capsys.readouterr().out.splitlines()[-1] == f"--model flash is ACE Music V1 Flash by {audio.FLASH_CREDIT}."
    assert audio.FLASH_CREDIT == "ACE Music (https://acemusic.ai)"
    for doc in ("README.md", "modules/audio/README.md"):
        assert "[ACE Music](https://acemusic.ai)" in (ROOT / doc).read_text(encoding="utf-8"), doc
