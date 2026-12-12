"""Scanner: recursion, exclusions, classification, filters (v1 parity)."""
from __future__ import annotations

from pathlib import Path

import pytest

from mc.models import ItemStatus, MediaKind, Settings
from mc.scanner import (
    classify,
    filter_items,
    is_tmp_name,
    make_item,
    scan,
)


def _touch(path: Path, data: bytes = b"x" * 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# -- classification -----------------------------------------------------------

@pytest.mark.parametrize("suffix, kind", [
    (".mp4", MediaKind.VIDEO), (".MOV", MediaKind.VIDEO),
    (".m2ts", MediaKind.VIDEO), (".3gp", MediaKind.VIDEO),
    (".png", MediaKind.IMAGE), (".JPG", MediaKind.IMAGE),
    (".heic", MediaKind.IMAGE), (".tiff", MediaKind.IMAGE),
    (".txt", MediaKind.UNKNOWN), (".ini", MediaKind.UNKNOWN),
    ("", MediaKind.UNKNOWN),
])
def test_classify(suffix, kind):
    assert classify(suffix) is kind


def test_is_tmp_name():
    assert is_tmp_name("clip_a1b2c3d4_tmp.mp4")
    assert is_tmp_name("0004_tmp.png")
    assert not is_tmp_name("clip.mp4")
    assert not is_tmp_name("temporary.png")   # stem must END with _tmp
    assert not is_tmp_name("a_tmp_b.mp4")


# -- scan ---------------------------------------------------------------------

def test_scan_recursive_finds_nested_files(tmp_path):
    _touch(tmp_path / "a.png")
    _touch(tmp_path / "sub" / "b.mp4")
    _touch(tmp_path / "sub" / "deep" / "c.jpg")
    items = scan(tmp_path)
    assert [i.path.name for i in items] == ["a.png", "b.mp4", "c.jpg"]
    assert all(isinstance(i.path, Path) for i in items)


def test_scan_non_recursive_is_top_level_only(tmp_path):
    _touch(tmp_path / "a.png")
    _touch(tmp_path / "sub" / "b.mp4")
    items = scan(tmp_path, recursive=False)
    assert [i.path.name for i in items] == ["a.png"]


def test_scan_skips_backup_and_test_dirs(tmp_path):
    _touch(tmp_path / "__backup__" / "old.png")
    _touch(tmp_path / "__test_output__" / "test_x.jpg")
    _touch(tmp_path / "keep.png")
    items = scan(tmp_path)
    assert [i.path.name for i in items] == ["keep.png"]


def test_scan_skips_hidden_and_tmp(tmp_path):
    _touch(tmp_path / ".hidden.png")
    _touch(tmp_path / "clip_deadbeef_tmp.mp4")   # orphan temp
    _touch(tmp_path / "real.png")
    items = scan(tmp_path)
    assert [i.path.name for i in items] == ["real.png"]


def test_scan_classifies_and_sizes(tmp_path):
    _touch(tmp_path / "v.mp4", b"y" * 123)
    _touch(tmp_path / "i.png", b"z" * 7)
    _touch(tmp_path / "d.ini", b"w" * 3)
    items = {i.path.name: i for i in scan(tmp_path)}
    assert items["v.mp4"].kind is MediaKind.VIDEO
    assert items["v.mp4"].size == 123
    assert items["i.png"].kind is MediaKind.IMAGE
    assert items["d.ini"].kind is MediaKind.UNKNOWN
    assert items["v.mp4"].status is ItemStatus.PENDING


def test_scan_single_file(tmp_path):
    p = _touch(tmp_path / "solo.png")
    items = scan(p)
    assert len(items) == 1
    assert items[0].path == p.resolve()


def test_scan_sorted_by_path(tmp_path):
    _touch(tmp_path / "z.png")
    _touch(tmp_path / "a.png")
    _touch(tmp_path / "m" / "b.png")
    items = scan(tmp_path)
    # Sorted by full path: a.png < m/b.png < z.png (first char after root/).
    assert [i.path.name for i in items] == ["a.png", "b.png", "z.png"]


def test_scan_missing_root_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        scan(tmp_path / "nope")


def test_make_item_resolves(tmp_path):
    link_dir = tmp_path / "real"
    _touch(link_dir / "f.png")
    link = tmp_path / "link.png"
    link.symlink_to(link_dir / "f.png")
    item = make_item(link)
    assert item.path == (link_dir / "f.png").resolve()


# -- filters ------------------------------------------------------------------

def _items(tmp_path):
    names = ["v.mp4", "i.png", "j.jpg", "d.ini"]
    return [make_item(_touch(tmp_path / n)) for n in names]


def test_filter_default_keeps_all(tmp_path):
    items = _items(tmp_path)
    assert len(filter_items(items, Settings())) == 4


def test_filter_include_video_off(tmp_path):
    items = _items(tmp_path)
    out = filter_items(items, Settings(include_video=False))
    assert [i.path.name for i in out] == ["i.png", "j.jpg", "d.ini"]


def test_filter_include_image_off(tmp_path):
    items = _items(tmp_path)
    out = filter_items(items, Settings(include_image=False))
    assert [i.path.name for i in out] == ["v.mp4", "d.ini"]


def test_filter_ext_allowlist_applies_to_every_item(tmp_path):
    # v1 parity: ext_filter applies to all items, unknown extensions included.
    items = _items(tmp_path)
    out = filter_items(items, Settings(ext_filter=".PNG, .mp4"))
    assert [i.path.name for i in out] == ["v.mp4", "i.png"]


def test_filter_empty_ext_filter_is_noop(tmp_path):
    items = _items(tmp_path)
    assert len(filter_items(items, Settings(ext_filter="  "))) == 4
