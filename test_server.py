import unittest

from aiohttp.test_utils import TestClient, TestServer

from server import create_app


class SignalingServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_app()))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def join_room(self, room_code):
        socket = await self.client.ws_connect("/signal")
        await socket.send_json({"type": "join", "room": room_code})
        return socket, await socket.receive_json()

    async def test_two_clients_exchange_peer_signals(self):
        first, first_join = await self.join_room("T3ST")
        self.assertEqual(first_join, {
            "type": "joined",
            "room": "T3ST",
            "initiator": True,
        })

        second, second_join = await self.join_room("T3ST")
        self.assertEqual(second_join["type"], "joined")
        self.assertFalse(second_join["initiator"])
        self.assertEqual(await first.receive_json(), {"type": "peer-joined"})

        offer = {
            "kind": "description",
            "description": {"type": "offer", "sdp": "test SDP"},
        }
        await first.send_json({"type": "signal", "data": offer})
        self.assertEqual(await second.receive_json(), {"type": "signal", "data": offer})

        await first.close()
        self.assertEqual(await second.receive_json(), {"type": "peer-left"})
        await second.close()

    async def test_room_rejects_a_third_client(self):
        first, _ = await self.join_room("ROOM")
        second, _ = await self.join_room("ROOM")
        await first.receive_json()

        third, response = await self.join_room("ROOM")
        self.assertEqual(response["type"], "error")
        self.assertIn("two clients", response["message"])

        await first.close()
        await second.close()
        await third.close()

    async def test_room_rejects_codes_that_are_not_four_alphanumeric_characters(self):
        for room_code in ("ABC", "ABCDE", "A-12"):
            socket, response = await self.join_room(room_code)
            self.assertEqual(response, {
                "type": "error",
                "message": "Room codes must contain exactly 4 letters or numbers.",
            })
            await socket.close()

    async def test_serves_the_web_client(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("Connect two clients", await response.text())

    async def test_button_events_are_broadcast_to_listeners(self):
        listener = await self.client.ws_connect("/buttons")
        await listener.send_json({"type": "listen"})
        self.assertEqual(await listener.receive_json(), {"type": "ready"})

        device = await self.client.ws_connect("/buttons")
        await device.send_json({"type": "button", "pin": 18})
        self.assertEqual(
            await listener.receive_json(),
            {"type": "button", "pin": 18},
        )

        await device.close()
        await listener.close()

    async def test_button_events_reject_unconfigured_gpio_pins(self):
        for pin in (23, True, [], "18"):
            with self.subTest(pin=pin):
                device = await self.client.ws_connect("/buttons")
                await device.send_json({"type": "button", "pin": pin})
                response = await device.receive_json()
                self.assertEqual(response["type"], "error")
                self.assertIn("GPIO 18, 19, 21, or 22", response["message"])
                await device.close()

    async def join_device_room(self, room_key):
        socket = await self.client.ws_connect("/device")
        await socket.send_json({"type": "join", "room": room_key})
        return socket, await socket.receive_json()

    async def test_two_devices_exchange_messages(self):
        room_key = "0123456789abcdef0123456789abcdef"
        first, first_join = await self.join_device_room(room_key)
        self.assertEqual(first_join, {"type": "joined", "peerConnected": False})

        second, second_join = await self.join_device_room(room_key)
        self.assertEqual(second_join, {"type": "joined", "peerConnected": True})
        self.assertEqual(await first.receive_json(), {"type": "peer-joined"})

        await first.send_json({"type": "message", "id": 42, "text": "Hello!"})
        self.assertEqual(await second.receive_json(), {
            "type": "message",
            "id": 42,
            "text": "Hello!",
        })
        self.assertEqual(await first.receive_json(), {"type": "delivered", "id": 42})

        await first.close()
        await second.close()

    async def test_device_rooms_require_a_32_character_hex_key_and_allow_two_devices(self):
        for room_key in ("short", "0123456789abcdef0123456789abcdeg"):
            socket, response = await self.join_device_room(room_key)
            self.assertEqual(response["type"], "error")
            self.assertIn("32 hexadecimal characters", response["message"])
            await socket.close()

        room_key = "0123456789abcdef0123456789abcdef"
        first, _ = await self.join_device_room(room_key)
        second, _ = await self.join_device_room(room_key)
        await first.receive_json()

        third, response = await self.join_device_room(room_key)
        self.assertEqual(response["type"], "error")
        self.assertIn("two devices", response["message"])

        await first.close()
        await second.close()
        await third.close()

    async def test_device_message_requires_connected_peer_and_valid_text(self):
        room_key = "0123456789abcdef0123456789abcdef"
        device, _ = await self.join_device_room(room_key)
        await device.send_json({"type": "message", "id": 1, "text": "Hello"})
        response = await device.receive_json()
        self.assertEqual(response["type"], "error")
        self.assertIn("No other device", response["message"])
        await device.close()

        sender, _ = await self.join_device_room(room_key)
        receiver, _ = await self.join_device_room(room_key)
        await sender.receive_json()
        await sender.send_json({"type": "message", "id": 1, "text": ""})
        response = await sender.receive_json()
        self.assertEqual(response["type"], "error")
        self.assertIn("1 to 160 characters", response["message"])
        await sender.close()
        await receiver.close()


if __name__ == "__main__":
    unittest.main()
