import os
from pathlib import Path

import pytest

from inbound import watcher as w
from inbound.copier import FaxCopier


@pytest.fixture(autouse=True)
def tiny_faxes(monkeypatch):
    # The sample files here are a few bytes, below the real minimum fax size
    monkeypatch.setattr("inbound.copier.MIN_FAX_BYTES", 1)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _setup(tmp_path):
    inbox = tmp_path / "Inbox"
    winrx = tmp_path / "WinRx"
    inbox.mkdir()
    copied = []
    copier = FaxCopier(str(winrx), tmp_path, on_copied=lambda s, d: copied.append(Path(d)))
    fw = w.FaxWatcher(str(inbox), copier)
    clock = Clock()
    fw._clock = clock
    return inbox, winrx, fw, clock, copied


def _write(path: Path, data: bytes, mtime: float):
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))


def test_fax_still_being_written_is_copied_once_when_complete(tmp_path):
    inbox, winrx, fw, clock, copied = _setup(tmp_path)
    fax = inbox / "fax_0412.pdf"

    _write(fax, b"%PDF-1.4 part", 1)
    fw.queue(fax)
    for size, mtime in ((b"%PDF-1.4 part more", 2), (b"%PDF-1.4 part more done", 3)):
        fw.settle_pending()
        clock.t += 2
        _write(fax, size, mtime)
    fw.settle_pending()
    assert copied == []

    clock.t += w.SETTLE_SECONDS + 1
    fw.settle_pending()
    assert len(copied) == 1
    assert copied[0].read_bytes() == b"%PDF-1.4 part more done"

    fw.queue(fax)
    fw.settle_pending()
    clock.t += w.SETTLE_SECONDS + 1
    fw.settle_pending()
    assert len(copied) == 1
    assert len(list(winrx.iterdir())) == 1


def test_empty_file_waits_until_it_has_content(tmp_path):
    inbox, _, fw, clock, copied = _setup(tmp_path)
    fax = inbox / "fax.pdf"
    _write(fax, b"", 1)
    fw.queue(fax)
    fw.settle_pending()
    clock.t += w.SETTLE_SECONDS + 1
    fw.settle_pending()
    assert copied == []


def test_folder_rescan_picks_up_missed_faxes_but_not_copied_ones(tmp_path):
    inbox, _, fw, clock, copied = _setup(tmp_path)
    _write(inbox / "missed.pdf", b"%PDF missed", 1)
    _write(inbox / "notes.txt", b"ignore me", 1)

    fw.queue_folder()
    fw.settle_pending()
    clock.t += w.SETTLE_SECONDS + 1
    fw.settle_pending()
    assert [p.name.endswith("_missed.pdf") for p in copied] == [True]

    fw.queue_folder()
    assert fw._pending == {}


def test_file_removed_before_settling_is_dropped(tmp_path):
    inbox, _, fw, clock, copied = _setup(tmp_path)
    fax = inbox / "temp.pdf"
    _write(fax, b"%PDF", 1)
    fw.queue(fax)
    fw.settle_pending()
    fax.unlink()
    clock.t += w.SETTLE_SECONDS + 1
    fw.settle_pending()
    assert copied == [] and fw._pending == {}


def test_failed_copy_is_retried_by_rescan(tmp_path, monkeypatch):
    inbox, _, fw, clock, copied = _setup(tmp_path)
    _write(inbox / "fax.pdf", b"%PDF", 1)
    import inbound.copier as c
    calls = {"n": 0}
    orig = c.shutil.copy2

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("locked")
        return orig(src, dst)

    monkeypatch.setattr(c.shutil, "copy2", flaky)
    for _ in range(2):
        fw.queue_folder()
        fw.settle_pending()
        clock.t += w.SETTLE_SECONDS + 1
        fw.settle_pending()
    assert len(copied) == 1 and calls["n"] == 2
