import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
import zmq

from agent_jupyter_toolkit.kernel import (
    KernelInfoResult,
    SessionConfig,
    UnsupportedKernelCapabilityError,
    create_session,
)
from agent_jupyter_toolkit.kernel.callbacks import OutputCallbackDispatcher
from agent_jupyter_toolkit.kernel.execution_state import ExecutionState
from agent_jupyter_toolkit.kernel.messages import fold_iopub_events
from agent_jupyter_toolkit.kernel.transports.local import LocalTransport
from agent_jupyter_toolkit.kernel.transports.server import ServerTransport
from agent_jupyter_toolkit.kernel.types import ServerConfig
from agent_jupyter_toolkit.utils.execution import convert_to_notebook_result

pytestmark = pytest.mark.asyncio


async def test_local_kernel_output_streaming():
    sess = create_session(SessionConfig(mode="local", kernel_name="python3"))
    await sess.start()
    try:
        got_output = asyncio.Event()
        snapshots: list[list[dict]] = []
        exec_counts: list[int | None] = []

        async def output_callback(outputs, execution_count):
            snapshots.append(list(outputs or []))
            exec_counts.append(execution_count)
            if any(o.get("output_type") == "stream" for o in outputs or []):
                got_output.set()

        res = await sess.execute(
            "print('streamed')\n1+1",
            output_callback=output_callback,
        )

        assert res.status == "ok"
        assert got_output.is_set()
        assert snapshots
        assert any("streamed" in o.get("text", "") for s in snapshots for o in s)

        events = [
            {"header": {"msg_type": "execute_input"}, "content": {"execution_count": 1}},
            {"header": {"msg_type": "stream"}, "content": {"name": "stdout", "text": "hi\n"}},
            {
                "header": {"msg_type": "execute_result"},
                "content": {"data": {"text/plain": "2"}, "metadata": {}, "execution_count": 1},
            },
            {
                "header": {"msg_type": "execute_reply"},
                "content": {"status": "ok", "execution_count": 1},
            },
        ]
        folded = fold_iopub_events(events)
        assert folded.status == "ok"
        assert folded.stdout == "hi\n"
        assert folded.execution_count == 1
        assert any(o.get("output_type") == "execute_result" for o in folded.outputs)
    finally:
        await sess.shutdown()


async def test_local_callback_arrives_before_execution_finishes():
    sess = create_session(SessionConfig(mode="local", kernel_name="python3"))
    await sess.start()
    try:
        streamed = asyncio.Event()

        async def output_callback(outputs, _execution_count):
            if any("before sleep" in output.get("text", "") for output in outputs):
                streamed.set()

        task = asyncio.create_task(
            sess.execute(
                "import time\nprint('before sleep', flush=True)\ntime.sleep(1)",
                output_callback=output_callback,
            )
        )
        await asyncio.wait_for(streamed.wait(), timeout=0.75)
        assert not task.done()
        assert (await task).status == "ok"
    finally:
        await sess.shutdown()


async def test_local_concurrent_executions_keep_their_own_messages():
    sess = create_session(SessionConfig(mode="local", kernel_name="python3"))
    await sess.start()
    try:
        first, second = await asyncio.gather(
            sess.execute("import time; time.sleep(0.1); print('first-only')"),
            sess.execute("print('second-only')"),
        )
        assert "first-only" in first.stdout
        assert "second-only" not in first.stdout
        assert "second-only" in second.stdout
        assert "first-only" not in second.stdout
    finally:
        await sess.shutdown()


