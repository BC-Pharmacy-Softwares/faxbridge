from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from db.winrx import IN_PROGRESS
from outbound.winrx_monitor import WinRxMonitor


@pytest.mark.parametrize("archive, expected", [
    ("Sent", "Sent"),
    ("Sent/2026-12-01", "Sent"),
    ("Failed", "Failed"),
])
def test_reconciles_job_moved_out_of_in_progress(tmp_path, archive, expected):
    progress, sent, failed = Mock(), Mock(), Mock()
    monitor = WinRxMonitor(str(tmp_path), SimpleNamespace(), on_progress=progress,
                           on_sent=sent, on_failed=failed)
    monitor._update_winrx_status = Mock(side_effect=[False, True, True])
    monitor.in_progress_dir.mkdir()
    xml = monitor.in_progress_dir / "123faxfile.xml"
    xml.write_text("<FAX><FAXNUM>6045550100</FAXNUM></FAX>")

    monitor.load_history()
    monitor.load_history()
    monitor.load_history()

    progress.assert_called_once()
    assert progress.call_args.args[1] == "Sending"
    assert [call.args[1] for call in monitor._update_winrx_status.call_args_list] == [
        IN_PROGRESS, IN_PROGRESS,
    ]

    target = tmp_path / archive / xml.name
    target.parent.mkdir(parents=True)
    xml.rename(target)
    monitor.load_history()
    monitor.load_history()

    callback = sent if expected == "Sent" else failed
    callback.assert_called_once()
    assert callback.call_args.args[0].xml_path == target
    assert monitor._update_winrx_status.call_args.args == (target, expected)
    assert monitor._update_winrx_status.call_args.kwargs["exact_id"] is True
    assert monitor._update_winrx_status.call_count == 3


def test_active_retry_takes_precedence_over_archived_copy(tmp_path):
    monitor = WinRxMonitor(str(tmp_path), SimpleNamespace(), on_sent=Mock(),
                           on_progress=Mock())
    monitor._update_winrx_status = Mock(return_value=True)
    for folder in (tmp_path / "Sent", monitor.in_progress_dir):
        folder.mkdir()
        (folder / "123faxfile.xml").write_text("<FAX><FAXNUM>6045550100</FAXNUM></FAX>")

    monitor.load_history()

    monitor.on_sent.assert_not_called()
    monitor.on_progress.assert_called_once()
    assert monitor._update_winrx_status.call_args.args[1] == IN_PROGRESS


@pytest.mark.parametrize("current, requested, result, writes", [
    ("Failed", IN_PROGRESS, True, True),
    (IN_PROGRESS, "Failed", True, True),
    ("Failed", "Sent", True, True),
    ("Sent", "Failed", False, False),
    ("Sent", "Sent", True, False),
    (None, "Sent", False, False),
])
def test_send_log_transitions_by_send_id(monkeypatch, current, requested, result, writes):
    from db import winrx

    connection = Mock()
    cursor = connection.cursor.return_value
    cursor.fetchone.return_value = (123, current, "16045550100") if current else None
    cursor.rowcount = 1

    monkeypatch.setattr(winrx, "HAS_PYODBC", True)
    monkeypatch.setattr(winrx, "_conn", lambda config: nullcontext(connection))
    monkeypatch.setattr(winrx, "_send_log_schema", lambda cur: {
        "status": "STATUS", "send_id": "SENDID", "order": "SENDID",
        "file": "FILENAME", "fax": "FAXNUM", "note": "NOTE",
    })

    assert winrx.update_send_status(
        None, "123", requested, fax_num="6045550100", exact_id=True,
    ) is result
    assert cursor.execute.call_count == (2 if writes else 1)
    assert connection.commit.called is writes
    if writes:
        assert cursor.execute.call_args.args[1][-2:] == [123, current]
