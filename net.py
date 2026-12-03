# Non-blocking network helpers for the Presto bedroom clock, for use from
# asyncio tasks: an HTTPS GET and an NTP time query. While these wait on
# the network, other tasks (drawing the clock, reading touches) keep running.
#
# Two things still block briefly, whatever we do: the DNS lookup (MicroPython
# has no asynchronous getaddrinfo) and the TLS handshake's math. Only call
# these while Wi-Fi is connected, or the DNS lookup can hang for seconds.
#
#   import net
#   body = await net.get("https://example.com/file")   # bytes, or raises
#   utc = await net.ntp_time()                          # device-epoch seconds
#   net.set_rtc(utc)

import asyncio
import socket
import ssl
import struct
import time
import machine

HTTP_TIMEOUT_MS = 20_000
NTP_HOST = "pool.ntp.org"
NTP_TIMEOUT_MS = 3_000

# Seconds from the NTP epoch (1900) to the device's time.time() epoch
NTP_DELTA = 3155673600 if time.gmtime(0)[0] == 2000 else 2208988800


def _split_url(url):
    # "https://host/path" -> (host, port, path, use TLS)
    scheme, _, rest = url.partition("://")
    host, slash, path = rest.partition("/")
    port = 443 if scheme == "https" else 80
    if ":" in host:
        host, port = host.split(":")
        port = int(port)
    return host, port, slash + path, scheme == "https"


async def _get(url):
    host, port, path, tls = _split_url(url)
    context = None
    if tls:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.verify_mode = ssl.CERT_NONE  # as MicroPython's requests does
    reader, writer = await asyncio.open_connection(host, port, ssl=context)
    try:
        # HTTP/1.0: the server closes the connection after the body and never
        # sends it in chunks, so reading to the end is all we need to do
        writer.write("GET {} HTTP/1.0\r\nHost: {}\r\nUser-Agent: presto-clock\r\n\r\n"
                     .format(path or "/", host).encode())
        await writer.drain()
        status = await reader.readline()
        parts = status.split(None, 2)
        if len(parts) < 2 or parts[1] != b"200":
            raise OSError("HTTP " + status.decode().strip())
        length = None
        while True:
            line = await reader.readline()
            if line in (b"\r\n", b"\n", b""):
                break
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                length = int(value.strip())
        if length is not None:
            return await reader.readexactly(length)
        chunks = []
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
    finally:
        writer.close()
        await writer.wait_closed()


async def get(url, timeout_ms=HTTP_TIMEOUT_MS):
    # The body of url as bytes. Raises OSError or asyncio.TimeoutError.
    return await asyncio.wait_for_ms(_get(url), timeout_ms)


async def ntp_time(host=NTP_HOST, timeout_ms=NTP_TIMEOUT_MS):
    # Current UTC time from an NTP server, in seconds since the device's
    # epoch. Raises OSError or asyncio.TimeoutError.
    address = socket.getaddrinfo(host, 123)[0][-1]  # DNS: blocks briefly
    query = bytearray(48)
    query[0] = 0x1B  # NTP version 3, client mode
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        s.sendto(query, address)
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
        while True:
            try:
                reply = s.recv(48)
                break
            except OSError:  # nothing yet: let other tasks run, then look again
                if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                    raise asyncio.TimeoutError
                await asyncio.sleep_ms(20)
    finally:
        s.close()
    seconds = struct.unpack("!I", reply[40:44])[0]  # transmit time, whole seconds
    return seconds - NTP_DELTA


def set_rtc(utc):
    # Set the real-time clock (which holds UTC) the way ntptime does
    tm = time.gmtime(utc)
    machine.RTC().datetime((tm[0], tm[1], tm[2], tm[6] + 1, tm[3], tm[4], tm[5], 0))
