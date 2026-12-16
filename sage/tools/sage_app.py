#!/usr/bin/env python3
"""sage-app: the SAGE daemon dashboard as a desktop window (GTK 4 through the system's PyGObject; no pip).

dp, 2026-12-16: "we need a desktop sage app." The web dashboard costs a browser (Firefox ~550 MB on a 7.5 GB
Sprout); sage_tui costs a terminal. This is a native window over the same facts, read the same way: the
daemon's loopback HTTP routes (/health, /status, /body, /conversations) and the being's output stream file.
Every fetch, renderer and the send rule (the destination is pinned, never retargeted) come from sage_tui,
so the two views cannot drift apart.

Run on the machine (it reads 127.0.0.1, so the daemon's loopback-only rules hold):

    python3 -m sage.tools.sage_app                    # from the SAGE checkout
    python3 -m sage.tools.sage_app --install-desktop  # adds "SAGE" to the desktop's app menu

Pages: Overview (state, ATP, beat, salience, body), Conversations (read, and write where dp may), Output (the
being's model calls as they stream). Network and file reads run on a worker thread; the window never waits
on a slow daemon.
"""
from __future__ import annotations

import os
import sys
import threading
import time

from sage.tools import sage_tui as tui

REFRESH_S = tui.REFRESH_S
STREAM_REFRESH_S = 0.5
TURNS = tui.TURNS
TURN_WIDTH = 4000          # turns are wrapped by the text view, not by the renderer
STREAM_WIDTH = 110         # the stream renderer draws its beat rules this wide


# ---------------------------------------------------------------------------------------------------------------
# Data: gathered off the UI thread. Pure functions below are what the tests exercise.

def gather(sel_id, instance_override=None, fetch=None, with_daemon=True) -> dict:
    """One snapshot. Never raises (tui.fetch never raises; a missing stream file is no events)."""
    fetch = fetch or tui.fetch
    snap = {"t": time.time()}
    if with_daemon:
        snap["health"], _ = fetch("/health")
        snap["status"], _ = fetch("/status")
        body, body_err = fetch("/body")
        if body_err and not body.get("unavailable"):
            body = {"unavailable": body_err}
        snap["body"] = body
        snap["listing"], snap["listing_err"] = fetch("/conversations")
        rows = tui.conversation_rows(snap["listing"])
        ids = [c.get("id") for c in rows]
        cid = sel_id if sel_id in ids else (ids[0] if ids else None)
        snap["conv_id"] = cid
        snap["conv"] = fetch(f"/conversations/{cid}?limit={TURNS}")[0] if cid else {}
    inst = instance_override or (snap.get("listing") or {}).get("instance")
    snap["instance"] = inst
    snap["events"] = tui.read_stream(os.path.join(inst, tui.STREAM_FILE)) if inst else []
    return snap


def overview(health: dict, status: dict, body: dict) -> dict:
    """The numbers the window draws as bars, plus the text lines the TUI would print (one source of wording)."""
    atp = float(status.get("atp_percentage") or health.get("atp_level") or 0)
    mem = (body or {}).get("memory") or {}
    total, used = tui._v(mem, "total_bytes"), tui._v(mem, "used_bytes")
    avail = tui._v(mem, "available_bytes")
    ram = (used / total) if (total and used is not None) else None
    beats = status.get("beats") or {}
    cur = beats.get("current") or {}
    return {
        "state": status.get("metabolic_state") or health.get("metabolic_state") or "?",
        "atp_frac": max(0.0, min(1.0, atp / 100.0)),
        "atp_pct": atp,
        "ram_frac": ram,                       # None = not sensed; never drawn as zero
        "ram_text": (f"{used / tui.GIB:.1f} / {total / tui.GIB:.1f} GiB"
                     + (f" · {avail / 1024 ** 2:.0f} MiB available" if avail is not None else "")
                     if ram is not None else "memory not sensed"),
        "beat": (f"beat running · phase {cur.get('phase', '?')} · {cur.get('age_secs', '?')}s" if cur else
                 f"resting · last beat ended {tui._ago(float(beats.get('since_last_beat_end_secs') or 0))} ago"
                 if beats.get("since_last_beat_end_secs") is not None else "no beat information"),
        "lines": tui.header_lines(health, status, 200) + tui.body_lines(body, health, 200),
    }


def conversation_label(c: dict) -> str:
    wait = f"  +{c.get('awaiting_being')}" if c.get("awaiting_being") else ""
    return f"{c.get('id', '?')}  ({c.get('count', '')}){wait}"


