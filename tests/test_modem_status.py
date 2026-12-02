import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from db.winrx import IN_PROGRESS
from outbound import modem
from outbound.winrx_monitor import WinRxMonitor


@pytest.mark.parametrize("status, expected", [
    (modem.FJS_RETRYING, modem.RETRYING),
    (modem.FJS_CANCELING, modem.WAITING),
    (modem.FJS_RETRIES_EXCEEDED, modem.FAILED),
    (modem.FJS_COMPLETED, modem.SENT),
])
def test_windows_queue_status(monkeypatch, status, expected):
    job = SimpleNamespace(Id="job-1", Status=status)
    jobs = SimpleNamespace(Count=1, Item=lambda index: job)
    folders = SimpleNamespace(OutgoingQueue=SimpleNamespace(GetJobs=lambda: jobs))
    monkeypatch.setattr(modem, "_connect", lambda: SimpleNamespace(Folders=folders))

    assert modem.check_job("job-1")[0] == expected


def test_job_stays_in_progress_until_sent_archive_confirms(tmp_path, monkeypatch):
    jobs = SimpleNamespace(Count=0)
    get_message = Mock(side_effect=[OSError("Archive unavailable"), None, object()])
    folders = SimpleNamespace(
        OutgoingQueue=SimpleNamespace(GetJobs=lambda: jobs),
        OutgoingArchive=SimpleNamespace(GetMessage=get_message),
    )
    monkeypatch.setattr(modem, "_connect", lambda: SimpleNamespace(Folders=folders))
    monitor = WinRxMonitor(str(tmp_path), SimpleNamespace(), on_failed=Mock())
    monitor._update_winrx_status = Mock(return_value=True)
    monitor.in_progress_dir.mkdir()
    xml = monitor.in_progress_dir / "123faxfile.xml"
    xml.write_text("<FAX><FAXNUM>6045550100</FAXNUM></FAX>")
    note = xml.with_suffix(".job")
    note.write_text(json.dumps({"xml": xml.name, "win_job_id": "job-1"}))
    monitor._load_pending()
    monitor.load_history()

    for _ in range(2):
        monitor._check_pending()
        assert xml.exists() and note.exists()
        monitor.on_failed.assert_not_called()
    assert monitor._update_winrx_status.call_args.args[1] == IN_PROGRESS

    monitor._check_pending()

    archived, = (tmp_path / "Sent").glob("*/*.xml")
    assert not xml.exists() and not note.exists()
    assert archived.name == xml.name
    get_message.assert_called_with("job-1")
    assert monitor._update_winrx_status.call_args.args[:2] == (archived, "Sent")
