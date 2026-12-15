import pytest

from agent_jupyter_toolkit.notebook import NotebookBuffer, make_document_transport

pytestmark = pytest.mark.asyncio


async def test_notebook_buffer_commit(tmp_path):
    notebook_path = tmp_path / "buffer.ipynb"
    transport = make_document_transport(
        mode="local",
        local_path=str(notebook_path),
        remote_base=None,
        remote_path=None,
        token=None,
        headers_json=None,
        create_if_missing=True,
    )

    await transport.start()
    try:
        buffer = NotebookBuffer(transport)
        await buffer.load()
        buffer.append_markdown_cell("# Buffer test")
        await buffer.commit()
    finally:
        await transport.stop()

    assert notebook_path.exists()


async def test_notebook_buffer_cell_id_reads_and_move(tmp_path):
    notebook_path = tmp_path / "buffer_move.ipynb"
    transport = make_document_transport(
        mode="local",
        local_path=str(notebook_path),
        remote_base=None,
        remote_path=None,
        token=None,
        headers_json=None,
        create_if_missing=True,
    )

    await transport.start()
    try:
        buffer = NotebookBuffer(transport)
        await buffer.load()
        buffer.append_code_cell("a = 1")
        buffer.append_markdown_cell("# middle")
        buffer.append_code_cell("b = 2")

        middle_id = buffer[1]["id"]

        assert buffer.resolve_cell_index(middle_id) == 1
        assert buffer.get_cell_by_id(middle_id)["source"] == "# middle"

        buffer.move_cell(0, 2)

        assert [cell["source"] for cell in buffer] == ["# middle", "b = 2", "a = 1"]
        assert buffer.dirty is True
    finally:
        await transport.stop()


async def test_in_place_changes_are_saved_and_failed_saves_remain_dirty(tmp_path, monkeypatch):
    transport = make_document_transport(mode="local", local_path=str(tmp_path / "edits.ipynb"))
    await transport.start()
    buf = NotebookBuffer(transport)
    await buf.load()
    buf.append_code_cell("x=1")
    await buf.commit()
    buf[0]["source"] = "x=2"
    buf.metadata["title"] = "Staged"
    assert buf.dirty
    with monkeypatch.context() as patch:

        def fail(_doc):
            raise OSError("full")

        patch.setattr(transport, "_atomic_write", fail)
        with pytest.raises(OSError):
            await buf.commit()
        assert buf.dirty
    await buf.commit()
    assert not buf.dirty
    assert (await transport.get_cell(0))["source"] == "x=2"
    assert (await transport.get_metadata())["title"] == "Staged"
    await transport.stop()


async def test_background_failure_retries_on_close(tmp_path, monkeypatch, caplog):
    transport = make_document_transport(
        mode="local", local_path=str(tmp_path / "pending.ipynb"), local_autosave_delay=0.001
    )
    await transport.start()
    with monkeypatch.context() as patch:

        def fail(_doc):
            raise OSError("disk offline")

        patch.setattr(transport, "_atomic_write", fail)
        await transport.append_code_cell("persist_me = True")
        await transport._pending_write
        assert "Background notebook save failed" in caplog.text
    await transport.stop()
    assert (await transport.get_cell(0))["source"] == "persist_me = True"