async def test_fold_honors_deferred_clear_and_display_update():
    deferred = fold_iopub_events(
        [
            {"msg_type": "stream", "content": {"name": "stdout", "text": "preserve\n"}},
            {"msg_type": "clear_output", "content": {"wait": True}},
        ]
    )
    assert deferred.stdout == "preserve\n"

    updated = fold_iopub_events(
        [
            {
                "msg_type": "display_data",
                "content": {
                    "data": {"text/plain": "before"},
                    "metadata": {},
                    "transient": {"display_id": "display-1"},
                },
            },
            {
                "msg_type": "update_display_data",
                "content": {
                    "data": {"text/plain": "after"},
                    "metadata": {},
                    "transient": {"display_id": "display-1"},
                },
            },
        ]
    )
    assert len(updated.outputs) == 1
    assert updated.outputs[0]["data"]["text/plain"] == "after"
    assert "transient" not in updated.outputs[0]


async def test_execution_state_bounds_and_reports_stream_output():
    state = ExecutionState(max_output_bytes=5)
    state.apply({"msg_type": "stream", "content": {"name": "stdout", "text": "12345678"}})

    result = state.result()

    assert result.stdout == "12345"
    assert result.output_truncated is True
    assert result.dropped_output_bytes == 3


@pytest.mark.parametrize("iopub_order", [None, "before", "after"])
async def test_execute_reply_preserves_error_without_duplicating_iopub(iopub_order):
    name, value = "UnknownSubshellError", "Unknown subshell_id 'deleted'"
    reply = {
        "msg_type": "execute_reply",
        "content": {"status": "error", "ename": name, "evalue": value, "traceback": []},
    }
    traceback = [f"{name}: {value}"] if iopub_order else []
    iopub = {
        "msg_type": "error",
        "content": {"ename": name, "evalue": value, "traceback": traceback},
    }
    events = [reply]
    if iopub_order == "before":
        events.insert(0, iopub)
    elif iopub_order == "after":
        events.append(iopub)

    result = convert_to_notebook_result(fold_iopub_events(events), -1)

    assert result.status == "error"
    assert result.outputs == [
        {"output_type": "error", "ename": name, "evalue": value, "traceback": traceback}
    ]
    assert result.error_message == f"{name}: {value}"
    assert result.text_outputs == [result.error_message]


async def test_shell_only_error_obeys_the_output_limit():
    state = ExecutionState(max_output_bytes=0)
    state.apply(
        {
            "msg_type": "execute_reply",
            "content": {"status": "error", "ename": "ValueError", "evalue": "bad value"},
        }
    )

    result = state.result()
    assert state.snapshot()[0] == result.outputs == []
    assert result.status == "error"
    assert result.output_truncated is True
    assert result.dropped_output_bytes > 0
    assert state.result().dropped_output_bytes == result.dropped_output_bytes


@pytest.mark.parametrize(
    "policy",
    [
        "disabled",
        pytest.param(
            "required",
            marks=pytest.mark.skipif(not zmq.has("curve"), reason="libzmq has no Curve support"),
        ),
    ],
)
async def test_connection_file_attach(policy):
    sess1 = create_session(SessionConfig(transport_encryption=policy))
    await sess1.start()
    try:
        km = sess1.kernel_manager
        assert km is not None
        connection_path = km.connection_file_path
        assert connection_path

        sess2 = create_session(
            SessionConfig(
                mode="local",
                connection_file_name=connection_path,
            )
        )
        await sess2.start()
        await sess2.start()  # Attachment startup is also idempotent.
        try:
            assert await sess2.is_alive()
            assert sess2.session_info().encryption_enabled is (policy == "required")
            assert not sess2.session_info().owns_kernel
            # The borrower receives IOPub broadcasts from the owner too.
            await sess1.execute("print('owner-only')", timeout=10)
            res = await sess2.execute("print('borrower-only')\nx = 10", timeout=10)
            assert res.status == "ok"
            assert res.stdout == "borrower-only\n"
        finally:
            await sess2.shutdown()
        still_running = await sess1.execute("x + 1")
        assert still_running.status == "ok"
        assert still_running.outputs[0]["data"]["text/plain"] == "11"
    finally:
        await sess1.shutdown()


