"""Read-only station feed. Control commands stay on the authenticated HTTP API."""

import asyncio
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

router = APIRouter()
HEARTBEAT = 10


async def _stream(socket, after_seq, run_id, since):
    """
    从初始游标开始推送状态，等待超时时发送心跳并在批次切换时重置游标。
    Args:
        socket (WebSocket): 当前客户端的状态订阅连接。
        after_seq (int): 客户端已接收的最后一个事件序号，初次读取时为 0。
        run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标。
        since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立。
    Returns:
        None: 无返回值。
    """
    app = socket.app.state

    async def send(kind, data=None):
        """
        序列化带服务实例标识的 WebSocket 消息，最多等待五秒完成发送。
        Args:
            kind (str): 消息类型，如 heartbeat 或 station.updated。
            data (dict 或 None): 要附带的工作站数据，心跳可省略，默认为 None。
        Returns:
            None: 无返回值。
        """
        message = {"type": kind, "server_instance": app.instance}
        if data is not None:
            message["data"] = data
        text = await asyncio.to_thread(
            json.dumps, message, ensure_ascii=False, allow_nan=False
        )
        await asyncio.wait_for(socket.send_text(text), 5)

    first = True
    while True:
        try:
            state = await asyncio.wait_for(
                app.service.next_state(
                    after_seq=after_seq, run_id=run_id, since=since, wait=not first
                ),
                HEARTBEAT,
            )
        except TimeoutError:
            state = {"unchanged": True}
        first = False
        if state.get("unchanged"):
            await send("heartbeat")
            continue
        await send("station.updated", state)
        if state["events_reset"]:
            after_seq = 0
        if state["events"]:
            after_seq = state["events"][-1]["seq"]
        run_id, since = state["run_id"], state["state_revision"]


@router.websocket("/ws")
async def station_feed(
    socket: WebSocket,
    after_seq: int = Query(0, ge=0),
    run_id: str | None = None,
    since: str | None = None,
):
    """
    校验本机主机和来源后建立只读状态订阅，收到客户端数据时关闭连接。
    Args:
        socket (WebSocket): 当前客户端的状态订阅连接。
        after_seq (int): 已接收的最后一个事件序号，必须为非负整数，默认为 0。
        run_id (str 或 None): 客户端上次读取的批次标识，用于判断是否重置事件游标，默认为 None。
        since (str 或 None): 客户端上次收到的状态发布版本，与控制版本相互独立，默认为 None。
    Returns:
        None: 无返回值。
    """
    port = socket.scope["server"][1]
    hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
    origins = socket.app.state.frontend_origins | {
        "labflow://app",
        *(f"http://{host}" for host in hosts),
    }
    if (
        socket.headers.get("host") not in hosts
        or socket.headers.get("origin") not in origins
    ):
        await socket.close(code=1008)
        return

    await socket.accept()
    sender = asyncio.create_task(_stream(socket, after_seq, run_id, since))
    receiver = asyncio.create_task(socket.receive())
    try:
        await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        if sender.done():
            sender.result()
        elif receiver.result()["type"] == "websocket.receive":
            await socket.close(code=1008)
    except TimeoutError:
        await socket.close(code=1013)
    except (OSError, WebSocketDisconnect):
        pass
    finally:
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)
