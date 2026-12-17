import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web


ROOM_CODE_PATTERN = re.compile(r"[A-Za-z0-9]{4}")
MAX_SIGNAL_MESSAGE_SIZE = 128 * 1024
INDEX_FILE = Path(__file__).with_name("index.html")
ROOMS_KEY = web.AppKey("rooms", dict)
BUTTON_LISTENERS_KEY = web.AppKey("button_listeners", set)
DEVICE_ROOMS_KEY = web.AppKey("device_rooms", dict)
BUTTON_PINS = {18, 19, 21, 22}
DEVICE_ROOM_PATTERN = re.compile(r"[A-Fa-f0-9]{32}")
MAX_DEVICE_MESSAGE_LENGTH = 160


async def serve_index(_request):
    return web.FileResponse(INDEX_FILE)


async def send_error(socket, message):
    await socket.send_json({"type": "error", "message": message})
    await socket.close()


async def send_device_json(socket, data):
    await socket.send_str(json.dumps(data, separators=(",", ":")))


async def signal(request):
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.host.lower():
        raise web.HTTPForbidden(text="Cross-origin signaling requests are not allowed.")

    socket = web.WebSocketResponse(
        heartbeat=30,
        max_msg_size=MAX_SIGNAL_MESSAGE_SIZE,
    )
    await socket.prepare(request)

    rooms = request.app[ROOMS_KEY]
    room_code = None
    try:
        async for message in socket:
            if message.type == WSMsgType.TEXT:
                try:
                    data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_error(socket, "Signaling messages must be valid JSON.")
                    break

                if not isinstance(data, dict):
                    await send_error(socket, "Signaling messages must be JSON objects.")
                    break

                if room_code is None:
                    proposed_code = data.get("room")
                    if data.get("type") != "join" or not isinstance(proposed_code, str):
                        await send_error(socket, "Join a room before sending signaling data.")
                        break
                    if not ROOM_CODE_PATTERN.fullmatch(proposed_code):
                        await send_error(socket, "Room codes must contain exactly 4 letters or numbers.")
                        break

                    members = rooms.setdefault(proposed_code, set())
                    if len(members) >= 2:
                        await send_error(socket, "That room already has two clients.")
                        break

                    room_code = proposed_code
                    is_initiator = not members
                    members.add(socket)
                    await socket.send_json({
                        "type": "joined",
                        "room": room_code,
                        "initiator": is_initiator,
                    })
                    if not is_initiator:
                        for peer in tuple(members):
                            if peer is not socket and not peer.closed:
                                await peer.send_json({"type": "peer-joined"})
                    continue

                if data.get("type") != "signal":
                    await send_error(socket, "Only peer connection signaling is accepted after joining.")
                    break

                signal_data = data.get("data")
                if not isinstance(signal_data, dict):
                    await send_error(socket, "The peer connection details are invalid.")
                    break
                if signal_data.get("kind") == "description":
                    description = signal_data.get("description")
                    if (
                        not isinstance(description, dict)
                        or description.get("type") not in {"offer", "answer"}
                        or not isinstance(description.get("sdp"), str)
                    ):
                        await send_error(socket, "The peer connection description is invalid.")
                        break
                elif signal_data.get("kind") == "candidate":
                    candidate = signal_data.get("candidate")
                    if not isinstance(candidate, dict) or not isinstance(candidate.get("candidate"), str):
                        await send_error(socket, "The peer connection candidate is invalid.")
                        break
                else:
                    await send_error(socket, "The peer connection signal type is unsupported.")
                    break

                peers = [
                    peer for peer in rooms.get(room_code, ())
                    if peer is not socket and not peer.closed
                ]
                if not peers:
                    await send_error(socket, "No other client is connected to that room.")
                    break
                await peers[0].send_json({"type": "signal", "data": signal_data})

            elif message.type == WSMsgType.ERROR:
                request.app.logger.warning("Signaling WebSocket error: %s", socket.exception())
                break
    finally:
        if room_code is not None:
            members = rooms.get(room_code)
            if members is not None:
                members.discard(socket)
                for peer in tuple(members):
                    if not peer.closed:
                        try:
                            await peer.send_json({"type": "peer-left"})
                        except ConnectionError:
                            request.app.logger.info("A room client disconnected during notification.")
                if not members:
                    rooms.pop(room_code, None)

    return socket


