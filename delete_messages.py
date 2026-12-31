"""Delete your own Discord messages in the servers, channels and DMs you pick."""
import http.client
import json
import mimetypes
import queue
import threading
import time
import tkinter as tk
from collections import defaultdict, deque
from tkinter import font, messagebox, ttk
from urllib.parse import urlencode

AT_ONCE = 4  # channels at the same time, since Discord limits each one separately
NOT_DELETABLE = {1, 2, 3, 4, 5, 14, 15, 16, 17, 21}  # calls, group changes and other notices
CLOSED = {10003, 50001, 50013, 50083}  # channel is gone, hidden or archived
KINDS = {  # menu name: (search filter, file types)
    "Everything": (None, None),
    "Images": ("image", ("image/",)),
    "Videos": ("video", ("video/",)),
    "Images and videos": ("file", ("image/", "video/")),
    "Any file": ("file", ("",)),
}


class Stopped(Exception):
    pass


def has_kind(message, types):
    return any((a.get("content_type") or mimetypes.guess_type(a.get("filename") or "")[0] or "").startswith(types)
               for a in message.get("attachments", []))


def time_left(seconds):
    minutes = round(seconds / 60)
    if minutes < 1:
        return "less than a minute left"
    if minutes < 60:
        return f"about {minutes} min left"
    return f"about {minutes // 60} h {minutes % 60} min left"


class Discord:
    def __init__(self, token):
        self.token, self.stopping = token, threading.Event()
        self.local = threading.local()  # one connection per thread
        self.ready = defaultdict(float)  # when each rate limit lets us send again
        self.me = self.get("/users/@me")

    def wait(self, seconds):
        if self.stopping.wait(max(0, seconds)):
            raise Stopped

    def send(self, method, path, body=None):
        connection = getattr(self.local, "connection", None)
        if not connection:
            connection = self.local.connection = http.client.HTTPSConnection("discord.com", timeout=30)
        try:
            connection.request(method, "/api/v9" + path, body and json.dumps(body), {
                "Authorization": self.token, "User-Agent": "discord-delete/1.2", "Content-Type": "application/json"})
            answer = connection.getresponse()
            data = answer.read()
        except (OSError, http.client.HTTPException):
            connection.close()
            self.local.connection = None
            raise
        try:
            return answer.status, answer.headers, json.loads(data or b"{}")
        except ValueError:
            return answer.status, answer.headers, {}

    def request(self, method, path, limit="other", body=None):
        """Send, wait out rate limits, and retry temporary errors."""
        failures = 0
        while failures < 6:
            self.wait(max(self.ready[limit], self.ready["all"]) - time.monotonic())
            try:
                status, headers, data = self.send(method, path, body)
            except (OSError, http.client.HTTPException):
                status, headers, data = 0, {}, {}
            if status == 429 and "retry_after" in data:
                self.ready["all" if data.get("global") else limit] = time.monotonic() + float(data["retry_after"]) + 0.1
                continue
            if status in (0, 202, 429) or status >= 500:  # 202: search is not ready yet
                failures += 1
                self.wait(2 * failures)
                continue
            if headers.get("X-RateLimit-Remaining") == "0":
                self.ready[limit] = time.monotonic() + float(headers.get("X-RateLimit-Reset-After") or 1)
            if status == 401:
                raise PermissionError("Discord rejected that token.")
            return status, data
        if status == 202:
            raise RuntimeError("Discord is still preparing search for this chat. Try again later.")
        raise ConnectionError("Discord can't be reached, so it stopped. Try again later.")

    def get(self, path, limit="other"):
        status, data = self.request("GET", path, limit)
        if status != 200:
            raise RuntimeError(data.get("message") or f"Error {status}")
        return data

    def open_dm(self, person):
        """The DM with a person, even if it was closed. Sends them nothing."""
        status, data = self.request("POST", "/users/@me/channels", body={"recipient_id": person})
        if status != 200:
            raise RuntimeError(f"Discord didn't open that DM: {data.get('message') or f'error {status}'}.")
        return data

    def search(self, place, kind, before=None):
        """Total number of my messages in a place, and the newest page of them."""
        server, channel = place
        params = {"author_id": self.me["id"], "include_nsfw": "true"}
        if before:
            params["max_id"] = before
        if server and channel:
            params["channel_id"] = channel
        if KINDS[kind][0]:
            params["has"] = KINDS[kind][0]
        path = f"/guilds/{server}" if server else f"/channels/{channel}"
        data = self.get(f"{path}/messages/search?{urlencode(params)}", "search")
        found = {m["id"]: m for group in data.get("messages", []) for m in group
                 if m["author"]["id"] == self.me["id"]}  # never anyone else's
        return data.get("total_results", 0), sorted(found.values(), key=lambda m: -int(m["id"]))

    def find(self, place, kind, most):
        """My messages in one place, newest first. Notices don't count towards `most`."""
        before, empty, types = None, 0, KINDS[kind][1]
        while True:
            total, messages = self.search(place, kind, before)
            if not messages:
                empty += 1
                if not total or empty == 3:  # search sometimes returns an empty page
                    return
                self.wait(2)
                continue
            empty, before = 0, messages[-1]["id"]
            for message in messages:
                if types is None or has_kind(message, types):
                    yield message
                    most -= message.get("type") not in NOT_DELETABLE
                    if not most:
                        return


