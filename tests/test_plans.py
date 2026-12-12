"""plans: the ffmpeg argv matrix + video decision layer (v1 parity).

The exact-argv tests encode v1's command matrix byte-for-byte; the
decision tests encode v1 pipeline._process_video's resolution rules.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from mc.errors import PlanError
from mc.models import (
    Container,
    MediaInfo,
    QualityPreset,
    RateMode,
    Settings,
    VideoCodec,
)
from mc.plans import build_video_cmd, make_video_plan, resolve_video_container

SRC = Path("clip.mp4")
DST = Path("out.mp4")

HWACCEL = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
MAPS = ["-map", "0:v:0", "-map", "0:a?"]


# -- resolve_video_container --------------------------------------------------

@pytest.mark.parametrize("src_name, container, codec, subs, expected", [
    ("clip.webm", "keep", "h264_nvenc", (), "mp4"),        # webm needs AV1
    ("clip.webm", "keep", "av1_nvenc", (), "webm"),
    ("clip.webm", "keep", "libsvtav1", (), "webm"),
    ("clip.mp4", "keep", "h264_nvenc", (), "mp4"),
    ("clip.mp4", "mkv", "h264_nvenc", (), "mkv"),
    ("clip.mkv", "mp4", "h264_nvenc", ("subrip",), "mp4"),      # supported
    ("clip.mp4", "keep", "h264_nvenc", ("subrip",), "mp4"),       # subrip IS mp4-supported
    ("clip.mp4", "keep", "h264_nvenc", ("ass",), "mkv"),          # ass unsupported -> forced
    ("clip.mp4", "keep", "h264_nvenc", ("hdmv_pgs_subtitle",), "mkv"),
    ("clip.m2ts", "keep", "h264_nvenc", ("hdmv_pgs_subtitle",), "m2ts"),
    ("clip.m2ts", "keep", "h264_nvenc", ("subrip",), "mkv"),
    ("clip.mkv", "keep", "h264_nvenc", ("anything",), "mkv"),   # mkv: always ok
    ("clip.webm", "keep", "h264_nvenc", ("webvtt",), "mkv"),    # webm->mp4, then webvtt unsupported -> mkv
])
def test_resolve_video_container(src_name, container, codec, subs, expected):
    got = resolve_video_container(Path(src_name), container, codec, subs)
    assert got == expected


def test_resolve_accepts_enums():
    assert resolve_video_container(Path("a.webm"), Container.KEEP,
                                   VideoCodec.H264_NVENC, ()) == "mp4"


# -- build_video_cmd: exact argv ----------------------------------------------

def test_nvenc_crf_default():
    argv = build_video_cmd(SRC, DST, "h264_nvenc", "keep", 23, "aac")
    assert argv == [
        "ffmpeg", "-y", *HWACCEL, "-i", str(SRC),
        "-c:v", "h264_nvenc", "-rc", "vbr", "-cq", "23", "-b:v", "0",
        "-preset", "p4",
        "-c:a", "copy", *MAPS,
        "-movflags", "+faststart", str(DST),
    ]


def test_cpu_crf():
    argv = build_video_cmd(SRC, DST, "libx264", "keep", 23, "aac",
                           preset="medium")
    assert argv == [
        "ffmpeg", "-y", "-i", str(SRC),
        "-c:v", "libx264", "-crf", "23", "-preset", "medium",
        "-c:a", "copy", *MAPS,
        "-movflags", "+faststart", str(DST),
    ]


def test_nvenc_bitrate_mode():
    argv = build_video_cmd(SRC, DST, "h264_nvenc", "keep", 23, "aac",
                           mode="bitrate", target_bitrate_k=8000)
    assert argv == [
        "ffmpeg", "-y", *HWACCEL, "-i", str(SRC),
        "-c:v", "h264_nvenc",
        "-b:v", "8000k", "-maxrate", "12000k", "-bufsize", "16000k",
        "-preset", "p4",
        "-c:a", "copy", *MAPS,
        "-movflags", "+faststart", str(DST),
    ]


def test_cpu_bitrate_respects_user_preset():
    argv = build_video_cmd(SRC, DST, "libx265", "keep", 24, "aac",
                           mode="bitrate", target_bitrate_k=4000,
                           preset="slow")
    # 4000 * 1.5 = 6000, * 2 = 8000
    i = argv.index("-b:v")
    assert ["-b:v", "4000k", "-maxrate", "6000k", "-bufsize", "8000k",
            "-preset", "slow"] == argv[i:i + 8]


def test_no_audio_stream_is_an():
    argv = build_video_cmd(SRC, DST, "h264_nvenc", "keep", 23, None)
    assert "-an" in argv and "-c:a" not in argv


@pytest.mark.parametrize("audio, container, expected", [
    ("flac", "keep", ["-c:a", "aac", "-b:a", "192k"]),      # mp4: re-encode
    ("opus", "mkv", ["-c:a", "copy"]),                       # mkv carries opus
    ("aac", "mov", ["-c:a", "copy"]),                        # mov carries aac
])
def test_audio_branches(audio, container, expected):
    src = Path(f"clip.{container}")
    argv = build_video_cmd(src, DST, "h264_nvenc", container, 23, audio)
    start = argv.index(expected[0])
    assert argv[start:start + len(expected)] == expected


def test_audio_webm_gets_libopus():
    argv = build_video_cmd(Path("clip.webm"), DST, "av1_nvenc", "keep",
                           25, "aac", audio_bitrate=128)
    assert ["-c:a", "libopus", "-b:a", "128k"] in _windows(argv, 4)
    assert "-movflags" not in argv          # webm is not mp4/mov


def _windows(argv, n):
    """All contiguous n-token windows (for 'is this pair present' checks)."""
    return [argv[i:i + n] for i in range(len(argv) - n + 1)]


def test_m2ts_source_software_decode_and_m2ts_flags():
    argv = build_video_cmd(Path("clip.mts"), DST, "h264_nvenc", "keep",
                           23, "ac3")
    assert "-hwaccel" not in argv                        # AVCHD: no cuda
    assert argv[-5:] == ["-f", "mpegts", "-mpegts_m2ts_mode", "1", str(DST)]


def test_m2ts_audio_snaps_to_nearest_ac3_bitrate():
    argv = build_video_cmd(Path("clip.m2ts"), DST, "h264_nvenc", "keep",
                           23, "aac", audio_bitrate=300)
    # |320-300| = 20 beats |256-300| = 44
    assert ["-c:a", "ac3", "-b:a", "320k"] in _windows(argv, 4)


def test_subtitles_mp4_target_gets_mov_text():
    argv = build_video_cmd(SRC, DST, "h264_nvenc", "mp4", 23, "aac",
                           subtitles=("subrip",))
    assert "-map 0:s -c:s copy -c:s mov_text" in " ".join(argv)


def test_subtitles_mkv_target_maps_text_and_converts_mov_text():
    argv = build_video_cmd(Path("clip.mp4"), DST, "h264_nvenc", "mkv", 23,
                           "aac", subtitles=("mov_text", "subrip"))
    joined = " ".join(argv)
    assert "-map 0:s -c:s copy" in joined
    assert "-map 0:t? -c:t copy" in joined
    assert "-c:s:0 srt" in joined        # mov_text at index 0 -> srt
    assert "-c:s:1" not in argv          # subrip stays copy


def test_filters_order_and_nvenc_pix_fmt():
    argv = build_video_cmd(SRC, DST, "h264_nvenc", "keep", 23, "aac",
                           max_height=720, deinterlace=True)
    assert "-hwaccel" not in argv                      # filters -> software
    vf = argv[argv.index("-vf") + 1]
    assert vf == ("bwdif=mode=send_frame:parity=auto:"
                  "deint=interlaced,scale=-2:min(ih\\,720)")
    assert ["-pix_fmt", "yuv420p"] in _windows(argv, 2)


def test_hevc_nvenc_filters_have_no_pix_fmt():
    argv = build_video_cmd(SRC, DST, "hevc_nvenc", "keep", 20, "aac",
                           max_height=480)
    assert "-vf" in argv and "-pix_fmt" not in argv


def test_unsupported_codec_raises_plan_error():
    with pytest.raises(PlanError):
        build_video_cmd(SRC, DST, "mpeg4", "keep", 23, "aac")
    with pytest.raises(PlanError):
        build_video_cmd(SRC, DST, "mpeg4", "keep", 23, "aac",
                        mode="bitrate", target_bitrate_k=1000)


def test_mov_gets_faststart():
    argv = build_video_cmd(Path("clip.mov"), DST, "h264_nvenc", "keep",
                           23, "aac")
    assert ["-movflags", "+faststart"] in _windows(argv, 2)


# -- make_video_plan ------------------------------------------------------------

def _info(**kw):
    return MediaInfo(**kw)


def test_plan_defaults_mp4_h264_nvenc():
    plan = make_video_plan(Path("clip.mp4"), _info(audio_codec="aac"),
                           Settings())
    assert plan.crf == 23                       # balanced / h264
    assert plan.new_ext is None
    assert plan.container_changed is False
    assert plan.rate_mode is RateMode.CRF
    assert plan.target_bitrate_k is None
    assert plan.deinterlaced is False
    assert plan.audio_codec == "aac"


@pytest.mark.parametrize("codec, quality, crf", [
    (VideoCodec.H264_NVENC, QualityPreset.HIGH, 18),
    (VideoCodec.HEVC_NVENC, QualityPreset.SMALLEST, 28),
    (VideoCodec.AV1_NVENC, QualityPreset.SMALLEST, 35),
    (VideoCodec.LIBX264, QualityPreset.BALANCED, 23),
    (VideoCodec.LIBSVTAV1, QualityPreset.HIGH, 30),   # not in table -> DEFAULT_CRF
])
def test_plan_quality_table(codec, quality, crf):
    plan = make_video_plan(Path("clip.mp4"), _info(),
                           Settings(video_codec=codec, quality=quality))
    assert plan.crf == crf


def test_plan_custom_crf_overrides_table():
    plan = make_video_plan(Path("clip.mp4"), _info(),
                           Settings(custom_crf_enabled=True, custom_crf=28))
    assert plan.crf == 28


def test_plan_explicit_container_same_ext_still_renames():
    # v1 parity: explicit container on a matching source yields new_ext
    # (same-file replace path), not None.
    plan = make_video_plan(Path("clip.mp4"), _info(),
                           Settings(container="mp4"))
    assert plan.new_ext == ".mp4"
    assert plan.container_changed is False


def test_plan_explicit_container_other_ext_is_not_a_change():
    # v1 parity: resolve_video_container uses the REQUESTED container when
    # the setting is not "keep", so mkv source + container=mp4 is not a
    # "container change" (no forced-container log, overwrite stays allowed).
    plan = make_video_plan(Path("clip.mkv"), _info(), Settings(container="mp4"))
    assert plan.new_ext == ".mp4"
    assert plan.container_changed is False


def test_plan_webm_source_forced_to_mp4():
    plan = make_video_plan(Path("clip.webm"), _info(), Settings())
    assert plan.new_ext == ".mp4"
    assert plan.container_changed is True


def test_plan_bitrate_mode():
    plan = make_video_plan(Path("clip.mp4"), _info(),
                           Settings(mode="bitrate", target_bitrate=8))
    assert plan.rate_mode is RateMode.BITRATE
    assert plan.target_bitrate_k == 8000


def test_plan_percent_mode():
    plan = make_video_plan(Path("clip.mp4"),
                           _info(video_bitrate_bps=8_000_000),
                           Settings(mode="percent", target_percent=50))
    assert plan.rate_mode is RateMode.BITRATE
    assert plan.target_bitrate_k == 4000


def test_plan_percent_floor_100kbps():
    plan = make_video_plan(Path("clip.mp4"),
                           _info(video_bitrate_bps=150_000),
                           Settings(mode="percent", target_percent=50))
    assert plan.target_bitrate_k == 100     # 75 -> floor


def test_plan_percent_without_bitrate_falls_back_to_crf():
    plan = make_video_plan(Path("clip.mp4"), _info(),
                           Settings(mode="percent", target_percent=50))
    assert plan.rate_mode is RateMode.CRF
    assert plan.target_bitrate_k is None


def test_plan_interlaced_sets_deinterlace():
    plan = make_video_plan(Path("clip.ts"), _info(interlaced=True), Settings())
    assert plan.deinterlaced is True


def test_plan_subtitles_force_mkv():
    # "ass" is not carried by mp4 -> resolve forces mkv.
    plan = make_video_plan(Path("clip.mp4"),
                           _info(subtitle_codecs=("ass",)), Settings())
    assert plan.new_ext == ".mkv"
    assert plan.container_changed is True
    assert plan.subtitle_codecs == ("ass",)


def test_plan_command_uses_settings_and_plan():
    settings = Settings(video_codec="libx264", max_height=480,
                        audio_bitrate=128, encoder_preset="slow")
    plan = make_video_plan(Path("clip.mp4"),
                           _info(audio_codec="flac", interlaced=True),
                           settings)
    argv = plan.command(Path("clip.mp4"), Path("clip_tmp.mp4"), settings)
    assert argv[0] == "ffmpeg"
    assert "-c:v" in argv and "libx264" in argv
    assert argv[argv.index("-preset") + 1] == "slow"
    assert "scale=-2:min(ih\\,480)" in argv[argv.index("-vf") + 1]
    assert ["-c:a", "aac", "-b:a", "128k"] in _windows(argv, 4)
    assert argv[-1] == "clip_tmp.mp4"
