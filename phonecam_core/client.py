"""Tiny HTTP client for the control API (used by the CLI and the GUI)."""
import json
import urllib.error
import urllib.request

from . import osdeps


def _url(path):
    return f"http://127.0.0.1:{osdeps.control_port()}{path}"


def request(path, body=None, timeout=3):
    """-> (http_status, parsed_json) or (None, None) when the daemon is not reachable."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(_url(path), data=data, method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, ValueError):
        return None, None


def status():
    code, obj = request("/v2/status")
    return obj if code == 200 else None


def set_settings(**changes):
    return request("/v2/set", changes)


def action(name):
    return request("/v2/action", {"action": name})


def app_peers():
    code, obj = request("/v2/app/peers")
    return obj if code == 200 else None