def desktop_entry(repo_root: str, python: str) -> str:
    """The .desktop launcher: runs this module from the checkout it was installed from."""
    return ("[Desktop Entry]\nType=Application\nName=SAGE\nComment=The SAGE being: state, conversations and "
            "live output\n"
            f"Exec={python} -m sage.tools.sage_app\nPath={repo_root}\nIcon=utilities-system-monitor\n"
            "Terminal=false\nCategories=Utility;Monitor;\nStartupWMClass=sage-app\n")


def install_desktop() -> str:
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    d = os.path.join(os.path.expanduser("~"), ".local", "share", "applications")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "sage.desktop")
    with open(path, "w") as f:
        f.write(desktop_entry(repo_root, sys.executable))
    return path


# ---------------------------------------------------------------------------------------------------------------
# The window.

def run(selftest: int = 0) -> int:  # pragma: no cover - needs a display; the data layer above is tested
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk, Pango

    class App(Gtk.Application):
        def __init__(self):
            super().__init__(application_id="io.web4.sage.app")
            self.st = tui.TuiState()
            self.snap = {}
            self.lock = threading.Lock()
            self.stop = threading.Event()
            self.turn_sig = None
            self.stream_sig = None

        # --- build ---------------------------------------------------------------------------------------
        def do_activate(self):
            win = Gtk.ApplicationWindow(application=self, title="SAGE")
            win.set_default_size(1000, 720)
            self.win = win
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for m in ("top", "bottom", "start", "end"):
                getattr(outer, f"set_margin_{m}")(8)
            win.set_child(outer)

            # always-visible strip: state, ATP, memory, output liveness
            strip = Gtk.Grid(column_spacing=10, row_spacing=4)
            self.l_state = Gtk.Label(xalign=0)
            self.l_beat = Gtk.Label(xalign=0)
            self.atp = Gtk.LevelBar(min_value=0, max_value=1, hexpand=True)
            self.l_atp = Gtk.Label(xalign=0, width_chars=8)
            self.ram = Gtk.LevelBar(min_value=0, max_value=1, hexpand=True)
            self.ram.add_offset_value("high", 0.85)
            self.l_ram = Gtk.Label(xalign=0)
            self.l_live = Gtk.Label(xalign=0)
            strip.attach(self.l_state, 0, 0, 1, 1)
            strip.attach(self.l_beat, 1, 0, 3, 1)
            strip.attach(Gtk.Label(label="ATP", xalign=0), 0, 1, 1, 1)
            strip.attach(self.atp, 1, 1, 1, 1)
            strip.attach(self.l_atp, 2, 1, 1, 1)
            strip.attach(Gtk.Label(label="Memory", xalign=0), 0, 2, 1, 1)
            strip.attach(self.ram, 1, 2, 1, 1)
            strip.attach(self.l_ram, 2, 2, 2, 1)
            strip.attach(self.l_live, 0, 3, 4, 1)
            outer.append(strip)

            stack = Gtk.Stack(vexpand=True, hexpand=True)
            side = Gtk.StackSidebar(stack=stack)
            side.set_size_request(140, -1)
            row = Gtk.Box(spacing=8, vexpand=True)
            row.append(side)
            row.append(stack)
            outer.append(row)
            self.stack = stack

            # Overview: the TUI's own lines
            self.ov_view, ov_scroll = self._text_view(mono=True)
            stack.add_titled(ov_scroll, "overview", "Overview")

            # Conversations: list | turns + composer
            conv = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, position=220)
            self.conv_list = Gtk.ListBox()
            self.conv_list.connect("row-selected", self._on_select)
            ls = Gtk.ScrolledWindow(child=self.conv_list)
            conv.set_start_child(ls)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.turn_view, turn_scroll = self._text_view(mono=False)
            self.turn_scroll = turn_scroll
            right.append(turn_scroll)
            comp = Gtk.Box(spacing=6)
            self.entry = Gtk.Entry(hexpand=True, placeholder_text="Message the being (Enter sends)")
            self.entry.connect("activate", self._on_send)
            self.send_btn = Gtk.Button(label="Send")
            self.send_btn.connect("clicked", self._on_send)
            comp.append(self.entry)
            comp.append(self.send_btn)
            right.append(comp)
            self.flash = Gtk.Label(xalign=0, wrap=True)
            right.append(self.flash)
            conv.set_end_child(right)
            stack.add_titled(conv, "conversations", "Conversations")

            # Output stream
            self.stream_view, stream_scroll = self._text_view(mono=True)
            self.stream_scroll = stream_scroll
            stack.add_titled(stream_scroll, "stream", "Output")
            stack.set_visible_child_name("conversations")

            win.connect("close-request", lambda *_: self.stop.set() or False)
            win.present()
            threading.Thread(target=self._worker, daemon=True).start()
            if selftest:
                GLib.timeout_add_seconds(selftest, self._report)

        def _report(self):
            """--selftest: print what the window drew, then quit (proves the paint path end to end)."""
            n = 0
            r = self.conv_list.get_first_child()
            while r is not None:
                n, r = n + 1, r.get_next_sibling()
            text = lambda v: v.get_buffer().get_property("text")  # noqa: E731
            print(f"state: {self.l_state.get_text()} | {self.l_beat.get_text()} | ATP {self.l_atp.get_text()}")
            print(f"memory: {self.l_ram.get_text()}")
            print(f"{self.l_live.get_text()}")
            print(f"conversations: {n} rows, selected {self.st.sel_id}, "
                  f"{text(self.turn_view).count(chr(10) * 2)} turns shown, send enabled {self.entry.get_sensitive()}")
            print(f"output stream: {len(text(self.stream_view).splitlines())} lines")
            self.stop.set()
            self.quit()
            return False

        def _text_view(self, mono: bool):
            v = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                             monospace=mono, vexpand=True, hexpand=True)
            for m in ("left", "right", "top", "bottom"):
                getattr(v, f"set_{m}_margin")(6)
            buf = v.get_buffer()
            buf.create_tag("dim", foreground="gray")
            buf.create_tag("bold", weight=Pango.Weight.BOLD)
            buf.create_tag("who", weight=Pango.Weight.BOLD, foreground="#3b7dd8")
            return v, Gtk.ScrolledWindow(child=v, vexpand=True, hexpand=True)

        # --- data loop -----------------------------------------------------------------------------------
        def _worker(self):
            last_daemon = 0.0
            while not self.stop.is_set():
                daemon_due = time.time() - last_daemon >= REFRESH_S
                with self.lock:
                    sel = self.st.sel_id
                    inst = self.snap.get("instance")
                snap = gather(sel, instance_override=os.environ.get("SAGE_TUI_INSTANCE") or
                              (None if daemon_due else inst), with_daemon=daemon_due)
                if daemon_due:
                    last_daemon = time.time()
                GLib.idle_add(self._apply, snap, daemon_due)
                self.stop.wait(STREAM_REFRESH_S)

        def refresh_now(self):
            threading.Thread(target=lambda: GLib.idle_add(self._apply, gather(self.st.sel_id), True),
                             daemon=True).start()

        # --- paint ---------------------------------------------------------------------------------------
        def _apply(self, snap: dict, daemon: bool):
            with self.lock:
                if daemon:
                    self.snap = snap
                else:
                    self.snap = dict(self.snap, events=snap["events"], instance=snap["instance"])
                s = self.snap
            if daemon:
                ov = overview(s.get("health") or {}, s.get("status") or {}, s.get("body") or {})
                self.l_state.set_markup(f"<b>{GLib.markup_escape_text(ov['state'])}</b>")
                self.l_beat.set_text(ov["beat"])
                self.atp.set_value(ov["atp_frac"])
                self.l_atp.set_text(f"{ov['atp_pct']:.0f}%")
                self.ram.set_visible(ov["ram_frac"] is not None)
                if ov["ram_frac"] is not None:
                    self.ram.set_value(ov["ram_frac"])
                self.l_ram.set_text(ov["ram_text"])
                self._set_lines(self.ov_view, ov["lines"])
                self._paint_list(s)
                self._paint_turns(s)
            self.l_live.set_text("Output: " + tui.stream_status(s.get("events") or [], time.time()))
            self._paint_stream(s)
            return False

        def _paint_list(self, s):
            rows = tui.conversation_rows(s.get("listing"))
            self.st.update(rows)
            have = []
            r = self.conv_list.get_first_child()
            while r is not None:
                have.append(r)
                r = r.get_next_sibling()
            if [getattr(x, "cid", None) for x in have] != [c.get("id") for c in rows]:
                self._painting = True
                for x in have:
                    self.conv_list.remove(x)
                for c in rows:
                    row = Gtk.ListBoxRow()
                    row.cid = c.get("id")
                    row.set_child(Gtk.Label(label=conversation_label(c), xalign=0, margin_start=6,
                                            margin_top=4, margin_bottom=4))
                    self.conv_list.append(row)
                    if row.cid == self.st.sel_id:
                        self.conv_list.select_row(row)
                self._painting = False
            else:
                for x, c in zip(have, rows):
                    x.get_child().set_text(conversation_label(c))
            if s.get("listing_err") and not rows:
                self.flash.set_text(f"conversations not readable: {s['listing_err']}")

        def _paint_turns(self, s):
            conv = s.get("conv") or {}
            meta = conv.get("meta") or {}
            can = tui.writable(meta) and s.get("conv_id") == self.st.sel_id
            self.entry.set_sensitive(can)
            self.send_btn.set_sensitive(can)
            self.entry.set_placeholder_text("Message the being (Enter sends)" if can else
                                            "read-only: dp does not write in this conversation")
            turns = conv.get("turns") or []
            sig = (s.get("conv_id"), len(turns), (turns[-1].get("seq") if turns else None))
            if sig == self.turn_sig:
                return
            self.turn_sig = sig
            follow = self._at_bottom(self.turn_scroll)
            buf = self.turn_view.get_buffer()
            buf.set_text("")
            for t in turns:
                who = t.get("from", "?")
                tag = f" [TEST {t['trial']}]" if t.get("trial") else ""
                buf.insert_with_tags_by_name(buf.get_end_iter(), f"{str(t.get('ts', ''))[11:19]} {who}{tag}\n", "who")
                buf.insert(buf.get_end_iter(), " ".join(str(t.get("text", "")).split()) + "\n\n")
            if follow:
                GLib.idle_add(self._to_bottom, self.turn_scroll)

        def _paint_stream(self, s):
            events = s.get("events") or []
            sig = (len(events), events[-1].get("t") if events else None)
            if sig == self.stream_sig:
                return
            self.stream_sig = sig
            follow = self._at_bottom(self.stream_scroll)
            lines = tui.stream_lines(events, STREAM_WIDTH)
            if not lines:
                lines = ["no output recorded yet" if s.get("instance") else
                         "no instance path yet (the daemon's /conversations gives it)"]
            self._set_lines(self.stream_view, lines)
            if follow:
                GLib.idle_add(self._to_bottom, self.stream_scroll)

        def _set_lines(self, view, lines):
            buf = view.get_buffer()
            buf.set_text("")
            for l in lines:
                tag = ("dim" if l.startswith("  │") else "bold" if l.startswith(("──", "▸")) else None)
                if tag:
                    buf.insert_with_tags_by_name(buf.get_end_iter(), l + "\n", tag)
                else:
                    buf.insert(buf.get_end_iter(), l + "\n")

        @staticmethod
        def _at_bottom(scroll) -> bool:
            a = scroll.get_vadjustment()
            return a.get_value() >= a.get_upper() - a.get_page_size() - 40

        @staticmethod
        def _to_bottom(scroll):
            a = scroll.get_vadjustment()
            a.set_value(a.get_upper() - a.get_page_size())
            return False

        # --- actions -------------------------------------------------------------------------------------
        def _on_select(self, _box, row):
            if row is None or getattr(self, "_painting", False):
                return
            if row.cid != self.st.sel_id:
                self.st.sel_id = row.cid
                self.turn_sig = None
                self.flash.set_text("")
                self.refresh_now()

        def _on_send(self, *_):
            text = self.entry.get_text().strip()
            meta = ((self.snap.get("conv") or {}).get("meta") or {})
            if not text or not self.st.begin(meta):
                return
            self.st.draft = text                          # destination pinned by begin(): the shown conversation
            self.entry.set_sensitive(False)
            self.send_btn.set_sensitive(False)

            def go():
                ok = self.st.send()
                GLib.idle_add(self._sent, ok)
            threading.Thread(target=go, daemon=True).start()

        def _sent(self, ok: bool):
            self.flash.set_text(self.st.flash)
            if ok:
                self.entry.set_text("")
            else:
                self.st.cancel()                          # the draft stays in the entry, not in TuiState
            self.entry.set_sensitive(True)
            self.send_btn.set_sensitive(True)
            self.refresh_now()
            return False

    GLib.set_prgname("sage-app")
    return App().run([sys.argv[0]])


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--install-desktop" in argv:
        print(f"installed {install_desktop()}")
        return 0
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        return 0
    return run(selftest=8 if "--selftest" in argv else 0)


if __name__ == "__main__":
    sys.exit(main())
