"""RingCentral send and receive, against a stand-in server on this computer."""
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from config import Config
from inbound.ringcentral_inbox import RingCentralInbox
from outbound import ringcentral as rc
from outbound.winrx_monitor import WinRxMonitor

PDF = b"%PDF-1.4\n" + b"0" * 2000


class FakeRingCentral:
    def __init__(self):
        self.requests = []          # (method, path, headers, body)
        self.statuses = {}          # message id → messageStatus
        self.inbound = []           # records returned by the message store
        self.send_replies = []      # HTTP codes to use for upcoming uploads
        self.broken_downloads = set()

    def calls(self, method, path_end):
        return [r for r in self.requests
                if r[0] == method and urlparse(r[1]).path.endswith(path_end)]


def _handler(fake):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, code, payload, headers=()):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(code)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            fake.requests.append(("POST", self.path, dict(self.headers), body))
            if self.path.endswith("/oauth/token"):
                return self._reply(200, {"access_token": "tok", "expires_in": 3600})
            code = fake.send_replies.pop(0) if fake.send_replies else 200
            if code != 200:
                return self._reply(code, {"message": "nope"}, [("Retry-After", "0")])
            fake.statuses["555"] = "Queued"
            self._reply(200, {"id": 555, "messageStatus": "Queued"})

        def do_GET(self):
            fake.requests.append(("GET", self.path, dict(self.headers), b""))
            url = urlparse(self.path)
            name = url.path.rsplit("/", 1)[-1]
            if "/content/" in url.path:
                if name in fake.broken_downloads:
                    return self._reply(500, {"message": "media error"})
                return self._reply(200, PDF)
            if name == "message-store":
                return self._reply(200, {"records": fake.inbound, "paging": {"totalPages": 1}})
            self._reply(200, {"id": int(name), "messageStatus": fake.statuses[name]})

    return Handler


@pytest.fixture
def server():
    fake = FakeRingCentral()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    fake.url = f"http://127.0.0.1:{httpd.server_port}"
    rc._tokens.clear()
    rc._blocked_until = 0.0
    yield fake
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def config(server, tmp_path):
    inbound = tmp_path / "inbound"
    inbound.mkdir()
    return Config(outbound_method="RingCentral/TELUS", ringcentral_client_id="id",
                  ringcentral_client_secret="secret", ringcentral_jwt="jwt",
                  ringcentral_server=server.url, fax_receive_folder=str(inbound))


def fax(server, message_id, number="+16045551234"):
    return {"id": message_id, "creationTime": "2026-12-30T10:00:00.000Z",
            "from": {"phoneNumber": number},
            "attachments": [{"contentType": "application/pdf",
                             "uri": f"{server.url}/media/content/{message_id}"}]}


@pytest.mark.parametrize("typed, expected", [
    ("604-705-3694", "+16047053694"),
    ("1 (604) 705-3694", "+16047053694"),
    ("+44 20 7946 0958", "+442079460958"),
])
def test_numbers_are_sent_in_international_format(typed, expected):
    assert rc.e164(typed) == expected


@pytest.mark.parametrize("typed", ["705-3694", "9 604 705 3694", ""])
def test_incomplete_numbers_are_refused(typed):
    with pytest.raises(rc.RingCentralError):
        rc.e164(typed)


def test_upload_has_the_document_no_ringcentral_cover_and_no_file_name(server, config, tmp_path):
    doc = tmp_path / "Jane Patient.pdf"
    doc.write_bytes(PDF)

    assert rc.send_fax(config, "604-705-3694", [str(doc)]) == "555"
    rc.send_fax(config, "604-705-3694", [str(doc)])

    assert len(server.calls("POST", "/oauth/token")) == 1          # token is reused
    _, _, headers, body = server.calls("POST", "/fax")[0]
    assert headers["Authorization"] == "Bearer tok"
    assert b'"phoneNumber": "+16047053694"' in body and b'"coverIndex": 0' in body
    assert b'filename="document1.pdf"' in body and PDF in body
    assert b"Jane" not in body


@pytest.mark.parametrize("code, uploads", [(500, 1), (400, 1), (429, 2)])
def test_upload_is_repeated_only_when_ringcentral_refused_it(server, config, tmp_path, code, uploads):
    doc = tmp_path / "rx.pdf"
    doc.write_bytes(PDF)
    server.send_replies = [code]
    try:
        rc.send_fax(config, "6047053694", [str(doc)])
    except rc.RingCentralError as e:
        assert ("TELUS app" in str(e)) == (code == 500)
    assert len(server.calls("POST", "/fax")) == uploads


