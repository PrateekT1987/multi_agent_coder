#!/usr/bin/env python3
"""Profile a local or remote data source and print a deterministic JSON summary.

Supports CSV/TSV, JSON, JSONL/NDJSON and small text sources. Used by the
``discover-data-sources`` skill to document schema, sample rows, null counts,
inferred types and source size before a product is built on top of the data.
Uses only the Python standard library; remote reads are bounded and time-limited.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
DEFAULT_ROWS = 10000
EMPTY_VALUES = {"", "null", "none", "nan", "na", "n/a"}


def _read_source(source: str, timeout: float) -> tuple[bytes, str]:
    """Read local file or bounded HTTP(S) resource. Returns (bytes, resolved_name)."""
    if source.startswith(("http://", "https://")):
        request = urllib.request.Request(source, headers={"User-Agent": "data-source-profiler/1.0"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError(f"Remote source exceeds {MAX_BYTES} bytes cap")
            name = source.split("?", 1)[0].rsplit("/", 1)[-1] or "remote"
            return raw, name
    path = Path(source).expanduser()
    if not path.is_file():
        raise ValueError(f"Source file does not exist: {path}")
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError(f"Source exceeds {MAX_BYTES} bytes cap")
    return raw, path.name


def _is_empty(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in EMPTY_VALUES
    return False


def _infer_type(values: list[object]) -> str:
    present = [v for v in values if not _is_empty(v)]
    if not present:
        return "null"
    types: Counter[str] = Counter()
    for value in present:
        if isinstance(value, bool):
            types["bool"] += 1
        elif isinstance(value, int):
            types["int"] += 1
        elif isinstance(value, float):
            types["float"] += 1
        elif isinstance(value, (dict, list)):
            types["object"] += 1
        else:
            text = str(value).strip()
            try:
                int(text)
            except ValueError:
                try:
                    float(text)
                except ValueError:
                    types["string"] += 1
                else:
                    types["float"] += 1
            else:
                types["int"] += 1
    if len(types) == 1:
        return next(iter(types))
    if set(types) <= {"int", "float"}:
        return "number"
    return "mixed:" + "+".join(sorted(types))


def _columns_from_rows(rows: list[dict], columns: list[str] | None = None) -> tuple[list[str], list[dict]]:
    order: list[str] = list(columns or [])
    for row in rows:
        for key in row:
            if key not in order:
                order.append(key)
    schema: list[dict] = []
    for column in order:
        values = [row.get(column) for row in rows]
        nulls = sum(1 for value in values if _is_empty(value))
        schema.append(
            {
                "name": column,
                "inferred_type": _infer_type(values),
                "nulls": nulls,
                "sample_values": [v for v in values if not _is_empty(v)][:3],
            }
        )
    return order, schema


def _profile_csv(raw: bytes, delimiter: str, max_rows: int) -> dict:
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    columns = list(reader.fieldnames or [])
    rows: list[dict] = []
    truncated = False
    for row in reader:
        if len(rows) >= max_rows:
            truncated = True
            break
        rows.append({k: (v if isinstance(v, str) else "") for k, v in row.items() if k is not None})
    _, schema = _columns_from_rows(rows, columns)
    return {
        "rows": len(rows),
        "truncated": truncated,
        "columns": schema,
        "sample": rows[:5],
    }


def _profile_json(raw: bytes, max_rows: int) -> dict:
    data = json.loads(raw.decode("utf-8-sig"))
    if isinstance(data, dict):
        # A wrapper object may contain a single list of records.
        list_keys = [key for key, value in data.items() if isinstance(value, list)]
        if len(list_keys) == 1 and data[list_keys[0]] and isinstance(data[list_keys[0]][0], dict):
            rows = data[list_keys[0]]
        else:
            rows = [data]
    elif isinstance(data, list):
        rows = data
    else:
        rows = [{"value": data}]

    normalized: list[dict] = []
    for item in rows[: max_rows + 1]:
        if isinstance(item, dict):
            normalized.append(item)
        else:
            normalized.append({"value": item})
    truncated = len(rows) > max_rows
    normalized = normalized[:max_rows]
    _, schema = _columns_from_rows(normalized)
    return {
        "rows": len(rows) if not truncated else max_rows,
        "truncated": truncated,
        "columns": schema,
        "sample": normalized[:5],
    }


def _profile_jsonl(raw: bytes, max_rows: int) -> dict:
    text = raw.decode("utf-8-sig", errors="replace")
    rows: list[dict] = []
    truncated = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if len(rows) >= max_rows:
            truncated = True
            break
        item = json.loads(line)
        rows.append(item if isinstance(item, dict) else {"value": item})
    _, schema = _columns_from_rows(rows)
    return {
        "rows": len(rows),
        "truncated": truncated,
        "columns": schema,
        "sample": rows[:5],
    }


def profile_source(
    source: str,
    *,
    fmt: str | None = None,
    sample: int = 5,
    max_rows: int = DEFAULT_ROWS,
    timeout: float = 10.0,
    delimiter: str | None = None,
) -> dict:
    raw, name = _read_source(source, timeout)
    lowered = (fmt or Path(name).suffix.lstrip(".") or "txt").lower()
    if lowered in {"jsonl", "ndjson"}:
        summary = _profile_jsonl(raw, max_rows)
        kind = "jsonl"
    elif lowered == "json":
        summary = _profile_json(raw, max_rows)
        kind = "json"
    elif lowered in {"csv", "tsv"}:
        sep = delimiter or ("\t" if lowered == "tsv" else ",")
        summary = _profile_csv(raw, sep, max_rows)
        kind = "csv"
    else:
        text = raw.decode("utf-8", errors="replace")
        lines = [line for line in text.splitlines() if line.strip()]
        summary = {
            "rows": len(lines),
            "truncated": False,
            "columns": [{"name": "line", "inferred_type": "string", "nulls": 0}],
            "sample": [{"line": line} for line in lines[:sample]],
        }
        kind = "text"
    summary["sample"] = summary["sample"][:sample]
    summary.update(
        {
            "source": source,
            "name": name,
            "format": kind,
            "bytes": len(raw),
            "sha256_prefix": hashlib.sha256(raw).hexdigest()[:16],
        }
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Local path or http(s) URL")
    parser.add_argument("--format", dest="fmt", help="Force format: csv, tsv, json, jsonl, text")
    parser.add_argument("--sample", type=int, default=5, help="Sample rows in output")
    parser.add_argument("--max-rows", type=int, default=DEFAULT_ROWS, help="Rows to scan")
    parser.add_argument("--timeout", type=float, default=10.0, help="Remote timeout in seconds")
    parser.add_argument("--delimiter", help="CSV delimiter override")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON (default)")
    args = parser.parse_args(argv)

    try:
        result = profile_source(
            args.source,
            fmt=args.fmt,
            sample=args.sample,
            max_rows=args.max_rows,
            timeout=args.timeout,
            delimiter=args.delimiter,
        )
    except (ValueError, OSError, json.JSONDecodeError, urllib.error.URLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['name']} ({result['format']}, {result['bytes']} bytes, {result['rows']} rows)")
        for column in result["columns"]:
            print(f"- {column['name']}: {column['inferred_type']} (nulls={column['nulls']})")
        print(f"sample: {json.dumps(result['sample'], indent=2)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
