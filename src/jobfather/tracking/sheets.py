"""Google Sheets application log via gspread (service account).

One row per application: Date, Company, Position, Platform, URL, AI score, CV PDF,
Status. Degrades gracefully to a no-op (with a reason) when disabled or when the
credentials file is missing, so the pipeline still runs without Sheets.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..config import Config
from ..models import Job

HEADER = ["Date", "Entreprise", "Poste", "Plateforme", "URL", "Score IA", "CV PDF", "Statut"]


class SheetsTracker:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg.tracking.google_sheets
        self._ws = None  # lazily connected worksheet

    @property
    def available(self) -> bool:
        return self.cfg.enabled and Path(self.cfg.credentials_file).exists()

    def _worksheet(self):
        if self._ws is not None:
            return self._ws
        import gspread
        from gspread.exceptions import SpreadsheetNotFound, WorksheetNotFound

        gc = gspread.service_account(filename=self.cfg.credentials_file)
        try:
            sh = gc.open(self.cfg.spreadsheet_name)
        except SpreadsheetNotFound as exc:
            raise RuntimeError(
                f"Spreadsheet '{self.cfg.spreadsheet_name}' not found. Create it in "
                "Google Sheets and share it (Editor) with the service account email "
                "from your credentials JSON (client_email)."
            ) from exc
        try:
            ws = sh.worksheet(self.cfg.worksheet_name)
        except WorksheetNotFound:
            ws = sh.add_worksheet(self.cfg.worksheet_name, rows=1000, cols=len(HEADER))
        if ws.row_values(1) != HEADER:
            ws.update([HEADER], "A1")
        self._ws = ws
        return ws

    def log(
        self,
        job: Job,
        score: int | None,
        cv_pdf_path: str | None,
        status: str,
    ) -> bool:
        """Append one application row. Returns False (no-op) when unavailable."""
        if not self.available:
            return False
        row = [
            datetime.now().strftime("%Y-%m-%d %H:%M"),
            job.company,
            job.title,
            job.platform,
            job.url,
            "" if score is None else score,
            cv_pdf_path or "",
            status,
        ]
        self._worksheet().append_row(row, value_input_option="USER_ENTERED")
        return True