async def button_input(request):
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.host.lower():
        raise web.HTTPForbidden(text="Cross-origin button connections are not allowed.")

    socket = web.WebSocketResponse(
        heartbeat=30,
        max_msg_size=1024,
    )
    await socket.prepare(request)

    listeners = request.app[BUTTON_LISTENERS_KEY]
    listening = False
    try:
        async for message in socket:
            if message.type == WSMsgType.TEXT:
                try:
                    data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_error(socket, "Button messages must be valid JSON.")
                    break

                if not isinstance(data, dict):
                    await send_error(socket, "Button messages must be JSON objects.")
                    break

                if data.get("type") == "listen":
                    if listening:
                        await send_error(socket, "This connection is already listening.")
                        break
                    listeners.add(socket)
                    listening = True
                    await socket.send_json({"type": "ready"})
                    continue

                pin = data.get("pin")
                if (
                    data.get("type") != "button"
                    or not isinstance(pin, int)
                    or isinstance(pin, bool)
                    or pin not in BUTTON_PINS
                ):
                    await send_error(socket, "Button events must identify GPIO 18, 19, 21, or 22.")
                    break

                event = {"type": "button", "pin": pin}
                for listener in tuple(listeners):
                    if listener.closed:
                        listeners.discard(listener)
                        continue
                    try:
                        await listener.send_json(event)
                    except ConnectionError:
                        listeners.discard(listener)
                        request.app.logger.info("A button listener disconnected during delivery.")

            elif message.type == WSMsgType.ERROR:
                request.app.logger.warning("Button WebSocket error: %s", socket.exception())
                break
    finally:
        if listening:
            listeners.discard(socket)

    return socket


async def device_messages(request):
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.host.lower():
        raise web.HTTPForbidden(text="Cross-origin device connections are not allowed.")

    socket = web.WebSocketResponse(
        heartbeat=30,
        max_msg_size=1024,
    )
    await socket.prepare(request)

    rooms = request.app[DEVICE_ROOMS_KEY]
    room_key = None
    try:
        async for message in socket:
            if message.type == WSMsgType.TEXT:
                try:
                    data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_error(socket, "Device messages must be valid JSON.")
                    break

                if not isinstance(data, dict):
                    await send_error(socket, "Device messages must be JSON objects.")
                    break

                if room_key is None:
                    proposed_key = data.get("room")
                    if data.get("type") != "join" or not isinstance(proposed_key, str):
                        await send_error(socket, "Join a device room before sending messages.")
                        break
                    if not DEVICE_ROOM_PATTERN.fullmatch(proposed_key):
                        await send_error(socket, "Device room keys must contain exactly 32 hexadecimal characters.")
                        break

                    members = rooms.setdefault(proposed_key, set())
                    if len(members) >= 2:
                        await send_error(socket, "That device room already has two devices.")
                        break

                    room_key = proposed_key
                    peer = next(iter(members), None)
                    members.add(socket)
                    await send_device_json(socket, {
                        "type": "joined",
                        "peerConnected": peer is not None,
                    })
                    if peer is not None and not peer.closed:
                        await send_device_json(peer, {"type": "peer-joined"})
                    continue

                message_id = data.get("id")
                text = data.get("text")
                if (
                    data.get("type") != "message"
                    or not isinstance(message_id, int)
                    or isinstance(message_id, bool)
                    or not 0 < message_id <= 0xFFFFFFFF
                    or not isinstance(text, str)
                    or not 1 <= len(text) <= MAX_DEVICE_MESSAGE_LENGTH
                ):
                    await send_error(socket, "Device messages require a valid ID and 1 to 160 characters of text.")
                    break

                peers = [
                    peer for peer in rooms.get(room_key, ())
                    if peer is not socket and not peer.closed
                ]
                if not peers:
                    await send_error(socket, "No other device is connected to that room.")
                    break

                try:
                    await send_device_json(peers[0], {
                        "type": "message",
                        "id": message_id,
                        "text": text,
                    })
                except ConnectionError:
                    request.app.logger.info("A device disconnected during message delivery.")
                    await send_error(socket, "The other device disconnected before delivery.")
                    break
                await send_device_json(socket, {"type": "delivered", "id": message_id})

            elif message.type == WSMsgType.ERROR:
                request.app.logger.warning("Device WebSocket error: %s", socket.exception())
                break
    finally:
        if room_key is not None:
            members = rooms.get(room_key)
            if members is not None:
                members.discard(socket)
                for peer in tuple(members):
                    if not peer.closed:
                        try:
                            await send_device_json(peer, {"type": "peer-left"})
                        except ConnectionError:
                            request.app.logger.info("A device disconnected during peer notification.")
                if not members:
                    rooms.pop(room_key, None)

    return socket


def create_app():
    app = web.Application()
    app[ROOMS_KEY] = {}
    app[BUTTON_LISTENERS_KEY] = set()
    app[DEVICE_ROOMS_KEY] = {}
    app.router.add_get("/", serve_index)
    app.router.add_get("/signal", signal)
    app.router.add_get("/buttons", button_input)
    app.router.add_get("/device", device_messages)
    return app


if __name__ == "__main__":
    web.run_app(
        create_app(),
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
    )
