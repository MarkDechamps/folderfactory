"""Spike: Testcontainers (Python) through the filtering socket proxy, Ryuk disabled."""
import socket, time
from testcontainers.core.container import DockerContainer
from testcontainers.core.waiting_utils import wait_for_logs

with DockerContainer("redis:7-alpine").with_exposed_ports(6379) as c:
    wait_for_logs(c, "Ready to accept connections", timeout=60)
    host, port = c.get_container_host_ip(), int(c.get_exposed_port(6379))
    print("container up; host", host, "port", port)
    s = socket.create_connection((host, port), timeout=10)
    s.sendall(b"PING\r\n"); print("redis replied:", s.recv(64))
    print("exec:", c.exec("redis-cli ping")[1])
print("context exited (container removed by testcontainers)")
