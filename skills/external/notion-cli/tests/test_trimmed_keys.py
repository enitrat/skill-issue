#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pytest==9.1.1",
#     "requests==2.34.2",
#     "click==8.4.2",
#     "pycryptodome==3.23.0",
#     "pyyaml==6.0.3",
# ]
#
# [tool.uv]
# exclude-newer = "2026-10-27T00:00:00Z"
# ///
"""Property names reach output keys trimmed.

Notion accepts a property named `" Batch"` and hides the space in the app, so
an untrimmed key makes `jq .Batch` read null for every row. No network: the
API is a stub returning one canned row.
"""

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import notion_cli as cli  # noqa: E402

ROW_ID = "11111111-1111-1111-1111-111111111111"


class StubApi:
    """Answers the two calls `query` makes with one row."""

    space_id = "space"

    def __init__(self, row: dict):
        self.row = row

    def post(self, endpoint: str, payload: dict) -> dict:
        return {
            "result": {"reducerResults": {"collection_group_results": {"blockIds": [ROW_ID]}}},
            "recordMap": {"block": {ROW_ID: {"value": self.row}}},
        }

    def records(self, table: str, ids: list) -> dict:
        return {}


def run_query(monkeypatch, schema: dict, props: dict, *args: str) -> list[dict]:
    coll = {"id": "coll", "schema": schema}
    row = {"id": ROW_ID, "alive": True, "properties": props}
    monkeypatch.setattr(cli, "api_or_die", lambda: StubApi(row))
    monkeypatch.setattr(cli, "resolve_collection", lambda api, ref: (coll, "view"))
    monkeypatch.setattr(cli, "cache_names", lambda kind, mapping: None)
    res = CliRunner().invoke(cli.cli, ["query", "db", "--json", *args])
    return json.loads(res.output)


@pytest.fixture
def padded_schema():
    return {
        "title": {"name": "Name", "type": "title"},
        "b1": {"name": " Batch", "type": "text"},
    }


@pytest.fixture
def padded_props():
    return {"title": [["Row one"]], "b1": [["B7"]]}


@pytest.fixture
def twin_schema():
    # padded twin listed first: the trimmed one must still win the bare key
    return {
        "b1": {"name": " Batch ", "type": "text"},
        "b2": {"name": "Batch", "type": "text"},
    }


def test_query_json_key_is_trimmed(monkeypatch, padded_schema, padded_props):
    assert run_query(monkeypatch, padded_schema, padded_props)[0]["Batch"] == "B7"


def test_query_select_accepts_trimmed_name(monkeypatch, padded_schema, padded_props):
    assert run_query(monkeypatch, padded_schema, padded_props, "--select", "Batch")[0] == {"id": ROW_ID, "Batch": "B7"}


def test_collision_bare_key_goes_to_trimmed_property(twin_schema):
    assert cli.schema_by_name({"schema": twin_schema})["Batch"] == ("b2", "text")


def test_collision_padded_property_keyed_by_id(twin_schema):
    assert cli.schema_by_name({"schema": twin_schema})["Batch [b1]"] == ("b1", "text")


def test_collision_query_keeps_both_values(monkeypatch, twin_schema):
    row = run_query(monkeypatch, twin_schema, {"b1": [["padded"]], "b2": [["plain"]]})[0]
    assert (row["Batch"], row["Batch [b1]"]) == ("plain", "padded")


def test_collision_between_padded_names_follows_schema_order():
    sch = cli.schema_by_name({"schema": {"x": {"name": " A", "type": "text"}, "y": {"name": "A ", "type": "text"}}})
    assert (sch["A"], sch["A [y]"]) == (("x", "text"), ("y", "text"))


def test_show_resolves_trimmed_name(padded_schema):
    assert cli.view_property(cli.schema_by_name({"schema": padded_schema}), "Batch") == ("b1", "text")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
