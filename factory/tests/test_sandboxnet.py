import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from factory.sandboxnet import SandboxNet

IMAGE = "fx-agent:spike"


def ready():
    try:
        return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not ready(), reason=f"needs Docker and image {IMAGE}")

SEEN = []


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        SEEN.append(self.headers.get("x-api-key"))
        out = b'{"ok":true}'
        self.send_response(200); self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)

    do_GET = do_POST

    def log_message(self, *a):
        pass


@pytest.fixture
def net():
    up = ThreadingHTTPServer(("0.0.0.0", 0), Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    n = SandboxNet("t" + str(up.server_port), image=IMAGE, api_key="sk-REAL-KEY",
                   upstream=f"http://host.docker.internal:{up.server_port}", allow=["pypi.org"])
    profile = n.up()
    yield n, profile
    n.down()
    up.shutdown()


def in_net(profile, js):
    return subprocess.run(
        ["docker", "run", "--rm", "--network", profile.network, "-e", f"HTTPS_PROXY={profile.proxy}", "-e", f"GW={profile.gateway}", IMAGE,
         "node", "-e", js], capture_output=True, text=True, timeout=90).stdout.strip()


def test_agent_reaches_the_gateway_which_injects_the_real_key(net):
    n, profile = net
    SEEN.clear()
    out = in_net(profile, "fetch(process.env.GW + '/v1/messages', {method:'POST', headers:{'x-api-key':'dummy'}, body:'{}'})"
                          ".then(r => r.text()).then(t => console.log(t)).catch(e => console.log('ERR ' + e.cause?.code))")
    assert out == '{"ok":true}'
    assert SEEN == ["sk-REAL-KEY"]  # the real key reached the provider, never the agent


def test_agent_has_no_direct_route_to_the_internet(net):
    n, profile = net
    out = in_net(profile, "require('net').connect({host:'1.1.1.1', port:443, timeout:4000}).on('connect',()=>{console.log('open');process.exit()})"
                          ".on('error',()=>{console.log('blocked');process.exit()}).on('timeout',()=>{console.log('blocked');process.exit()})")
    assert out == "blocked"


def test_proxy_allows_listed_domains_only(net):
    n, profile = net
    probe = "const {execSync}=require('child_process');" \
            "const t=(u)=>{try{return execSync(`node -e \"fetch('${u}',{signal:AbortSignal.timeout(8000)}).then(r=>console.log(r.status)).catch(e=>console.log('fail'))\"`," \
            "{env:{...process.env,NODE_USE_ENV_PROXY:'1'}}).toString().trim()}catch(e){return 'fail'}};" \
            "console.log(t('https://pypi.org/simple/') + ' ' + t('https://example.com/'))"
    out = in_net(profile, probe)
    assert out == "200 fail"


def test_down_removes_everything(net):
    n, profile = net
    n.down()
    left = subprocess.run(["docker", "ps", "-aq", "--filter", f"label=factory.net={n.name}"], capture_output=True, text=True).stdout.split()
    nets = subprocess.run(["docker", "network", "ls", "-q", "--filter", f"name=fx-{n.name}"], capture_output=True, text=True).stdout.split()
    assert left == [] and nets == []
