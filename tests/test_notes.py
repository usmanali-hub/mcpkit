"""Notes example server: CRUD, persistence, path confinement."""

import pytest

from mcpkit import InMemoryClient, MCPError, tool_text
from notes_server import NoteStore, build_server


@pytest.fixture()
def notes_client(tmp_path):
    client = InMemoryClient(build_server(tmp_path / "ws"))
    client.initialize(client_name="pytest")
    return client


def test_add_list_search_delete_round_trip(notes_client):
    added = notes_client.call_tool("add_note", {
        "title": "MCP notes", "body": "stdio is newline-delimited JSON",
        "tags": ["mcp"]})
    assert added["isError"] is False
    note_id = added["structuredContent"]["id"]
    assert note_id.startswith("note-")

    listed = notes_client.call_tool("list_notes")["structuredContent"]["notes"]
    assert [n["id"] for n in listed] == [note_id]

    matches = notes_client.call_tool(
        "search_notes", {"query": "STDIO"})["structuredContent"]["matches"]
    assert len(matches) == 1
    assert matches[0]["body"] == "stdio is newline-delimited JSON"

    deleted = notes_client.call_tool("delete_note", {"note_id": note_id})
    assert deleted["structuredContent"] == {"deleted": note_id}
    assert notes_client.call_tool("list_notes")["structuredContent"]["notes"] == []


def test_search_with_no_match_returns_empty(notes_client):
    notes_client.call_tool("add_note", {"title": "A", "body": "alpha"})
    matches = notes_client.call_tool(
        "search_notes", {"query": "zzz"})["structuredContent"]["matches"]
    assert matches == []


def test_notes_persist_across_server_instances(tmp_path):
    workspace = tmp_path / "ws"
    first = InMemoryClient(build_server(workspace))
    first.initialize()
    first.call_tool("add_note", {"title": "Durable", "body": "still here"})

    second = InMemoryClient(build_server(workspace))
    second.initialize()
    notes = second.call_tool("list_notes")["structuredContent"]["notes"]
    assert [n["title"] for n in notes] == ["Durable"]


def test_delete_missing_note_is_tool_error(notes_client):
    result = notes_client.call_tool("delete_note", {"note_id": "note-deadbeef"})
    assert result["isError"] is True
    assert "not found" in tool_text(result)


@pytest.mark.parametrize("evil_id", [
    "../secret", "..\\secret", "/etc/passwd", "note-x/../../secret",
    "..", "a/b", "UPPER", "note_underscore", "",
])
def test_path_confinement_rejects_escaping_ids(notes_client, tmp_path, evil_id):
    secret = tmp_path / "secret.json"
    secret.write_text('{"id": "secret"}', encoding="utf-8")
    if evil_id == "":
        with pytest.raises(MCPError):  # minLength validation at the protocol layer
            notes_client.call_tool("delete_note", {"note_id": evil_id})
    else:
        result = notes_client.call_tool("delete_note", {"note_id": evil_id})
        assert result["isError"] is True
        assert "invalid note id" in tool_text(result) or "escapes" in tool_text(result)
    assert secret.exists(), "file outside the workspace must be untouched"


def test_store_paths_stay_inside_workspace(tmp_path):
    store = NoteStore(tmp_path / "ws")
    note = store.add("T", "B", [])
    assert store._path_for(note["id"]).parent == store.dir


def test_add_note_rejects_empty_title_at_protocol_layer(notes_client):
    with pytest.raises(MCPError) as excinfo:
        notes_client.call_tool("add_note", {"title": "", "body": "x"})
    assert excinfo.value.code == -32602


def test_add_note_rejects_non_string_tag(notes_client):
    with pytest.raises(MCPError) as excinfo:
        notes_client.call_tool("add_note", {"title": "t", "body": "b", "tags": [1]})
    assert excinfo.value.code == -32602
    assert any("tags[0]" in e for e in excinfo.value.data)
