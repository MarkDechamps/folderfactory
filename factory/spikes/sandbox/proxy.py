"""Allowlisting CONNECT proxy (spike). Usage: proxy.py PORT allowed.host [.suffix ...]
Logs one line per request: ALLOW/DENY host:port."""
import asyncio, sys

PORT = int(sys.argv[1])
ALLOW = sys.argv[2:]


def allowed(host: str) -> bool:
    return any(host == a or (a.startswith(".") and host.endswith(a)) for a in ALLOW)


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        w.close()


async def handle(cr, cw):
    try:
        line = (await cr.readline()).decode("latin1").strip()
        while (await cr.readline()).strip():  # drain headers
            pass
        parts = line.split()
        if len(parts) < 2 or parts[0] != "CONNECT":
            print("DENY non-CONNECT", line, flush=True)
            cw.write(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            return
        host, _, port = parts[1].rpartition(":")
        if not allowed(host):
            print(f"DENY {host}:{port}", flush=True)
            cw.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        try:
            ur, uw = await asyncio.open_connection(host, int(port))
        except Exception as e:
            print(f"FAIL {host}:{port} {e}", flush=True)
            cw.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            return
        print(f"ALLOW {host}:{port}", flush=True)
        cw.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await cw.drain()
        await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
    finally:
        cw.close()


async def main():
    srv = await asyncio.start_server(handle, "0.0.0.0", PORT)
    print("listening", PORT, "allow", ALLOW, flush=True)
    async with srv:
        await srv.serve_forever()

asyncio.run(main())
