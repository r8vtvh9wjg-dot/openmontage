import http.client
import json
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

import server

GOOD = {"title": "Monitör", "store": "Mağaza", "city": "Girne", "old_price": 100, "new_price": 40}


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = server.Store(Path(self.tmp.name) / "t.db")
        self.http = server.make_server(self.store, port=0, admin_token="gizli", posts_per_hour=3)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)
        headers = {"Content-Type": "application/json", **headers}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        return res.status, json.loads(raw) if "json" in res.getheader("Content-Type") else raw

    def test_add_and_list(self):
        self.assertEqual(self.call("POST", "/api/deals", GOOD)[0], 201)
        deal = self.call("GET", "/api/deals")[1]["deals"][0]
        self.assertEqual((deal["title"], deal["exact"], deal["lat"]), ("Monitör", 0, server.CITIES["Girne"][0]))

    def test_rejects_bad_input(self):
        bad = [{"title": " "}, {"title": 5}, {"city": "Paris"}, {"new_price": 100}, {"new_price": 0},
               {"new_price": "nan"}, {"old_price": True}, {"lat": 35.2}, {"lat": 41, "lng": 29},
               {"currency": "XXX"}, {"expires": "2020-01-01"}, {"expires": "yarın"}, {"note": "x" * 301}]
        for change in bad:
            with self.subTest(change):
                self.assertEqual(self.call("POST", "/api/deals", {**GOOD, **change})[0], 400)
        self.assertEqual(self.call("POST", "/api/deals", [1])[0], 400)
        self.assertEqual(self.call("POST", "/api/deals", GOOD, **{"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.store.active(), [])
        self.assertEqual(self.call("POST", "/api/deals", GOOD)[0], 201)

    def test_votes_replace_and_hide(self):
        deal = self.store.add(GOOD)
        url = f"/api/deals/{deal}/vote"
        for _ in range(3):
            self.assertEqual(self.call("POST", url, {"voter": "a" * 16, "kind": "bitti"})[0], 200)
        self.assertEqual(self.store.active()[0]["gone_count"], 1)
        for who in "bc":
            self.call("POST", url, {"voter": who * 16, "kind": "bitti"})
        self.assertEqual(self.store.active(), [])
        self.assertEqual(self.call("POST", "/api/deals/999/vote", {"voter": "a" * 16, "kind": "var"})[0], 404)
        self.assertEqual(self.call("POST", url, {"voter": "x", "kind": "var"})[0], 400)

    def test_expired_is_hidden(self):
        deal = self.store.add(GOOD)
        with self.store.connect() as db:
            db.execute("UPDATE deals SET expires=? WHERE id=?",
                       ((server.today() - timedelta(days=1)).isoformat(), deal))
        self.assertEqual(self.store.active(), [])

    def test_rate_limit(self):
        codes = [self.call("POST", "/api/deals", GOOD)[0] for _ in range(4)]
        self.assertEqual(codes, [201, 201, 201, 429])

    def test_delete_needs_token(self):
        deal = self.store.add(GOOD)
        self.store.vote(deal, "a" * 16, "var")
        self.assertEqual(self.call("DELETE", f"/api/deals/{deal}")[0], 403)
        self.assertEqual(self.call("DELETE", f"/api/deals/{deal}", Authorization="Bearer gizli")[0], 200)
        self.assertEqual(self.store.active(), [])

    def test_static_stays_inside_folder(self):
        self.assertIn(b"KKTC", self.call("GET", "/")[1])
        for path in ("/../server.py", "/..%2fserver.py", "//etc/passwd", "/vendor"):
            self.assertEqual(self.call("GET", path)[0], 404)

    def test_import_is_all_or_nothing(self):
        with self.assertRaisesRegex(server.Invalid, "Kayıt 2"):
            self.store.add_many([GOOD, {**GOOD, "city": "Paris"}])
        self.assertEqual(self.store.active(), [])


if __name__ == "__main__":
    unittest.main()