@pytest.mark.parametrize("final, folder", [("Sent", "Sent"), ("SendingFailed", "Failed")])
def test_winrx_job_waits_for_the_real_result(server, config, tmp_path, monkeypatch, final, folder):
    outgoing = tmp_path / "out"
    outgoing.mkdir()
    (outgoing / "1136faxfile.xml").write_text("<FAX><FAXNUM>6047053694</FAXNUM></FAX>")
    (outgoing / "1136faxfile.pdf").write_bytes(PDF)
    statuses = []
    monitor = WinRxMonitor(str(outgoing), config)
    monkeypatch.setattr(monitor, "_update_winrx_status",
                        lambda path, status, *a, **k: statuses.append(status) or True)

    monitor._process(outgoing / "1136faxfile.xml")
    monitor._check_pending()
    assert (outgoing / "InProgress" / "1136faxfile.xml").exists()

    # A restart picks the job up again without sending it twice
    restarted = WinRxMonitor(str(outgoing), config)
    monkeypatch.setattr(restarted, "_update_winrx_status",
                        lambda path, status, *a, **k: statuses.append(status) or True)
    restarted._load_pending()
    server.statuses["555"] = final
    restarted._check_pending()

    assert list((outgoing / folder).rglob("1136faxfile.pdf"))
    assert statuses == ["Send in Progress", folder]
    assert len(server.calls("POST", "/fax")) == 1


def test_received_fax_is_saved_once_into_the_inbound_folder(server, config, tmp_path):
    server.inbound = [fax(server, 901)]
    inbox = RingCentralInbox(config, tmp_path)

    assert inbox.poll() == 1
    assert inbox.poll() == 0

    assert os.listdir(config.fax_receive_folder) == ["RC_16045551234_901.pdf"]
    assert len(server.calls("GET", "/content/901")) == 1


def test_failed_download_is_tried_again_even_days_later(server, config, tmp_path):
    server.inbound = [fax(server, 901), fax(server, 902)]
    server.broken_downloads = {"902"}
    inbox = RingCentralInbox(config, tmp_path)
    with pytest.raises(RuntimeError, match="1 received fax"):
        inbox.poll()
    assert os.listdir(config.fax_receive_folder) == ["RC_16045551234_901.pdf"]

    # Three days later the query must still reach back to the failed fax
    state = json.loads(inbox.state_file.read_text())
    state["from"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    inbox.state_file.write_text(json.dumps(state))
    server.broken_downloads = set()
    assert inbox.poll() == 1

    asked = parse_qs(urlparse(server.calls("GET", "/message-store")[-1][1]).query)["dateFrom"][0]
    assert asked.startswith((datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d"))
    assert len(os.listdir(config.fax_receive_folder)) == 2


def test_replaced_monitor_still_sending_does_not_cause_a_second_fax(config, tmp_path, monkeypatch):
    outgoing = tmp_path / "out"
    outgoing.mkdir()
    (outgoing / "1137faxfile.xml").write_text("<FAX><FAXNUM>6047053694</FAXNUM></FAX>")
    started, release, sends = threading.Event(), threading.Event(), []

    def slow_send(job):
        sends.append(job)
        started.set()
        release.wait(5)

    monitors = [WinRxMonitor(str(outgoing), config) for _ in range(2)]
    for monitor in monitors:
        monkeypatch.setattr(monitor, "_send", slow_send)
        monkeypatch.setattr(monitor, "_update_winrx_status", lambda *a, **k: True)
    old, new = [threading.Thread(target=m._scan) for m in monitors]
    old.start()
    assert started.wait(5)
    new.start()
    new.join(2.5)          # long enough to reach the same job
    release.set()
    old.join(5)
    new.join(5)

    assert len(sends) == 1


def test_warning_appears_after_two_failed_checks_and_clears(config, tmp_path, monkeypatch):
    shown = []
    inbox = RingCentralInbox(config, tmp_path, on_problem=shown.append)
    results = iter(["blip", None, "down", "down", "down", None])

    def poll():
        problem = next(results)
        if problem:
            raise RuntimeError(problem)

    checks = []
    monkeypatch.setattr(inbox, "poll", poll)
    monkeypatch.setattr(inbox._stop, "wait",
                        lambda seconds: checks.append(1) if len(checks) < 5 else inbox._stop.set())
    inbox._run()

    assert shown == ["down", ""]
