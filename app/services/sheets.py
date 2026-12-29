import json
from dataclasses import dataclass

import gspread
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1

from app.config import Settings

INPUTS = ("company_name", "website_url", "notes")
OUTPUTS = (
    "status",
    "fit_verdict",
    "confidence",
    "evidence_summary",
    "follow_up_question",
    "last_run_at",
    "error_message",
)


@dataclass
class SheetRow:
    index: int
    company_name: str
    website_url: str
    notes: str = ""
    status: str = ""


class SheetsClient:
    def __init__(self, settings: Settings):
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        if settings.google_service_account_json:
            creds = Credentials.from_service_account_info(
                json.loads(settings.google_service_account_json), scopes=scopes
            )
        elif settings.google_service_account_file:
            creds = Credentials.from_service_account_file(
                settings.google_service_account_file, scopes=scopes
            )
        else:
            raise ValueError("Google service account credentials are missing")
        if not settings.google_sheet_id:
            raise ValueError("GOOGLE_SHEET_ID is missing")
        self.worksheet = (
            gspread.authorize(creds)
            .open_by_key(settings.google_sheet_id)
            .worksheet(settings.google_worksheet_name)
        )
        self.headers = [h.strip() for h in self.worksheet.row_values(1)]
        if len(set(self.headers)) != len(self.headers):
            raise ValueError("Sheet has duplicate column headers")
        if not {"company_name", "website_url"}.issubset(self.headers):
            raise ValueError("Sheet must contain company_name and website_url headers")
        missing = [h for h in OUTPUTS if h not in self.headers]
        if missing:
            start = rowcol_to_a1(1, len(self.headers) + 1)
            end = rowcol_to_a1(1, len(self.headers) + len(missing))
            self.worksheet.update(
                range_name=f"{start}:{end}",
                values=[missing],
                raw=True,
            )
            self.headers.extend(missing)

    def rows(self) -> list[SheetRow]:
        values = self.worksheet.get_all_values()
        rows = []
        for index, cells in enumerate(values[1:], 2):
            data = dict(zip(self.headers, cells))
            if data.get("company_name", "").strip() or data.get("website_url", "").strip():
                rows.append(
                    SheetRow(
                        index,
                        data.get("company_name", "").strip(),
                        data.get("website_url", "").strip(),
                        data.get("notes", "").strip(),
                        data.get("status", "").strip().upper(),
                    )
                )
        return rows

    def update(self, row: SheetRow, values: dict) -> None:
        # Refuse to write into a row moved or edited since the snapshot.
        current = self.worksheet.row_values(row.index)
        data = dict(zip(self.headers, current))
        if (
            data.get("company_name", "").strip() != row.company_name
            or data.get("website_url", "").strip() != row.website_url
        ):
            raise ValueError("Sheet row changed while processing; refusing to write")
        updates = []
        for key, value in values.items():
            if key not in OUTPUTS:
                raise ValueError(f"Cannot write input column {key}")
            cell = rowcol_to_a1(row.index, self.headers.index(key) + 1)
            updates.append({"range": cell, "values": [[value]]})
        self.worksheet.batch_update(updates, value_input_option="RAW")
