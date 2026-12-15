import asyncio
import os

import pytest

from agent_jupyter_toolkit.utils import create_notebook_transport

pytestmark = pytest.mark.asyncio

skip_collaboration = pytest.mark.skipif(
    "JAT_COLLAB_URL" not in os.environ,
    reason="Set JAT_COLLAB_URL to run collaboration server tests.",
)


@skip_collaboration
async def test_two_collaboration_clients_converge():
    options = {
        "mode": "remote",
        "path": "collaboration-convergence.ipynb",
        "base_url": os.environ["JAT_COLLAB_URL"].rstrip("/"),
        "token": os.getenv("JAT_COLLAB_TOKEN"),
        "prefer_collab": True,
        "create_if_missing": True,
    }
    first = create_notebook_transport(**options)
    second = create_notebook_transport(**options)
    await first.start()
    await second.start()
    try:
        assert first.selected_transport == "collaboration"
        assert second.selected_transport == "collaboration"
        from agent_jupyter_toolkit.notebook import NotebookBuffer

        staged = NotebookBuffer(first)
        await staged.load()
        staged.append_markdown_cell("# converged")
        await staged.commit()
        assert not staged.dirty

        for _attempt in range(30):
            cells = (await second.fetch()).get("cells", [])
            if any(cell.get("source") == "# converged" for cell in cells):
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("Second collaboration client did not receive the first client's edit")
    finally:
        await second.stop()
        await first.stop()


@skip_collaboration
async def test_two_collaboration_clients_merge_source_and_output_updates():
    options = {
        "mode": "remote",
        "path": "collaboration-two-writer.ipynb",
        "base_url": os.environ["JAT_COLLAB_URL"].rstrip("/"),
        "token": os.getenv("JAT_COLLAB_TOKEN"),
        "prefer_collab": True,
        "create_if_missing": True,
    }
    first = create_notebook_transport(**options)
    second = create_notebook_transport(**options)
    await first.start()
    await second.start()
    try:
        _, cell_id = await first.append_code_cell_with_id("initial")
        for _attempt in range(30):
            try:
                await second.get_cell_by_id(cell_id)
                break
            except KeyError:
                await asyncio.sleep(0.1)
        else:
            pytest.fail("Second client did not receive the code cell")

        output = [{"output_type": "stream", "name": "stdout", "text": "done\n"}]
        await asyncio.gather(
            first.update_cell_outputs_by_id(cell_id, output, 1),
            second.set_cell_source_by_id(cell_id, "collaborator edit"),
        )
        await asyncio.gather(
            first.update_metadata({"writer_one": {"status": "ready"}}),
            second.update_metadata({"writer_two": ["ready"]}),
        )

        for _attempt in range(30):
            snapshots = [await client.fetch() for client in (first, second)]
            cells = [
                next(cell for cell in snapshot["cells"] if cell.get("id") == cell_id)
                for snapshot in snapshots
            ]
            if all(
                cell["source"] == "collaborator edit"
                and cell.get("outputs", [{}])[0].get("text") == "done\n"
                for cell in cells
            ) and all(
                snapshot["metadata"].get("writer_one") == {"status": "ready"}
                and snapshot["metadata"].get("writer_two") == ["ready"]
                for snapshot in snapshots
            ):
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("Collaborative source and output updates did not converge")
    finally:
        await second.stop()
        await first.stop()


@skip_collaboration
async def test_large_collaboration_update_reaches_peer():
    import uuid

    options = dict(
        mode="server",
        path=f"large-{uuid.uuid4().hex}.ipynb",
        base_url=os.environ["JAT_COLLAB_URL"],
        token=os.getenv("JAT_COLLAB_TOKEN"),
        collaboration_mode="required",
        max_message_bytes=8 * 1024 * 1024,
    )
    first = create_notebook_transport(**options)
    second = create_notebook_transport(**options)
    try:
        await first.start()
        await second.start()
        value = "a" * (5 * 1024 * 1024)
        await first.update_metadata({"large": value})
        async with asyncio.timeout(10):
            while (await second.get_metadata()).get("large") != value:
                await asyncio.sleep(0.1)
    finally:
        await second.stop()
        await first.stop()
