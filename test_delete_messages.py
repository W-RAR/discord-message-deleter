"""Tests against a made-up Discord. Nothing here goes online. Run: python -m unittest"""
import threading
import time
import tkinter as tk
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import delete_messages as program

ME, OTHER = "1", "2"
FILES = ["a.png", "b.mp4", "c.pdf"]


class FakeDiscord:
    """Server 5 has channels 10, 11 and 12, server 6 has channel 13, and there is one DM, 20."""

    def __init__(self):
        self.lock, self.offline, self.locked, self.deletes, self.slow = threading.Lock(), False, set(), 0, 0
        self.messages = {}
        for number in range(100, 220):
            self.add(number, str(10 + number % 3), OTHER if number % 4 == 0 else ME,
                     [{"filename": FILES[number // 3 % 3]}] if number % 2 else [])

    def add(self, number, channel, author=ME, files=(), kind=0):
        self.messages[number] = {"id": str(number), "channel_id": channel, "author": {"id": author},
                                 "attachments": list(files), "type": kind}

    def count(self, author, channel=None):
        return sum(m["author"]["id"] == author and channel in (None, m["channel_id"]) for m in self.messages.values())

    def send(self, client, method, path):
        time.sleep(self.slow)
        with self.lock:
            return self.answer(client, method, urlparse(path))

    def answer(self, client, method, url):
        parts, query = url.path.split("/"), {k: v[0] for k, v in parse_qs(url.query).items()}
        if client.token != "good":
            return 401, {}, {}
        if method == "DELETE":
            self.deletes += 1
            if self.offline:
                raise OSError("offline")
            if self.deletes == 5:
                return 429, {}, {"retry_after": 0.01}
            message = self.messages[int(parts[-1])]
            assert message["author"]["id"] == ME, "tried to delete someone else's message"
            assert message["channel_id"] == parts[2] and message["type"] == 0
            del self.messages[int(parts[-1])]
            return 204, {}, {}
        if parts[-1] == "search":
            return self.search(parts[1:3], query)
        return 200, {}, {
            "/users/@me": {"id": ME, "username": "me"},
            "/users/@me/guilds": [{"id": "5", "name": "First"}, {"id": "6", "name": "Second"}],
            "/users/@me/channels": [{"id": "20", "recipients": [{"username": "pal"}]}],
            "/guilds/5/channels": [{"id": "9", "type": 4, "name": "category"}]
            + [{"id": c, "type": 0, "name": n} for c, n in (("10", "general"), ("11", "b"), ("12", "c"))],
            "/guilds/6/channels": [{"id": "13", "type": 0, "name": "general"}]}[url.path]

    def search(self, place, query):
        kind, number = place
        if number in self.locked:
            return 403, {}, {"message": "Missing Access"}
        channels = {"5": ["10", "11", "12"], "6": ["13"]}[number] if kind == "guilds" else [number]
        channels = [query["channel_id"]] if "channel_id" in query else channels
        endings = {"image": (".png",), "video": (".mp4",), "file": (".png", ".mp4", ".pdf"), None: None}[query.get("has")]
        hits = [m for n, m in sorted(self.messages.items(), reverse=True)
                if m["channel_id"] in channels and n < int(query.get("max_id", 10 ** 9))
                and (not endings or any(a["filename"].endswith(endings) for a in m["attachments"]))]
        mine = [m for m in hits if m["author"]["id"] == ME]
        nearby = [m for m in hits if m["author"]["id"] == OTHER][:1]  # someone else's comes along
        return 200, {}, {"total_results": len(mine), "messages": [[m, *nearby] for m in mine[:25]]}


class DeleteTest(unittest.TestCase):
    windows = []  # kept until the end, because Tk crashes if another thread cleans a window up

    def setUp(self):
        self.fake, self.asked, self.answer = FakeDiscord(), [], True
        for patch in (mock.patch.object(program.Discord, "send", lambda client, *args: self.fake.send(client, *args)),
                      mock.patch.object(program.messagebox, "askyesno", self.ask)):
            patch.start()
            self.addCleanup(patch.stop)
        try:
            self.app = program.App()
        except tk.TclError as error:
            self.skipTest(f"no screen: {error}")
        self.windows.append(self.app)
        self.addCleanup(self.close)
        self.app.report_callback_exception = lambda kind, error, trace: self.errors.append(error)
        self.errors = []
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        self.load("good", "Signed in")

    def close(self):
        for timer in self.app.tk.splitlist(self.app.tk.call("after", "info")):
            self.app.after_cancel(timer)
        self.app.destroy()

    def ask(self, title, text, **options):
        self.asked.append(text)
        return self.answer

    def until(self, ready):
        end = time.time() + 15
        while not ready():
            self.assertLess(time.time(), end, self.app.status["text"])
            self.app.update()
            time.sleep(0.002)

    def says(self, text):
        self.until(lambda: text in self.app.status["text"])
        return self.app.status["text"]

    def load(self, token, answer):
        self.app.token.insert(0, token)
        self.app.load()
        self.says(answer)

    def row(self, name):
        return next(r for r in self.app.places if self.app.name(r) == name)

    def open(self, server):
        row = self.row(server)
        self.app.tree.focus(row)
        self.app.open_server(None)
        self.until(lambda: self.app.tree.get_children(row)[0] in self.app.places)

    def go(self, *names, answer="Done", kind="Everything", most=""):
        self.app.tick_all(False)
        for name in names:
            self.app.toggle(self.row(name))
        self.app.kind.set(kind)
        self.app.most.delete(0, "end")
        self.app.most.insert(0, most)
        self.app.status["text"] = ""
        self.app.count()
        return self.says(answer)

    def test_deletes_only_my_messages_in_the_ticked_channel(self):
        self.open("Server: First")
        theirs, elsewhere = self.fake.count(OTHER), self.fake.count(ME, "11")
        self.go("Server: First, #general")
        self.assertEqual(self.fake.count(ME, "10"), 0)
        self.assertEqual(self.fake.count(ME, "11"), elsewhere)
        self.go("Server: First")
        self.assertEqual((self.fake.count(ME), self.fake.count(OTHER)), (0, theirs))

    def test_saying_no_deletes_nothing(self):
        self.answer = False
        self.go("Server: First", answer="Nothing deleted")
        self.assertEqual(self.fake.deletes, 0)

    def test_kinds_and_limit(self):
        def left(ending):
            return [n for n, m in self.fake.messages.items() if m["author"]["id"] == ME
                    and any(a["filename"].endswith(ending) for a in m["attachments"])]
        newest, text = sorted(left(".png"))[-2:], self.fake.count(ME)
        self.go("Server: First", kind="Images", most="2")
        self.assertEqual(self.fake.count(ME), text - 2)
        self.assertFalse(set(newest) & set(self.fake.messages))
        pdfs = left(".pdf")
        self.go("Server: First", kind="Images and videos")
        self.assertEqual((left(".png"), left(".mp4"), left(".pdf")), ([], [], pdfs))

    def test_notices_do_not_use_up_the_limit(self):
        for number in (301, 302, 303):
            self.fake.add(number, "10", kind=3)
        self.assertIn("Deleted 5.", self.go("Server: First", most="5"))

    def test_one_locked_chat_does_not_block_the_rest(self):
        self.fake.locked = {"20"}
        self.go("DM: pal", "Server: First")
        self.assertIn("DM: pal (Missing Access)", self.asked[0])
        self.assertEqual(self.fake.count(ME), 0)
        self.assertIn("Skipped 1", self.go("DM: pal", answer="No messages"))

    def test_lost_connection_stops_and_says_so(self):
        real_wait = program.Discord.wait
        with mock.patch.object(program.Discord, "wait", lambda client, seconds: real_wait(client, 0)):
            self.fake.offline = True
            self.assertIn("Deleted 0.", self.go("Server: First", answer="can't be reached"))
        self.assertLessEqual(self.fake.deletes, 6 * program.AT_ONCE)

    def test_stop_says_how_many_are_gone(self):
        self.fake.slow, before = 0.03, self.fake.count(ME)
        self.go("Server: First", answer="a minute")
        self.app.stop()
        text = self.says("Stopped")
        gone = before - self.fake.count(ME)
        self.assertEqual(text, f"Stopped. Deleted {gone}.")
        self.assertTrue(0 < gone < before)

    def test_window_names_the_server_of_each_channel(self):
        self.fake.add(400, "13")
        self.open("Server: First")
        self.open("Server: Second")
        self.go("Server: First, #general", "Server: Second, #general")
        self.assertIn("Server: First, #general\nServer: Second, #general", self.asked[0])

    def test_space_ticks_without_opening(self):
        row = self.row("Server: First")
        self.app.tree.focus(row)
        self.app.update()
        self.app.tree.focus_force()
        self.app.update()
        self.app.tree.event_generate("<space>")
        self.app.update()
        self.assertIn(row, self.app.ticked)
        self.assertFalse(self.app.tree.item(row, "open"))

    def test_stop_is_grey_while_loading_and_a_bad_token_is_refused(self):
        self.app.token.insert(0, "bad")
        self.app.load()
        self.assertEqual(str(self.app.stop_button["state"]), "disabled")
        self.says("rejected")


if __name__ == "__main__":
    unittest.main()
