"""CSV file source (streams large files in batches, row-level error reporting)."""

from __future__ import annotations

import codecs
import csv
import io
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ...errors import ConfigurationError
from ...sync.primitives import Cursor
from ..base import (
    Capability,
    ConnectorKind,
    ConnectorSpec,
    EntityDescriptor,
    FieldDescriptor,
    RawRecord,
    SourceConnector,
    SourcePage,
)
from ..registry import register_connector

csv.field_size_limit(1024 * 1024)


class CsvSourceConfig(BaseModel):
    file_key: str = Field(description="Object-store key of the uploaded file")
    file_name: str = Field(default="upload.csv", max_length=255)
    entity: str = Field(default="records", pattern=r"^[a-z][a-z0-9_]{0,48}$")
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    quotechar: str = Field(default='"', min_length=1, max_length=1)
    has_header: bool = True
    column_names: list[str] | None = Field(default=None, description="Required when has_header is false")
    encoding: Literal["utf-8", "utf-8-sig", "latin-1", "cp1252", "utf-16"] = "utf-8-sig"
    id_column: str = Field(description="Column holding the stable record identifier")
    updated_at_column: str | None = None
    skip_blank_lines: bool = True
    max_rows: int = Field(default=1_000_000, ge=1, le=10_000_000)


def _parse_ts(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@register_connector
class CsvSourceConnector(SourceConnector):
    spec = ConnectorSpec(
        type="csv_file", display_name="CSV File", kind=ConnectorKind.SOURCE, config_model=CsvSourceConfig,
        capabilities=frozenset({Capability.READ, Capability.PAGINATION, Capability.SCHEMA_DISCOVERY,
                                Capability.FILE_UPLOAD}),
        description="Uploaded CSV files with configurable delimiter, header and encoding.",
    )
    config: CsvSourceConfig

    def _open_text(self) -> io.TextIOWrapper:
        store = self.runtime.object_store
        if store is None:
            raise ConfigurationError("No object store configured for CSV source")
        raw = store.open(self.runtime.tenant.tenant_id, self.config.file_key)
        return io.TextIOWrapper(raw, encoding=self.config.encoding, errors="strict", newline="")

    async def _probe(self) -> str | None:
        with self._open_text() as f:
            f.readline()
        return f"File '{self.config.file_name}' is readable"

    def _rows(self, start_row: int) -> Any:
        """Yields (row_number, dict | None, error | None). Row numbers are 1-based data rows."""
        c = self.config
        f = self._open_text()
        try:
            reader = csv.reader(f, delimiter=c.delimiter, quotechar=c.quotechar, strict=False)
            if c.has_header:
                try:
                    header = [h.strip() for h in next(reader)]
                except StopIteration:
                    return
                except UnicodeDecodeError:
                    raise ConfigurationError(f"File is not valid {c.encoding}; choose another encoding") from None
            else:
                if not c.column_names:
                    raise ConfigurationError("column_names is required when has_header is false")
                header = c.column_names
            if len(set(header)) != len(header):
                raise ConfigurationError("CSV header contains duplicate column names")
            if c.id_column not in header:
                raise ConfigurationError(f"id_column '{c.id_column}' not found in CSV header")
            n = 0
            while True:
                try:
                    row = next(reader)
                except StopIteration:
                    break
                except UnicodeDecodeError:
                    n += 1
                    if n > start_row:
                        yield n, None, f"Row contains bytes that are not valid {c.encoding}"
                    continue
                except csv.Error as e:
                    n += 1
                    if n > start_row:
                        yield n, None, f"CSV parse error: {str(e)[:120]}"
                    continue
                if c.skip_blank_lines and (not row or all(not x.strip() for x in row)):
                    continue
                n += 1
                if n > c.max_rows:
                    break
                if n <= start_row:
                    continue
                if len(row) != len(header):
                    data = {header[i] if i < len(header) else f"_extra_{i}": v for i, v in enumerate(row)}
                    yield n, data, f"Expected {len(header)} columns but found {len(row)}"
                    continue
                yield n, dict(zip(header, row, strict=True)), None
        finally:
            f.close()

    async def list_entities(self) -> list[EntityDescriptor]:
        sample = await self.sample(self.config.entity, 20)
        fields: dict[str, FieldDescriptor] = {}
        for r in sample:
            for k, v in r.data.items():
                if k not in fields:
                    fields[k] = FieldDescriptor(path=k, type="string", sample=v)
        return [EntityDescriptor(name=self.config.entity, description=f"Rows of {self.config.file_name}",
                                 fields=list(fields.values()))]

    async def fetch(self, entity: str, cursor: Cursor | None, batch_size: int) -> AsyncIterator[SourcePage]:
        start = int(cursor.value) if cursor and cursor.kind == "offset" and cursor.value else 0
        batch: list[RawRecord] = []
        last = start
        c = self.config
        for n, data, err in self._rows(start):
            last = n
            ref = f"{c.file_name}#row={n}"
            if data is None:
                batch.append(RawRecord(external_id=f"row-{n}", data={}, source_ref=ref, parse_error=err))
            else:
                ext = (data.get(c.id_column) or "").strip()
                if not ext and not err:
                    err = f"Missing identifier in column '{c.id_column}'"
                batch.append(RawRecord(
                    external_id=ext or f"row-{n}", data=data, source_ref=ref, parse_error=err,
                    updated_at=_parse_ts(data.get(c.updated_at_column)) if c.updated_at_column else None,
                ))
            if len(batch) >= batch_size:
                yield SourcePage(records=batch, cursor=Cursor(kind="offset", value=last), has_more=True)
                batch = []
        yield SourcePage(records=batch, cursor=Cursor(kind="offset", value=last), has_more=False)


def sniff_csv(sample: bytes, encoding: str = "utf-8-sig") -> dict[str, Any]:
    """Suggest delimiter/header for an uploaded file (used by upload previews)."""
    text = codecs.decode(sample[:65536], encoding, errors="replace")
    try:
        d = csv.Sniffer().sniff(text, delimiters=",;\t|")
        delim = d.delimiter
    except csv.Error:
        delim = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))[:6]
    return {"delimiter": delim, "header": rows[0] if rows else [], "preview_rows": rows[1:6]}
