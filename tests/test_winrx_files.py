from inbound.winrx_files import resolve_fax_path, sender_label

WINRX_NAME = r"FAXES\FAXBRIDGE20261202112854_UnAssigned$401dd82.pdf"


def _winrx_drive(tmp_path):
    """Mimic Z:\\ with Z:\\FAXES\\Inbound fax as the configured WinRx fax folder."""
    faxes = tmp_path / "FAXES"
    (faxes / "Inbound fax").mkdir(parents=True)
    pdf = faxes / "FAXBRIDGE20261202112854_UnAssigned$401dd82.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    return faxes / "Inbound fax", pdf


def test_relative_winrx_path_found_above_fax_folder(tmp_path):
    fax_folder, pdf = _winrx_drive(tmp_path)
    assert resolve_fax_path(WINRX_NAME, str(fax_folder)) == pdf


def test_relative_path_also_found_when_fax_folder_is_winrx_root(tmp_path):
    _, pdf = _winrx_drive(tmp_path)
    assert resolve_fax_path(WINRX_NAME, str(tmp_path)) == pdf


def test_full_path_still_works(tmp_path):
    _, pdf = _winrx_drive(tmp_path)
    assert resolve_fax_path(str(pdf), "") == pdf


def test_missing_file_or_folder_returns_none(tmp_path):
    fax_folder, _ = _winrx_drive(tmp_path)
    assert resolve_fax_path(r"FAXES\nope.pdf", str(fax_folder)) is None
    assert resolve_fax_path(WINRX_NAME, "") is None
    assert resolve_fax_path("", str(fax_folder)) is None
    assert resolve_fax_path(str(tmp_path / "gone.pdf"), str(fax_folder)) is None


def _pdf_folder_layout(tmp_path):
    """WinRx moved the fax out of a separate fax folder into <PDF folder>\\FAXES."""
    fax_folder = tmp_path / "Inbound fax"
    fax_folder.mkdir()
    pdf_root = tmp_path / "WinRX" / "pdf"
    (pdf_root / "FAXES").mkdir(parents=True)
    pdf = pdf_root / "FAXES" / "FAXBRIDGE20261202112854_UnAssigned$401dd82.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    return fax_folder, pdf_root, pdf


def test_pdf_folder_is_used_when_fax_folder_is_elsewhere(tmp_path):
    fax_folder, pdf_root, pdf = _pdf_folder_layout(tmp_path)
    assert resolve_fax_path(WINRX_NAME, str(fax_folder)) is None
    assert resolve_fax_path(WINRX_NAME, str(fax_folder), str(pdf_root)) == pdf


def test_pdf_folder_set_to_faxes_subfolder_still_works(tmp_path):
    fax_folder, pdf_root, pdf = _pdf_folder_layout(tmp_path)
    assert resolve_fax_path(WINRX_NAME, str(fax_folder), str(pdf_root / "FAXES")) == pdf


def test_blank_pdf_folder_falls_back_to_fax_folder(tmp_path):
    fax_folder, pdf = _winrx_drive(tmp_path)
    assert resolve_fax_path(WINRX_NAME, str(fax_folder), "") == pdf


def test_sender_label_falls_back_to_description():
    assert sender_label({"NAME": "Dr Smith", "Note": "x"}) == "Dr Smith"
    assert sender_label({"NAME": "", "Note": "LAW, BEATRICE - ERX"}) == "LAW, BEATRICE - ERX"
    assert sender_label({"NAME": None, "Note": "", "FAXNUM": "6045550100"}) == "6045550100"
    assert sender_label({"NAME": "", "Note": None}) == "New fax"


def test_generic_note_does_not_hide_number_or_identifier():
    assert sender_label({"Note": "New fax", "FAXNUM": "5550100", "ID": 72}) == "5550100"
    assert sender_label({"Note": "New fax", "ID": 72}) == "Received fax #72"