class Deletion:
    """One thread searches while the others delete, each in its own channel."""

    def __init__(self, discord, places, kind, most, report):
        self.discord, self.report, self.problems = discord, report, []
        self.waiting, self.working, self.searching = defaultdict(deque), set(), True
        self.changed, self.fatal = threading.Condition(), None
        threads = [threading.Thread(target=self.guard, args=(self.delete,), daemon=True) for _ in range(AT_ONCE)]
        for thread in threads:
            thread.start()
        self.guard(lambda: self.find(places, kind, most))
        self.searching = False
        for thread in threads:
            thread.join()
        if self.fatal:
            raise self.fatal

    def guard(self, job):
        """Run job. If it fails, stop every thread."""
        try:
            job()
        except Exception as error:
            self.fatal = self.fatal or error  # the first error is the real reason
            self.discord.stopping.set()

    def find(self, places, kind, most):
        for place in places:
            try:
                for message in self.discord.find(place, kind, most):
                    if message.get("type") in NOT_DELETABLE:
                        self.report(False)
                        continue
                    with self.changed:
                        self.waiting[message["channel_id"]].append(message["id"])
                        self.changed.notify()
            except RuntimeError as error:
                self.problems.append(str(error))

    def next_channel(self):
        """The next channel to delete in, or None when everything is done."""
        with self.changed:
            while True:
                self.discord.wait(0)
                free = [c for c, ids in self.waiting.items() if ids and c not in self.working]
                if free:
                    channel = min(free, key=lambda c: self.discord.ready[c])
                    self.working.add(channel)
                    return channel
                if not self.searching and not any(self.waiting.values()):
                    return None
                self.changed.wait(0.2)

    def delete(self):
        while channel := self.next_channel():
            message = self.waiting[channel].popleft()
            status, data = self.discord.request("DELETE", f"/channels/{channel}/messages/{message}", channel)
            deleted = status == 204 or data.get("code") == 10008  # 10008: already gone
            self.report(deleted)
            with self.changed:
                if data.get("code") in CLOSED:  # the rest would fail too
                    while self.waiting[channel]:
                        self.waiting[channel].popleft()
                        self.report(False)
                self.working.discard(channel)
                self.changed.notify()


