"""Filtering Docker socket proxy (spike). Usage: sockproxy.py RUN_ID image-allow-prefix [...]
Listens on TCP 2375, forwards allowed requests to /var/run/docker.sock.
Rules: reads allowed; container/network create are checked and labelled factory.run=RUN_ID; actions on
containers only if they carry that label; privileged/host namespaces/host binds/caps/devices denied;
image pulls and creates limited to allowed prefixes; everything else denied. One request per connection."""
import asyncio, json, re, sys

RUN_ID = sys.argv[1]
IMAGES = sys.argv[2:]
LABEL = "factory.run"
SOCK = "/var/run/docker.sock"
VER = r"(?:/v\d+\.\d+)?"


async def upstream_json(method, path):
    r, w = await asyncio.open_unix_connection(SOCK)
    w.write(f"{method} {path} HTTP/1.1\r\nHost: d\r\nConnection: close\r\n\r\n".encode())
    await w.drain()
    data = await r.read()
    w.close()
    head, _, body = data.partition(b"\r\n\r\n")
    try:
        return json.loads(body.split(b"\r\n")[1] if b"chunked" in head.lower() else body)
    except Exception:
        return None


async def labelled(kind, ident):
    doc = await upstream_json("GET", f"/{kind}/{ident}/json")
    if not doc:
        return False
    labels = (doc.get("Config") or {}).get("Labels") or doc.get("Labels") or {}
    return labels.get(LABEL) == RUN_ID


def normalise(img):
    for pre in ("docker.io/", "index.docker.io/"):
        if img.startswith(pre):
            img = img[len(pre):]
    return img[len("library/"):] if img.startswith("library/") else img


def image_ok(img):
    img = normalise(img)
    return any(img == p or img.startswith(p + ":") or img.startswith(p + "/") or img.startswith(p + "@") for p in IMAGES)


def check_create(body: dict):
    hc = body.get("HostConfig") or {}
    if not image_ok(body.get("Image", "")):
        return f"image {body.get('Image')!r} not allowed"
    if hc.get("Privileged"):
        return "privileged denied"
    for k in ("NetworkMode", "PidMode", "IpcMode", "UsernsMode", "UTSMode"):
        if hc.get(k) == "host":
            return f"{k}=host denied"
    if hc.get("CapAdd"):
        return "CapAdd denied"
    if hc.get("Devices") or hc.get("DeviceRequests"):
        return "devices denied"
    for b in (hc.get("Binds") or []):
        if b.startswith("/") or b.startswith("."):
            return f"host bind {b!r} denied"
    for m in (hc.get("Mounts") or []):
        if m.get("Type") == "bind":
            return "bind mount denied"
    return None


async def decide(method, path, body):
    """Return (None, new_body) to forward, or (reason, None) to deny."""
    p = path.split("?")[0]
    q = path[len(p):]
    if method in ("GET", "HEAD"):
        if re.fullmatch(rf"{VER}/(_ping|version|info|containers/json|images/json|networks)", p) or \
           re.fullmatch(rf"{VER}/(containers|images|networks)/[^/]+/(json|logs|top|stats|changes|get)", p) or re.fullmatch(rf"{VER}/exec/[^/]+/json", p):
            return None, body
        return f"GET {p} not allowed", None
    if method == "POST":
        if re.fullmatch(rf"{VER}/containers/create", p):
            doc = json.loads(body or b"{}")
            why = check_create(doc)
            if why:
                return why, None
            doc.setdefault("Labels", {})[LABEL] = RUN_ID
            return None, json.dumps(doc).encode()
        if re.fullmatch(rf"{VER}/networks/create", p):
            doc = json.loads(body or b"{}")
            if doc.get("Driver") not in (None, "", "bridge") or doc.get("Internal") is False and False:
                return "network driver denied", None
            doc.setdefault("Labels", {})[LABEL] = RUN_ID
            return None, json.dumps(doc).encode()
        if re.fullmatch(rf"{VER}/images/create", p):
            img = re.search(r"fromImage=([^&]+)", q)
            from urllib.parse import unquote
            if img and image_ok(unquote(img.group(1))):
                return None, body
            return "image pull not allowed", None
        m = re.fullmatch(rf"{VER}/containers/([^/]+)/(start|stop|restart|kill|wait|attach|resize|exec|pause|unpause)", p)
        if m:
            if not await labelled("containers", m.group(1)):
                return "container not owned by this run", None
            if m.group(2) == "exec":
                doc = json.loads(body or b"{}")
                if doc.get("Privileged"):
                    return "privileged exec denied", None
            return None, body
        if re.fullmatch(rf"{VER}/exec/[^/]+/(start|resize)", p):
            return None, body  # exec ids are only obtainable for owned containers
        m = re.fullmatch(rf"{VER}/networks/([^/]+)/(connect|disconnect)", p)
        if m:
            if not await labelled("networks", m.group(1)):
                return "network not owned by this run", None
            return None, body
    if method == "DELETE":
        m = re.fullmatch(rf"{VER}/(containers|networks)/([^/]+)", p)
        if m and await labelled(m.group(1), m.group(2)):
            return None, body
        return "delete not allowed", None
    return f"{method} {p} not allowed", None


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        try:
            w.write_eof()
        except Exception:
            w.close()


async def handle(cr, cw):
    try:
        head = await cr.readuntil(b"\r\n\r\n")
        lines = head.decode("latin1").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        headers = {k.lower(): v for k, _, v in (l.partition(": ") for l in lines[1:] if l)}
        body = b""
        if "content-length" in headers:
            body = await cr.readexactly(int(headers["content-length"]))
        elif headers.get("transfer-encoding") == "chunked":
            while True:
                size = int((await cr.readline()).strip() or b"0", 16)
                chunk = await cr.readexactly(size + 2)
                body += chunk[:-2]
                if size == 0:
                    break
        why, new_body = await decide(method, path, body)
        if why:
            print(f"DENY {method} {path} :: {why}", flush=True)
            msg = json.dumps({"message": "denied by factory socket proxy: " + why}).encode()
            cw.write(b"HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nContent-Length: " + str(len(msg)).encode() + b"\r\nConnection: close\r\n\r\n" + msg)
            return
        print(f"ALLOW {method} {path}", flush=True)
        ur, uw = await asyncio.open_unix_connection(SOCK)
        out = [lines[0]]
        for l in lines[1:]:
            if not l:
                continue
            k = l.split(":", 1)[0].lower()
            if k in ("content-length", "transfer-encoding", "connection"):
                continue
            out.append(l)
        if new_body:
            out.append(f"Content-Length: {len(new_body)}")
        out.append("Connection: close")
        uw.write(("\r\n".join(out) + "\r\n\r\n").encode("latin1") + new_body)
        await uw.drain()
        await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        cw.close()


async def main():
    srv = await asyncio.start_server(handle, "0.0.0.0", 2375)
    print("sockproxy run", RUN_ID, "images", IMAGES, flush=True)
    async with srv:
        await srv.serve_forever()

asyncio.run(main())
