"""Bounded, in-memory profiling for user-provided CSV files."""

import csv
import io
from pathlib import Path

import pandas as pd
from pandas.api import types as ptypes
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

MAX_CSV_BYTES = 10 * 1024 * 1024
MAX_PROFILE_ROWS = 20_000
MAX_PROFILE_COLUMNS = 100
MAX_COLUMN_NAME_LENGTH = 128
MAX_CSV_REQUEST_BYTES = MAX_CSV_BYTES + 64 * 1024


class CSVUploadSizeLimitMiddleware:
    """Bound request-body memory before Starlette parses multipart file uploads."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        upload_paths = {"/v1/files/profile", "/v1/files/ask"}
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in upload_paths:
            await self.app(scope, receive, send)
            return

        chunks = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.extend(message.get("body", b""))
            if len(chunks) > MAX_CSV_REQUEST_BYTES:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "Upload request is too large"},
                )
                await response(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        sent = False

        async def replay_body():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": bytes(chunks), "more_body": False}

        await self.app(scope, replay_body, send)


class CSVProfileError(ValueError):
    """Raised when a CSV cannot be profiled within the local demo limits."""


def load_csv_frame(filename: str | None, content: bytes) -> tuple[pd.DataFrame, bool]:
    if not filename or Path(filename).suffix.lower() != ".csv":
        raise CSVProfileError("Upload a file with a .csv extension")
    if not content:
        raise CSVProfileError("The CSV file is empty")
    if len(content) > MAX_CSV_BYTES:
        raise CSVProfileError(f"CSV files must be {MAX_CSV_BYTES // (1024 * 1024)} MB or smaller")

    try:
        decoded = content.decode("utf-8-sig")
        header = next(csv.reader(io.StringIO(decoded), strict=True), None)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise CSVProfileError("The CSV must be valid UTF-8 with a readable header") from exc
    if not header:
        raise CSVProfileError("The CSV must include a header row")
    if len(header) > MAX_PROFILE_COLUMNS:
        raise CSVProfileError(f"CSV files may have at most {MAX_PROFILE_COLUMNS} columns")
    normalized_header = [name.strip() for name in header]
    if any(not name for name in normalized_header):
        raise CSVProfileError("Column names cannot be empty")
    if len(set(normalized_header)) != len(normalized_header):
        raise CSVProfileError("Column names must be unique")
    if any(len(name) > MAX_COLUMN_NAME_LENGTH for name in normalized_header):
        raise CSVProfileError(
            f"Column names must be {MAX_COLUMN_NAME_LENGTH} characters or fewer"
        )

    try:
        frame = pd.read_csv(
            io.BytesIO(content),
            nrows=MAX_PROFILE_ROWS + 1,
            low_memory=False,
            encoding="utf-8-sig",
            on_bad_lines="error",
        )
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError, ValueError) as exc:
        raise CSVProfileError("The CSV rows could not be parsed") from exc

    sampled = len(frame) > MAX_PROFILE_ROWS
    if sampled:
        frame = frame.iloc[:MAX_PROFILE_ROWS]
    return frame, sampled


def profile_csv(filename: str | None, content: bytes) -> dict[str, object]:
    frame, sampled = load_csv_frame(filename, content)

    columns = []
    row_count = len(frame)
    for name in frame.columns:
        series = frame[name]
        if ptypes.is_bool_dtype(series.dtype):
            inferred_type = "boolean"
        elif ptypes.is_numeric_dtype(series.dtype):
            inferred_type = "number"
        elif ptypes.is_datetime64_any_dtype(series.dtype):
            inferred_type = "datetime"
        else:
            non_null = series.dropna().head(1000)
            parsed_dates = pd.to_datetime(non_null, errors="coerce", format="mixed")
            inferred_type = (
                "datetime"
                if len(non_null) and parsed_dates.notna().mean() >= 0.9
                else "text"
            )
        missing_count = int(series.isna().sum())
        columns.append(
            {
                "name": str(name),
                "inferred_type": inferred_type,
                "missing_count": missing_count,
                "missing_percent": round(100 * missing_count / row_count, 2)
                if row_count
                else 0.0,
                "distinct_count": int(series.nunique(dropna=True)),
            }
        )

    return {
        "rows_profiled": row_count,
        "sampled": sampled,
        "column_count": len(columns),
        "columns": columns,
    }


def result_csv(columns: list[str], rows: list[dict[str, object]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        values = []
        for column in columns:
            value = row.get(column)
            if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
                value = "'" + value
            values.append(value)
        writer.writerow(values)
    return output.getvalue().encode("utf-8-sig")