async def test_local_kernel_timeout_still_emits_callback():
    sess = create_session(SessionConfig(mode="local", kernel_name="python3"))
    await sess.start()
    try:
        snapshots: list[list[dict]] = []
        exec_counts: list[int | None] = []

        async def output_callback(outputs, execution_count):
            snapshots.append(list(outputs or []))
            exec_counts.append(execution_count)

        res = await sess.execute(
            "import time\nwhile True:\n    time.sleep(0.1)",
            timeout=0.2,
            output_callback=output_callback,
        )

        assert res.status == "error"
        assert snapshots, "Expected at least the final callback snapshot on timeout"
        assert len(exec_counts) == len(snapshots)
    finally:
        await sess.shutdown()


async def test_display_update_sidecars_share_output_budget_after_clear():
    state = ExecutionState(max_output_bytes=180)
    for index in range(20):
        state.apply(
            {
                "msg_type": "update_display_data",
                "content": {
                    "data": {"text/plain": "x" * 40},
                    "transient": {"display_id": f"display-{index}"},
                },
            }
        )
        state.apply({"msg_type": "clear_output", "content": {"wait": False}})
    result = state.result()
    assert len(json.dumps(result.display_updates).encode()) <= 180
    assert result.output_truncated
    assert result.dropped_output_bytes > 0


async def test_oversized_display_update_keeps_prior_visible_output():
    state = ExecutionState(max_output_bytes=200)
    for kind, value in [("display_data", "before"), ("update_display_data", "x" * 400)]:
        state.apply(
            {
                "msg_type": kind,
                "content": {"data": {"text/plain": value}, "transient": {"display_id": "d"}},
            }
        )
    result = state.result()
    assert result.outputs[0]["data"]["text/plain"] == "before"
    assert result.display_updates == {}
    assert result.output_truncated


