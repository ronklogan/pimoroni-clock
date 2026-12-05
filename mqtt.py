# A small asyncio MQTT 3.1.1 client for the Presto bedroom clock (QoS 0 only,
# which is all the AWS IoT Device Shadow needs).
#
# Unlike umqtt.simple, nothing here waits on the network while holding up
# the other tasks: the socket is an asyncio stream (like net.py's), a reader
# task delivers messages as they arrive, and a pinger task keeps the
# connection alive and notices when it dies. Only the DNS lookup and the TLS
# handshake's math still block, as in net.py.
#
#   client = mqtt.MQTT("client-id", host, ssl_context, on_message, on_close)
#   await client.connect()                 # raises OSError on failure
#   await client.subscribe("some/topic")
#   await client.publish("some/topic", b"payload")
#   ...on_message(topic: str, payload: bytes) is called for each message,
#   ...on_close() once the connection has ended for any reason
#   await client.close()

import asyncio
import struct
import time

CONNECT_TIMEOUT_MS = 20_000


def _length(n):
    # MQTT "remaining length": 7 bits a byte, low bits first
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | 0x80 if n else byte)
        if not n:
            return bytes(out)


def _string(s):
    b = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


def _packet(kind, body=b""):
    return bytes([kind]) + _length(len(body)) + body


class MQTT:
    def __init__(self, client_id, host, ssl, on_message, on_close=None, port=8883, keepalive=60):
        self.client_id = client_id
        self.host = host
        self.port = port
        self.ssl = ssl
        self.keepalive = keepalive
        self.on_message = on_message
        self.on_close = on_close
        self.connected = False
        self._reader = self._writer = None
        self._tasks = []
        self._lock = asyncio.Lock()
        self._packet_id = 0
        self._last_read = self._last_write = time.ticks_ms()

    async def connect(self, timeout_ms=CONNECT_TIMEOUT_MS):
        try:
            await asyncio.wait_for_ms(self._connect(), timeout_ms)
        except Exception:
            await self._drop()
            raise
        self.connected = True
        self._tasks = [asyncio.create_task(self._read_loop()), asyncio.create_task(self._ping_loop())]

    async def _connect(self):
        # DNS lookup and TLS handshake happen here (the handshake as the
        # first bytes go out and come back)
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port, ssl=self.ssl)
        body = _string("MQTT") + bytes([4, 0x02]) + struct.pack("!H", self.keepalive) + _string(self.client_id)
        await self._send(_packet(0x10, body))  # CONNECT, clean session
        kind, body = await self._read_packet()
        if kind & 0xF0 != 0x20 or len(body) < 2 or body[1] != 0:
            raise OSError("MQTT connect refused: {}".format(body[1] if len(body) > 1 else kind))

    async def subscribe(self, topic):
        # QoS 0. AWS IoT closes the connection if the policy doesn't allow it.
        self._packet_id = self._packet_id % 0xFFFF + 1
        await self._send(_packet(0x82, struct.pack("!H", self._packet_id) + _string(topic) + b"\x00"))

    async def publish(self, topic, payload):
        if isinstance(payload, str):
            payload = payload.encode()
        await self._send(_packet(0x30, _string(topic) + payload))

    async def close(self):
        if self.connected:
            try:
                await asyncio.wait_for_ms(self._send(b"\xe0\x00"), 2000)  # DISCONNECT
            except Exception:
                pass
        await self._drop()

    # --- internals -----------------------------------------------------------

    async def _send(self, data):
        async with self._lock:  # the pinger and publishers share the socket
            self._writer.write(data)
            await self._writer.drain()
            self._last_write = time.ticks_ms()

    async def _read_packet(self):
        first = await self._reader.readexactly(1)
        n = shift = 0
        while True:
            byte = (await self._reader.readexactly(1))[0]
            n |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
        body = await self._reader.readexactly(n) if n else b""
        self._last_read = time.ticks_ms()
        return first[0], body

    async def _read_loop(self):
        try:
            while True:
                kind, body = await self._read_packet()
                if kind & 0xF0 == 0x30:  # PUBLISH (QoS 0: no packet id)
                    n = struct.unpack("!H", body[:2])[0]
                    try:
                        self.on_message(body[2:2 + n].decode(), body[2 + n:])
                    except Exception as e:
                        print("mqtt: message handler failed:", repr(e))
                # SUBACK, PINGRESP: nothing to do; reading them is enough
        except Exception as e:  # EOF, reset, ...
            if self.connected:
                print("mqtt: connection lost:", repr(e))
        await self._drop(from_task=True)

    async def _ping_loop(self):
        # Ping when we've been quiet for half the keepalive; give up when the
        # server's been silent for 1.5 keepalives (it would have answered).
        half = self.keepalive * 500
        while True:
            await asyncio.sleep_ms(half // 4)
            now = time.ticks_ms()
            if time.ticks_diff(now, self._last_read) > self.keepalive * 1500:
                print("mqtt: no reply from the server")
                break
            if time.ticks_diff(now, self._last_write) > half:
                try:
                    await self._send(b"\xc0\x00")  # PINGREQ
                except Exception:
                    break
        await self._drop(from_task=True)

    async def _drop(self, from_task=False):
        was_connected = self.connected
        self.connected = False
        current = asyncio.current_task() if from_task else None
        for task in self._tasks:
            if task is not current:
                task.cancel()
        self._tasks = []
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
            self._reader = self._writer = None
        if was_connected and self.on_close:
            self.on_close()
