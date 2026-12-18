from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from typing import Iterator, Sequence

from analytics.data_io import REQUIRED_COLUMNS, SchemaError

EXCEL_SUFFIXES = (".xlsx", ".xlsm")
ACCEPTED_SUFFIXES = (".csv", *EXCEL_SUFFIXES)
HEADER_SCAN_ROWS = 20
NUMERIC_COLUMNS = ("line_id", "quantity", "net_amount", "VAT_rate", "VAT_amount")
FAST_READ_FACTOR = 2
FAST_READ_MEMORY_SHARE = 0.25


def _key(name: object) -> str:
    return re.sub(r"[\s\-]+", "_", str(name).strip().lower())


_CANONICAL = {_key(c): c for c in REQUIRED_COLUMNS}


def canonical(name: object) -> str | None:
    if name is None:
        return None
    return _CANONICAL.get(_key(name))


def column_map(header: list) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, name in enumerate(header):
        c = canonical(name)
        if c and c not in found:
            found[c] = i
    return found


def missing_columns(header: list) -> list[str]:
    found = column_map(header)
    return [c for c in REQUIRED_COLUMNS if c not in found]


def cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _blank(row: tuple | list) -> bool:
    return all(v is None or str(v).strip() == "" for v in row)


def check_suffix(label: str) -> str:
    suffix = Path(label).suffix.lower()
    if suffix == ".xls":
        raise SchemaError(f"{label}: the old .xls format is not supported. Save it as .xlsx in Excel and import again.")
    if suffix not in ACCEPTED_SUFFIXES:
        raise SchemaError(f"{label}: only {', '.join(ACCEPTED_SUFFIXES)} files are accepted.")
    return suffix


def csv_rows(path: Path, label: str, report: list[str]) -> Iterator[list[str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise SchemaError(f"{label}: the file is empty.")
        cols = column_map(header)
        if len(cols) < len(REQUIRED_COLUMNS):
            raise SchemaError(f"{label}: missing required columns: {', '.join(missing_columns(header))}")
        n = 0
        for row in reader:
            if _blank(row):
                continue
            yield [row[cols[c]].strip() if cols[c] < len(row) else "" for c in REQUIRED_COLUMNS]
            n += 1
        report.append(f"{label}: {n:,} rows")


def fast_read_bytes(path: Path) -> int:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, OSError):
        return 0
    largest = max((i.file_size for i in infos if i.filename.startswith("xl/worksheets/")), default=0)
    shared = sum(i.file_size for i in infos if i.filename == "xl/sharedStrings.xml")
    return FAST_READ_FACTOR * (largest + shared)


def fast_read_fits(path: Path) -> bool:
    import psutil

    return fast_read_bytes(path) <= psutil.virtual_memory().available * FAST_READ_MEMORY_SHARE


def _calamine_sheets(path: Path, label: str) -> Iterator[tuple[str, Iterator[Sequence]]]:
    from python_calamine import CalamineError, CalamineWorkbook, SheetTypeEnum

    try:
        wb = CalamineWorkbook.from_path(str(path))
    except (CalamineError, OSError, ValueError) as exc:
        raise SchemaError(f"{label}: not a readable Excel workbook ({exc}).") from exc
    try:
        for meta in wb.sheets_metadata:
            if meta.typ != SheetTypeEnum.WorkSheet:
                continue
            try:
                rows = iter(wb.get_sheet_by_name(meta.name).iter_rows())
            except CalamineError as exc:
                raise SchemaError(f"{label} › {meta.name}: the sheet cannot be read ({exc}).") from exc
            yield meta.name, rows
            rows = None
    finally:
        wb.close()


def _streamed_sheets(path: Path, label: str) -> Iterator[tuple[str, Iterator[Sequence]]]:
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    with path.open("rb") as handle:
        try:
            wb = load_workbook(handle, read_only=True, data_only=True)
        except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as exc:
            raise SchemaError(f"{label}: not a readable Excel workbook ({exc}).") from exc
        try:
            for ws in wb.worksheets:
                ws.reset_dimensions()
                with closing(ws.iter_rows(values_only=True)) as rows:
                    yield ws.title, rows
        finally:
            wb.close()


def xlsx_rows(path: Path, label: str, report: list[str]) -> Iterator[list[str]]:
    streamed = not fast_read_fits(path)
    sheets = _streamed_sheets if streamed else _calamine_sheets
    used = 0
    closest: list[str] | None = None
    with closing(sheets(path, label)) as workbook:
        for name, rows in workbook:
            cols: dict[str, int] = {}
            for _, row in zip(range(HEADER_SCAN_ROWS), rows):
                if not row:
                    continue
                cols = column_map(list(row))
                if len(cols) == len(REQUIRED_COLUMNS):
                    break
                if cols and (closest is None or len(missing_columns(list(row))) < len(closest)):
                    closest = missing_columns(list(row))
                cols = {}
            if not cols:
                continue
            n = 0
            for row in rows:
                if not row or _blank(row):
                    continue
                yield [cell_text(row[cols[c]]) if cols[c] < len(row) else "" for c in REQUIRED_COLUMNS]
                n += 1
            used += 1
            report.append(f"{label} › {name}: {n:,} rows" + (" (read row by row to save memory)" if streamed else ""))
    if used == 0:
        detail = f" Closest header is missing: {', '.join(closest)}." if closest else ""
        raise SchemaError(f"{label}: no sheet has a header row with the {len(REQUIRED_COLUMNS)} required "
                          f"columns.{detail}")


def rows_of(path: Path, label: str, report: list[str]) -> Iterator[list[str]]:
    if check_suffix(label) in EXCEL_SUFFIXES:
        return xlsx_rows(path, label, report)
    return csv_rows(path, label, report)


def write_dataset(uploads: list[tuple[Path, str]], out: Path, base: Path | None = None) -> tuple[int, list[str]]:
    for _, label in uploads:
        check_suffix(label)
    report: list[str] = []
    added = 0
    try:
        with out.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(REQUIRED_COLUMNS)
            if base is not None:
                with closing(csv_rows(base, "Dataset in use", [])) as rows:
                    w.writerows(rows)
            for path, label in uploads:
                with closing(rows_of(path, label, report)) as rows:
                    for row in rows:
                        w.writerow(row)
                        added += 1
    except UnicodeDecodeError as exc:
        out.unlink(missing_ok=True)
        raise SchemaError(f"A CSV file is not UTF-8 text ({exc.reason}). Save it as CSV UTF-8 or as .xlsx.") from exc
    except Exception:
        out.unlink(missing_ok=True)
        raise
    if added == 0:
        out.unlink(missing_ok=True)
        raise SchemaError("The uploaded files contain no data rows.")
    return added, report


def _typed(column: str, text: str) -> object:
    if column == "invoice_date":
        try:
            return datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError:
            return text
    if column in NUMERIC_COLUMNS:
        try:
            number = float(text)
        except ValueError:
            return text
        if not math.isfinite(number):
            return text
        return int(number) if number.is_integer() and column in ("line_id", "quantity") else number
    return text


def csv_to_xlsx(path: Path) -> bytes:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("invoices")
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        ws.append(header)
        for row in reader:
            ws.append([_typed(c, v) for c, v in zip(header, row)])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
