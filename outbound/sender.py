import logging
import threading
from typing import Callable, Optional

from outbound.coverpage import generate_cover_page
from outbound import brother

logger = logging.getLogger(__name__)


class FaxSender:
    def __init__(self, config):
        self.config = config

    def send(
        self,
        to_name: str,
        to_fax: str,
        re: str = "",
        notes: str = "",
        attachment: Optional[str] = None,
        include_cover: bool = True,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        """Launch fax send in a background thread."""
        t = threading.Thread(
            target=self._worker,
            args=(to_name, to_fax, re, notes, attachment, include_cover, on_done),
            daemon=True,
        )
        t.start()

    def _worker(
        self,
        to_name: str,
        to_fax: str,
        re: str,
        notes: str,
        attachment: Optional[str],
        include_cover: bool,
        on_done: Optional[Callable[[bool, str], None]],
    ) -> None:
        cover_path: Optional[str] = None
        try:
            files_to_print: list[str] = []

            if include_cover:
                total_pages = 1 + (1 if attachment else 0)
                cover_path = generate_cover_page(
                    to_name=to_name,
                    to_fax=to_fax,
                    from_name=self.config.sender_name or self.config.company_name,
                    company_name=self.config.company_name,
                    company_address=self.config.company_address,
                    company_phone=self.config.company_phone,
                    company_fax=self.config.company_fax,
                    re=re,
                    notes=notes,
                    total_pages=total_pages,
                    logo_path=self.config.company_logo or None,
                )
                files_to_print.append(cover_path)

            if attachment:
                files_to_print.append(attachment)

            if not files_to_print:
                raise ValueError("Nothing to send — enable cover page or attach a document.")

            # Print first file; Brother dialog opens here
            brother.print_file(files_to_print[0], self.config.printer_name)

            # Print remaining files before filling the dialog
            for f in files_to_print[1:]:
                brother.print_file(f, self.config.printer_name)

            # Fill fax number and click Start
            brother.fill_dialog(to_fax)

            msg = f"Sent to {to_fax}"
            if on_done:
                on_done(True, msg)

        except Exception as e:
            logger.error("Fax send failed: %s", e)
            if on_done:
                on_done(False, str(e))