async def test_cancelling_execution_cancels_a_blocked_output_callback():
    callback_started = asyncio.Event()
    blocked = asyncio.Event()

    async def callback(*_args):
        callback_started.set()
        await blocked.wait()

    async def execute_interactive(*_args, output_hook, **_kwargs):
        output_hook({"msg_type": "stream", "content": {"name": "stdout", "text": "first"}})
        await blocked.wait()

    transport = LocalTransport()
    transport.kernel_manager._kc = SimpleNamespace(
        execute=Mock(), execute_interactive=AsyncMock(side_effect=execute_interactive)
    )
    task = asyncio.create_task(transport.execute("code", output_callback=callback))
    await asyncio.wait_for(callback_started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert not any(t.get_name() == "ajt-output-callback" for t in asyncio.all_tasks())


async def test_callback_self_cancellation_does_not_deadlock_execution():
    async def callback(*_args):
        raise asyncio.CancelledError

    async def execute_interactive(*_args, output_hook, **_kwargs):
        output_hook({"msg_type": "stream", "content": {"name": "stdout", "text": "first"}})
        return {"content": {"status": "ok", "execution_count": 1}}

    transport = LocalTransport()
    transport.kernel_manager._kc = SimpleNamespace(
        execute=Mock(), execute_interactive=AsyncMock(side_effect=execute_interactive)
    )
    result = await asyncio.wait_for(transport.execute("code", output_callback=callback), 1)

    assert result.status == "ok"
    assert result.callback_status == "error"
    assert "CancelledError" in (result.callback_error or "")


async def test_callback_timeout_is_reported_without_changing_kernel_status():
    blocked = asyncio.Event()

    async def callback(*_args):
        await blocked.wait()

    async def execute_interactive(*_args, output_hook, **_kwargs):
        output_hook({"msg_type": "stream", "content": {"name": "stdout", "text": "first"}})
        return {"content": {"status": "ok", "execution_count": 1}}

    transport = LocalTransport(output_callback_timeout=0.01)
    transport.kernel_manager._kc = SimpleNamespace(
        execute=Mock(), execute_interactive=AsyncMock(side_effect=execute_interactive)
    )
    result = await asyncio.wait_for(transport.execute("code", output_callback=callback), 1)

    assert result.status == "ok"
    assert result.callback_status == "error"
    assert "TimeoutError" in (result.callback_error or "")


async def test_execution_state_coalesces_stream_chunks_without_losing_text():
    state = ExecutionState()
    for _ in range(1_000):
        state.apply({"msg_type": "stream", "content": {"name": "stdout", "text": "x"}})

    assert state.snapshot()[0][0]["text"] == "x" * 1_000
    assert state.result().stdout == "x" * 1_000


async def test_optional_kernel_workflows_are_capability_gated(monkeypatch):
    transport = LocalTransport()
    monkeypatch.setattr(
        transport,
        "kernel_info",
        AsyncMock(return_value=KernelInfoResult(supported_features=[])),
    )

    with pytest.raises(UnsupportedKernelCapabilityError, match="kernel subshells"):
        await transport.create_subshell()
    with pytest.raises(UnsupportedKernelCapabilityError, match="debugger"):
        await transport.debug({"seq": 1, "type": "request", "command": "debugInfo"})


async def test_local_control_request_does_not_wait_for_shell_request_lock():
    transport = LocalTransport()
    transport._supported_features = {"debugger"}
    message = {"header": {"msg_id": "debug-1"}}
    client = SimpleNamespace(
        session=SimpleNamespace(msg=Mock(return_value=message)),
        control_channel=SimpleNamespace(send=Mock()),
        get_control_msg=AsyncMock(
            side_effect=[
                {"parent_header": {"msg_id": "other"}, "msg_type": "debug_reply"},
                {"parent_header": {"msg_id": "debug-1"}, "msg_type": "interrupt_reply"},
                {
                    "parent_header": {"msg_id": "debug-1"},
                    "header": {"msg_type": "debug_reply"},
                    "content": {"success": True, "command": "debugInfo"},
                },
            ]
        ),
    )
    transport.kernel_manager._kc = client

    async with transport._request_lock:
        result = await asyncio.wait_for(
            transport.debug({"seq": 1, "type": "request", "command": "debugInfo"}),
            1,
        )

    assert result["success"] is True
    client.control_channel.send.assert_called_once_with(message)


async def test_new_server_notebook_session_has_a_name_for_jupyterlab():
    transport = ServerTransport(ServerConfig(base_url="http://unused"))
    model = {
        "path": "shared/example.ipynb",
        "name": "example.ipynb",
        "type": "notebook",
        "kernel": {"name": "python3", "id": "kernel-1"},
    }
    reply = SimpleNamespace(raise_for_status=Mock(), json=AsyncMock(return_value=model))
    post = MagicMock()
    post.return_value.__aenter__.return_value = reply
    transport._session = SimpleNamespace(post=post)

    assert await transport._create_session_for_path(model["path"], "kernel-1") == model
    post.assert_called_once_with(
        "http://unused/api/sessions",
        json={
            "path": "shared/example.ipynb",
            "name": "example.ipynb",
            "type": "notebook",
            "kernel": {"id": "kernel-1"},
        },
    )


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("force", [False, True])
async def test_session_allocation_never_reserves_or_deletes_a_kernel(monkeypatch, existing, force):
    path = "shared/test.ipynb"
    transport = ServerTransport(
        ServerConfig(
            base_url="http://unused",
            notebook_path=path,
            kernel_name="custom",
            kernel_allocation="session",
        )
    )
    model = {"id": "s", "path": path, "kernel": {"id": "k", "name": "custom"}}
    http = MagicMock()
    http.get.return_value.__aenter__.return_value = SimpleNamespace(
        raise_for_status=Mock(), json=AsyncMock(return_value=[model] if existing else [])
    )
    http.post.return_value.__aenter__.return_value = SimpleNamespace(
        status=201, raise_for_status=Mock(), json=AsyncMock(return_value=model)
    )
    http.close = AsyncMock()
    http.ws_connect = AsyncMock(return_value=SimpleNamespace(closed=False, close=AsyncMock()))
    transport._session = http
    monkeypatch.setattr(transport, "_start_pump", Mock())
    await transport.start()
    assert transport.kernel_id == "k" and transport.server_session_id == "s"
    assert not transport.owns_session and not transport.owns_kernel
    if existing:
        http.post.assert_not_called()
    else:
        http.post.assert_called_once_with(
            "http://unused/api/sessions",
            json={
                "path": path,
                "name": "test.ipynb",
                "type": "notebook",
                "kernel": {"name": "custom"},
            },
        )
    if force:
        await transport.shutdown_kernel()
    else:
        await transport.shutdown()
    http.delete.assert_not_called()
    http.close.assert_awaited_once()


async def test_session_allocation_rejects_failed_creation_without_fallback(monkeypatch):
    with pytest.raises(ValueError, match="notebook_path"):
        ServerConfig(base_url="http://unused", kernel_allocation="session")
    transport = ServerTransport(
        ServerConfig(
            base_url="http://unused", notebook_path="test.ipynb", kernel_allocation="session"
        )
    )
    http = MagicMock()
    http.close = AsyncMock()
    transport._session = http
    monkeypatch.setattr(transport, "_get_session_for_path", AsyncMock(return_value=None))
    http.post.return_value.__aenter__.return_value = SimpleNamespace(
        raise_for_status=Mock(side_effect=RuntimeError("409 conflict"))
    )
    with pytest.raises(RuntimeError, match="409 conflict"):
        await transport.start()
    assert http.post.call_count == 1
    assert http.post.call_args.args[0] == "http://unused/api/sessions"
    http.delete.assert_not_called()
    http.close.assert_awaited_once()
    assert not transport.owns_session and not transport.owns_kernel


async def test_server_routes_control_reply_while_execution_lock_is_held():
    transport = ServerTransport(ServerConfig(base_url="http://unused"))
    transport._session = SimpleNamespace()
    transport._kernel_id = "kernel-1"
    transport._supported_features = {"debugger"}
    transport._ws = SimpleNamespace(
        closed=False,
        send_json=AsyncMock(),
        send_bytes=AsyncMock(),
    )

    async with transport._exec_lock:
        task = asyncio.create_task(
            transport.debug({"seq": 1, "type": "request", "command": "debugInfo"})
        )
        for _ in range(10):
            if transport._ws.send_json.await_count:
                break
            await asyncio.sleep(0)
        request = transport._ws.send_json.await_args.args[0]
        await transport._dispatch_frame(
            {
                "header": {"msg_type": "debug_reply"},
                "parent_header": {"msg_id": request["header"]["msg_id"]},
                "content": {"success": True, "command": "debugInfo"},
            }
        )
        result = await asyncio.wait_for(task, 1)

    assert result["success"] is True


@pytest.mark.parametrize("callback_before_idle", [False, True])
async def test_server_unregisters_execution_before_waiting_for_final_callback(
    monkeypatch, callback_before_idle
):
    transport = ServerTransport(ServerConfig(base_url="http://unused", output_callback_timeout=1.0))
    transport._session = SimpleNamespace()
    transport._kernel_id = "kernel-1"
    transport._supported_features = {"debugger"}
    sent_requests = asyncio.Queue()
    transport._ws = SimpleNamespace(
        closed=False,
        send_json=AsyncMock(side_effect=sent_requests.put),
        send_bytes=AsyncMock(),
    )
    callback_started = asyncio.Event()
    finalization_started = asyncio.Event()
    release_callback = asyncio.Event()
    original_finish = OutputCallbackDispatcher.finish

    async def finish(dispatcher):
        finalization_started.set()
        return await original_finish(dispatcher)

    monkeypatch.setattr(OutputCallbackDispatcher, "finish", finish)

    async def callback(*_args):
        callback_started.set()
        await release_callback.wait()

    execution = asyncio.create_task(transport.execute("", output_callback=callback))
    debug = None
    try:
        execute_request = await asyncio.wait_for(sent_requests.get(), 1)
        assert execute_request["content"]["code"] == ""
        request_id = execute_request["header"]["msg_id"]
        for msg_type, content in (
            ("execute_reply", {"status": "ok"}),
            ("status", {"execution_state": "idle"}),
        ):
            await transport._dispatch_frame(
                {
                    "header": {"msg_type": msg_type},
                    "parent_header": {"msg_id": request_id},
                    "content": content,
                }
            )
            if callback_before_idle and msg_type == "execute_reply":
                # Streaming callbacks may start before execution has settled.
                await asyncio.wait_for(callback_started.wait(), 1)
                assert request_id in transport._request_queues
                assert not finalization_started.is_set()

        await asyncio.wait_for(finalization_started.wait(), 1)
        await asyncio.wait_for(callback_started.wait(), 1)
        assert request_id not in transport._request_queues
        assert not execution.done()

        async def dispatch_late_output():
            for _ in range(33):
                await transport._dispatch_frame(
                    {
                        "header": {"msg_type": "stream"},
                        "parent_header": {"msg_id": request_id},
                        "content": {"name": "stdout", "text": "late"},
                    }
                )

        await asyncio.wait_for(dispatch_late_output(), 1)

        debug = asyncio.create_task(
            transport.debug({"seq": 1, "type": "request", "command": "debugInfo"})
        )
        debug_request = await asyncio.wait_for(sent_requests.get(), 1)
        await transport._dispatch_frame(
            {
                "header": {"msg_type": "debug_reply"},
                "parent_header": {"msg_id": debug_request["header"]["msg_id"]},
                "content": {"success": True},
            }
        )
        assert (await asyncio.wait_for(debug, 1))["success"] is True
    finally:
        release_callback.set()
        if debug is not None:
            if not debug.done():
                debug.cancel()
            await asyncio.gather(debug, return_exceptions=True)
        result = await asyncio.wait_for(execution, 1)

    assert result.status == "ok"
    assert result.callback_status == "ok"


async def test_health_does_not_steal_execution_reply():
    async with create_session() as session:
        ready = asyncio.Event()

        async def notify(outputs, count):
            if any("begin" in item.get("text", "") for item in outputs):
                ready.set()

        task = asyncio.create_task(
            session.execute(
                "import time\nprint('begin',flush=True)\ntime.sleep(0.5)\nprint('end')",
                timeout=2,
                output_callback=notify,
            )
        )
        try:
            await asyncio.wait_for(ready.wait(), timeout=2)
            result, healthy = await asyncio.wait_for(
                asyncio.gather(task, session.kernel_manager.is_healthy()), timeout=4
            )
            assert healthy and result.status == "ok" and "end" in result.stdout
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def test_timeout_preserves_request_identity_and_attached_interrupt():
    async with create_session() as owner:
        async with create_session(
            SessionConfig(
                connection_file_name=owner.session_info().connection_file,
                allow_attached_interrupt=True,
            )
        ) as attached:
            result = await owner.execute(
                # Let Python service the Windows interrupt event between sleeps.
                "import time\nfor _ in range(200):\n    time.sleep(0.05)",
                timeout=0.3,
                stop_on_error=False,
                metadata={"cellId": "slow"},
            )
            assert result.timed_out and result.outcome == "unknown" and result.request_id
            if os.name == "nt":
                with pytest.raises(UnsupportedKernelCapabilityError, match="Windows"):
                    await attached.interrupt()
                await owner.interrupt()
            else:
                await attached.interrupt()
            recovered = await owner.execute("42", timeout=5)
            assert recovered.status == "ok", recovered.stderr
            assert recovered.outputs[-1]["data"]["text/plain"] == "42"


async def test_windows_attachment_checks_kernel_implementation_before_interrupt(monkeypatch):
    monkeypatch.setattr("agent_jupyter_toolkit.kernel.transports.local.platform", "win32")
    async with create_session() as owner:
        async with create_session(
            SessionConfig(
                connection_file_name=owner.session_info().connection_file,
                allow_attached_interrupt=True,
            )
        ) as attached:
            channel = attached.kernel_manager.client.control_channel
            send = Mock()
            monkeypatch.setattr(channel, "send", send)
            with pytest.raises(UnsupportedKernelCapabilityError, match="Windows"):
                await attached.interrupt()
            send.assert_not_called()


async def test_windows_attachment_allows_kernels_with_message_interrupts(monkeypatch):
    monkeypatch.setattr("agent_jupyter_toolkit.kernel.transports.local.platform", "win32")
    transport = LocalTransport(allow_attached_interrupt=True)
    transport.kernel_manager._kc = SimpleNamespace(
        shell_channel=SimpleNamespace(kernel_implementation="custom")
    )
    request = AsyncMock(return_value={"content": {"status": "ok"}})
    monkeypatch.setattr(transport, "_control_reply", request)
    await transport.interrupt()
    request.assert_awaited_once_with("interrupt_request")


async def test_rebound_server_session_is_never_deleted():
    transport = ServerTransport(ServerConfig(base_url="http://unused", token="private-token"))
    transport._session = SimpleNamespace(close=AsyncMock())
    transport._owns_session = transport._owns_kernel = True
    transport._kernel_id, transport._server_session_id = "original", "session"
    assert "private-token" not in transport._build_ws_url()
    assert "private-token" not in repr(transport.cfg)
    transport._sessions_for_kernel = AsyncMock(return_value=[])
    transport._delete_resource = AsyncMock()
    await transport.shutdown()
    transport._delete_resource.assert_not_called()


async def test_server_debug_events_bounded_and_separate_from_parent_replies():
    transport = ServerTransport(ServerConfig(base_url="http://unused"))
    transport._supported_features = {"debugger"}
    assert (await transport.debug_events())["events"] == []
    queue = transport._register_request("executing")
    for i in range(67):
        await transport._dispatch_frame(
            {
                "msg": {
                    "header": {"msg_type": "debug_event"},
                    "parent_header": {"msg_id": "executing"},
                    "content": {"event": "stopped", "seq": i},
                }
            }
        )
    await transport._dispatch_frame(
        {"msg_type": "debug_event", "content": {"body": "x" * 1024 * 1024}}
    )
    assert queue.empty()
    batch = await transport.debug_events()
    assert batch["dropped"] == 4
    assert [e["seq"] for e in batch["events"]] == list(range(3, 67))
    assert await transport.debug_events() == {"dropped": 0, "events": []}
    await transport.shutdown()


@pytest.mark.parametrize("mode", ["local", "server"])
async def test_debug_events_arrive_while_execute_is_still_running(mode):
    if mode == "server" and "JAT_SERVER_URL" not in os.environ:
        pytest.skip("Set JAT_SERVER_URL to test WebSocket debugger events")
    server = (
        ServerConfig(base_url=os.environ["JAT_SERVER_URL"], token=os.getenv("JAT_SERVER_TOKEN"))
        if mode == "server"
        else None
    )
    async with create_session(SessionConfig(mode=mode, server=server)) as session:
        if "debugger" not in (await session.kernel_info()).supported_features:
            pytest.skip("Kernel lacks debugger support")
        assert await session.debug_events() == {"events": [], "dropped": 0}
        # Publish a synthetic DAP event over the real signed IOPub channel.
        task = asyncio.create_task(
            session.execute(
                """
import time
k=get_ipython().kernel
time.sleep(0.2)
k.session.send(k.iopub_socket, 'debug_event', {'type':'event','event':'stopped'},
               parent=k.get_parent(), ident=b'debug_event')
time.sleep(0.9)
print("finished")
""",
                timeout=8,
            )
        )
        try:
            async with asyncio.timeout(4):
                while not (batch := await session.debug_events())["events"]:
                    await asyncio.sleep(0.02)
            assert batch["events"][0]["event"] == "stopped"
            assert not task.done()
        finally:
            result = await task
        assert result.stdout.strip() == "finished"