def draw_box(size, ticked):
    """Tick box picture. The ones in fonts can be tiny."""
    box = tk.PhotoImage(width=size + size // 3, height=size)  # extra width: gap before the name
    edge, thick = max(1, size // 12), max(2, size // 7)
    box.put("#4f545c", to=(0, 0, size, size))
    box.put("#5865f2" if ticked else "#ffffff", to=(edge, edge, size - edge, size - edge))
    if ticked:
        low = size // 4  # the tick goes down this far, then up twice that
        for step in range(3 * low):
            x, y = size // 8 + step, size // 2 - thick // 2 + (step if step < low else 2 * low - step)
            box.put("#ffffff", to=(x, y, x + thick, y + thick))
    return box


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Delete my Discord messages")
        line = font.nametofont("TkDefaultFont").metrics("linespace")
        self.geometry(f"{line * 34}x{line * 38}")
        style = ttk.Style(self)
        style.configure("Treeview", rowheight=line + 10)
        for item in ("Item", "Treeview.Item"):  # the name depends on the Tk version
            style.configure(item, indicatorsize=line * 3 // 4)
        self.boxes = {on: draw_box(line, on) for on in (False, True)}
        self.discord, self.places, self.ticked, self.todo = None, {}, set(), queue.Queue()
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Token").pack(side="left")
        self.token = ttk.Entry(top, show="\u2022")
        self.token.pack(side="left", fill="x", expand=True, padx=8)
        self.load_button = ttk.Button(top, text="Load", command=self.load)
        self.load_button.pack(side="left")
        self.add_text("Click a name or its box to tick it. Open a server to tick single channels.").pack(fill="x")
        middle = ttk.Frame(self, padding=10)
        self.tree = ttk.Treeview(middle, show="tree", selectmode="browse")
        bar = ttk.Scrollbar(middle, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewOpen>>", self.open_server)
        self.tree.bind("<ButtonRelease-1>", self.click)
        self.tree.bind("<space>", lambda event: (self.toggle(self.tree.focus()), "break")[1])  # break: don't open it
        options = ttk.Frame(self, padding=(10, 0))
        ttk.Button(options, text="Tick all", command=lambda: self.tick_all(True)).pack(side="left")
        ttk.Button(options, text="Untick all", command=lambda: self.tick_all(False)).pack(side="left", padx=8)
        missing = ttk.Frame(self, padding=(10, 10, 10, 0))
        ttk.Label(missing, text="DM not listed? Their user ID").pack(side="left")
        self.person = ttk.Entry(missing, width=21)
        self.person.pack(side="left", padx=8)
        self.add_button = ttk.Button(missing, text="Add", command=self.add_dm, state="disabled")
        self.add_button.pack(side="left")
        choices = ttk.Frame(self, padding=(10, 10, 10, 0))
        ttk.Label(choices, text="Delete").pack(side="left")
        self.kind = ttk.Combobox(choices, values=list(KINDS), state="readonly", width=17)
        self.kind.set("Everything")
        self.kind.pack(side="left", padx=8)
        ttk.Label(choices, text="Newest per chat (empty = all)").pack(side="left", padx=(8, 0))
        self.most = ttk.Entry(choices, width=7)
        self.most.pack(side="left", padx=8)
        bottom = ttk.Frame(self, padding=10)
        self.status = self.add_text("")
        self.status.pack(side="bottom", fill="x", pady=(0, 10))
        bottom.pack(side="bottom", fill="x")
        choices.pack(side="bottom", fill="x")
        missing.pack(side="bottom", fill="x")
        options.pack(side="bottom", fill="x")
        middle.pack(fill="both", expand=True)
        self.delete_button = ttk.Button(bottom, text="Delete my messages", command=self.count, state="disabled")
        self.delete_button.pack(side="left")
        self.stop_button = ttk.Button(bottom, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.after(50, self.run_todo)

    def add_text(self, text):
        label = ttk.Label(self, padding=(10, 0), text=text)
        label.bind("<Configure>", lambda event: label.configure(wraplength=event.width - 20))
        return label

    def run_todo(self):  # only this thread may touch the window
        while not self.todo.empty():
            self.todo.get()()
        self.after(50, self.run_todo)

    def say(self, text):
        self.todo.put(lambda: self.status.configure(text=text))

    def work(self, job, done, can_stop=True, so_far=lambda: ""):
        """Run job in the background, then done(result) in the window."""
        self.busy(True, can_stop)

        def end(text):
            self.todo.put(lambda: (self.busy(False), self.status.configure(text=text + so_far())))

        def run():
            try:
                result = job()
            except Stopped:
                end("Stopped.")
            except Exception as error:
                end(str(error) or type(error).__name__)
            else:
                self.todo.put(lambda: (self.busy(False), done(result)))
        threading.Thread(target=run, daemon=True).start()

    def busy(self, on, can_stop=True):
        self.load_button.configure(state="disabled" if on else "normal")
        self.delete_button.configure(state="disabled" if on or not self.places else "normal")
        self.add_button.configure(state="disabled" if on or not self.discord else "normal")
        self.stop_button.configure(state="normal" if on and can_stop else "disabled")

    def stop(self):
        self.discord.stopping.set()

    def load(self):
        token = self.token.get().strip().strip('"')
        if not token or not token.isascii():
            return self.status.configure(text="Paste your token first.")

        def job():
            discord = Discord(token)
            return discord, discord.get("/users/@me/guilds"), discord.get("/users/@me/channels")

        def done(result):
            self.discord, servers, chats = result
            self.token.delete(0, "end")
            self.tree.delete(*self.tree.get_children())
            self.places, self.ticked = {}, set()
            for chat in chats:
                self.add_chat(chat)
            for server in servers:
                row = self.add("", "Server: " + server["name"], (server["id"], None))
                self.tree.insert(row, "end", text="Loading...")
            self.busy(False)
            self.status.configure(text=f"Signed in as {self.discord.me['username']}.")
        self.status.configure(text="Loading.")
        self.work(job, done, can_stop=False)

    def add_chat(self, chat, where="end"):
        people = ", ".join(p["username"] for p in chat.get("recipients", []))
        return self.add("", "DM: " + (chat.get("name") or people or "unknown"), (None, chat["id"]), where)

    def add_dm(self):
        person = self.person.get().strip()
        if not (person.isascii() and person.isdigit()):
            return self.status.configure(text="Paste their user ID, which is a long number.")

        def done(chat):
            row = next((r for r, place in self.places.items() if place == (None, chat["id"])), None) or self.add_chat(chat, 0)
            self.tick(row, True)
            self.tree.see(row)
            self.person.delete(0, "end")
            self.busy(False)
            self.status.configure(text=f"Added and ticked {self.name(row)}.")
        self.discord.stopping.clear()
        self.work(lambda: self.discord.open_dm(person), done)

    def add(self, parent, text, place, where="end"):
        row = self.tree.insert(parent, where, text=text)
        self.places[row] = place
        self.tick(row, parent in self.ticked)
        return row

    def name(self, row):
        parent = self.tree.parent(row)
        return (self.name(parent) + ", " if parent else "") + self.tree.item(row, "text")

    def tick(self, row, on):
        (self.ticked.add if on else self.ticked.discard)(row)
        self.tree.item(row, image=self.boxes[on])

    def toggle(self, row):
        """A server's tick covers all its channels. Unticking one of them leaves the others."""
        if row not in self.places or str(self.load_button["state"]) == "disabled":
            return
        on, parent = row not in self.ticked, self.tree.parent(row)
        for each in (row, *self.tree.get_children(row)):
            if each in self.places:
                self.tick(each, on)
        if parent and not on:
            self.tick(parent, False)

    def tick_all(self, on):
        for row in self.places:
            if (row in self.ticked) != on:
                self.tick(row, on)

    def click(self, event):
        if "indicator" not in self.tree.identify_element(event.x, event.y):  # the arrow opens a server
            self.toggle(self.tree.identify_row(event.y))

    def open_server(self, event):
        row = self.tree.focus()
        children = self.tree.get_children(row)
        if len(children) != 1 or children[0] in self.places or str(self.load_button["state"]) == "disabled":
            return
        server = self.places[row][0]

        def done(channels):
            self.tree.delete(*children)
            for channel in sorted(channels, key=lambda c: c.get("position", 0)):
                if channel["type"] != 4:  # 4 is a category
                    self.add(row, "#" + channel["name"], (server, channel["id"]))
        self.discord.stopping.clear()
        self.work(lambda: self.discord.get(f"/guilds/{server}/channels"), done)

    def count(self):
        rows = [r for r in self.places if r in self.ticked and self.tree.parent(r) not in self.ticked]
        if not rows:
            return self.status.configure(text="Tick at least one chat.")
        kind, most = self.kind.get(), self.most.get().strip()
        if most and not (most.isdecimal() and int(most)):
            return self.status.configure(text="The number per chat must be 1 or more, or empty for all.")
        most = int(most) if most else 10 ** 9
        chats = [(self.name(r), self.places[r]) for r in rows]
        self.discord.stopping.clear()
        self.status.configure(text="Counting.")

        def shorten(names):
            return "\n".join(names[:12]) + (f"\nand {len(names) - 12} more" if len(names) > 12 else "")

        def job():
            total, found, skipped = 0, [], []
            for name, place in chats:
                try:
                    total += min(most, self.discord.search(place, kind)[0])
                    found.append((name, place))
                except RuntimeError as error:
                    skipped.append(f"{name} ({error})")
            return total, found, skipped

        def done(result):
            total, found, skipped = result
            what = f"Delete up to {total:,} of your messages"
            if kind != "Everything":
                what += f" that have {kind.lower().replace('any file', 'a file')}, text included,"
            what += " from:\n\n" + shorten([name for name, _ in found])
            if skipped:
                what += "\n\nSkipped, because they can't be searched:\n" + shorten(skipped)
            if not total:
                self.status.configure(text="No messages of yours found there."
                                      + (f" Skipped {len(skipped)}: {skipped[0]}." if skipped else ""))
            elif messagebox.askyesno("Delete for good?", what + "\n\nThis can't be undone.",
                                     icon="warning", default="no", parent=self):
                self.delete([place for _, place in found], kind, most, total)
            else:
                self.status.configure(text="Nothing deleted.")
        self.work(job, done)

    def delete(self, places, kind, most, total):
        counts, lock, started = {True: 0, False: 0}, threading.Lock(), time.monotonic()

        def report(deleted):
            with lock:
                counts[deleted] += 1
                handled, seconds = sum(counts.values()), max(1, time.monotonic() - started)
                text = f"Deleted {counts[True]:,} of up to {total:,}. {counts[True] / seconds * 60:,.0f} a minute"
                if handled >= 10:  # too early to tell before that
                    text += ", " + time_left(max(0, total - handled) * seconds / handled)
                self.say(text + ".")

        def job():
            return Deletion(self.discord, places, kind, most, report).problems

        def done(problems):
            text = f"Done. Deleted {counts[True]:,}."
            if counts[False]:
                text += f" {counts[False]:,} couldn't be deleted (calls, closed threads)."
            if problems:
                text += f" {len(problems)} chats failed: {problems[0]}"
            self.status.configure(text=text)
        self.work(job, done, so_far=lambda: f" Deleted {counts[True]:,}.")


if __name__ == "__main__":
    App().mainloop()
