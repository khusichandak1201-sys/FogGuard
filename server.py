"""Local demo server: python server.py  ->  http://localhost:8000 (stdlib only)."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
from fogguard.sim import Sim, list_fixtures, load_fixture  # noqa: E402

SIM = Sim()
UI = os.path.join(os.path.dirname(__file__), "ui", "index.html")


class H(BaseHTTPRequestHandler):
    def _send(self, obj, code=200, ctype="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/state":
            return self._send(SIM.state())
        if self.path == "/api/fixtures":
            return self._send([{"name": n, "description": load_fixture(n)["description"]} for n in list_fixtures()])
        if self.path in ("/", "/index.html"):
            return self._send(open(UI, "rb").read(), ctype="text/html; charset=utf-8")
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        global SIM
        n = int(self.headers.get("Content-Length", 0))
        p = json.loads(self.rfile.read(n) or b"{}")
        try:
            if self.path == "/api/trip":
                SIM = Sim()
                SIM.new_trip(p)
            elif self.path == "/api/ingest":
                SIM.ingest(float(p["delay_s"]), p.get("platform") or None, float(p.get("age_s", 0)))
            elif self.path == "/api/advance":
                SIM.advance(float(p["seconds"]))
            elif self.path == "/api/replay":
                SIM = Sim()
                SIM.replay(load_fixture(p["name"]))
            else:
                return self._send({"error": "not found"}, 404)
            self._send(SIM.state())
        except Exception as e:  # surface the reason in the UI
            self._send({"error": str(e)}, 400)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    SIM.new_trip(load_fixture("on_time")["trip"])
    print("FogGuard demo on http://localhost:8000")
    ThreadingHTTPServer(("127.0.0.1", 8000), H).serve_forever()
