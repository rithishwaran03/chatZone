# -*- coding: UTF-8 -*-
"""Listen together: friends hear the same video or podcast at the same time, and talk by voice.

Only the address, position and play or pause state travel between friends. Each computer plays the media itself.
The person who last chose, paused or skipped leads, and the others follow.
"""
import json
import os
import subprocess
import threading
import time
import urllib.parse

import addonHandler
import gui
import ui
import wx
from logHandler import log

from . import calls, catalog, player, rooms, sounds, voice, youtube
from .uihelp import speak, confirm

addonHandler.initTranslation()

HEARTBEAT = 3          # seconds between the leader's position reports
LEADER_GONE = 12       # after this much silence, someone else takes the lead
DRIFT = 3              # seconds of difference allowed while playing
MAX_PEOPLE = 16


def is_youtube(url):
	host = (urllib.parse.urlparse(url).hostname or "").lower()
	return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def safe_url(url):
	return isinstance(url, str) and url.startswith(("https://", "http://")) and len(url) <= 1500


class Sync(object):
	"""What the room is playing. A higher (version, owner) wins, so everyone ends up with the same choice."""

	def __init__(self, me):
		self.me = me
		self.v, self.o = 0, ""
		self.url, self.title, self.pos, self.paused, self.action = "", "", 0.0, False, ""
		self.heard = 0

	def change(self, action, **values):
		for key, value in values.items():
			setattr(self, key, value)
		self.v, self.o, self.action = self.v + 1, self.me, action

	def message(self, ready):
		return json.dumps({"v": self.v, "o": self.o, "u": self.url, "t": self.title[:120], "p": round(self.pos, 1),
			"s": self.paused, "a": self.action, "r": ready})

	def receive(self, text, now):
		"""None to ignore, or (message, True when it is a new choice)."""
		try:
			m = json.loads(text)
			key = (int(m["v"]), str(m["o"]))
			m["p"] = max(0.0, float(m["p"]))
			if not safe_url(m["u"]):
				return None
		except (ValueError, KeyError, TypeError):
			return None
		if key < (self.v, self.o):
			return None
		new = key > (self.v, self.o)
		self.v, self.o = key
		self.url, self.title, self.pos, self.paused = m["u"], str(m.get("t", "")), m["p"], bool(m.get("s"))
		self.action, self.heard = str(m.get("a", "")), now
		return m, new

	def leader_gone(self, now):
		return bool(self.url) and self.o != self.me and now - self.heard > LEADER_GONE


class Media(object):
	"""The bundled mpv player, controlled through its pipe."""

	def __init__(self, screen):
		self.screen = screen
		self.proc = self.pipe = None
		self.number = 0
		self.level = 70
		self.address = r"\\.\pipe\chatzone-together-%d" % os.getpid()

	def load(self, url, start=0, paused=False):
		self.stop()
		folder = os.path.dirname(player.MPV)
		args = [player.MPV, "--no-config", "--no-terminal", "--keep-open=yes", "--volume=%d" % self.level,
			"--wid=%d" % self.screen.GetHandle(), "--input-ipc-server=" + self.address]
		if is_youtube(url):
			args += ["--ytdl=yes", "--ytdl-format=bv*[height<=480]+ba/b",
				"--script-opts=ytdl_hook-ytdl_path=" + os.path.join(folder, "yt-dlp.exe")]
		else:
			args.append("--ytdl=no")
		if start:
			args.append("--start=%d" % start)
		if paused:
			args.append("--pause")
		try:
			self.proc = subprocess.Popen(args + ["--", url], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
				env=dict(os.environ, PATH=folder + os.pathsep + os.environ.get("PATH", "")))
		except OSError as e:
			ui.message(_("Cannot start the player: %s") % e)

	def command(self, *args):
		if not self.proc or self.proc.poll() is not None:
			return None
		try:
			if not self.pipe:
				self.pipe = open(self.address, "r+b", buffering=0)
				self.command("disable_event", "all")
			self.number += 1
			self.pipe.write((json.dumps({"command": list(args), "request_id": self.number}) + "\n").encode("utf-8"))
			while True:
				line = self.pipe.readline()
				if not line:
					return None
				answer = json.loads(line.decode("utf-8", "replace"))
				if answer.get("request_id") == self.number:
					return answer
		except (OSError, ValueError):
			return None

	def value(self, prop):
		answer = self.command("get_property", prop)
		return answer.get("data") if answer else None

	def position(self):
		return self.value("time-pos")

	def pause(self, on):
		self.command("set_property", "pause", on)

	def seek(self, seconds):
		self.command("seek", seconds, "absolute")

	def volume(self, change):
		self.level = min(100, max(0, self.level + change))
		self.command("set_property", "volume", self.level)

	def stop(self):
		self.command("quit")
		if self.pipe:
			try:
				self.pipe.close()
			except OSError:
				pass
			self.pipe = None
		if self.proc:
			try:
				self.proc.wait(2)
			except subprocess.TimeoutExpired:
				self.proc.kill()
			self.proc = None


class ListenWindow(wx.Dialog):
	"""One listening room. It is also the current call, so NVDA+Alt+D leaves it."""
	rec = None
	connected_at = None

	def __init__(self, ctrl, room, secret):
		super().__init__(gui.mainFrame, title=_("Listen together: %s") % room,
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MINIMIZE_BOX)
		self.end_text = _("You left the listening room")
		self.ctrl, self.room, self.secret = ctrl, room, secret
		self.found, self.ticket, self.sent_at = [], 0, 0
		self.shows = []                     # the podcast results, to go back to
		self.queue, self.playing = [], -1   # the episodes of the podcast being played
		name = ctrl.engine.d["acct"].get("name") or ctrl.engine.me
		self.call = voice.Call(secret, name, self.onEvent, max_people=MAX_PEOPLE)
		self.call.muted = True      # the microphone starts off
		self.call.mic_optional = True
		self.sync = Sync(self.call.me.hex())
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			s.Add(wx.StaticText(self, label=label), 0, wx.ALL, 3)
			made = control()
			s.Add(made, grow, wx.EXPAND | wx.ALL, 3)
			return made

		def buttons(items):
			row = wx.WrapSizer(wx.HORIZONTAL)
			made = []
			for label, action in items:
				b = wx.Button(self, label=label)
				b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
				row.Add(b, 0, wx.ALL, 3)
				made.append(b)
			s.Add(row, 0, wx.EXPAND)
			return made

		self.status = add(_("Room &status:"), lambda: wx.TextCtrl(self, size=(560, 70), style=wx.TE_MULTILINE | wx.TE_READONLY))
		self.source = add(_("Search &in:"), lambda: wx.Choice(self, choices=["YouTube", _("Podcasts")]))
		self.source.SetSelection(0)
		self.query = add(_("&Name to search, or a video or audio link (press Enter):"), lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
		self.list = add(_("&Results (Enter to play for everyone):"), lambda: wx.ListBox(self, size=(560, 120)), 1)
		self.openBtn, self.prevBtn, self.nextBtn, self.backBtn = buttons((
			(_("&Open podcast"), self.choose), (_("Previous episode (&H)"), lambda: self.step(-1)),
			(_("Ne&xt episode"), lambda: self.step(1)), (_("Back to pod&casts"), self.back)))
		for b in (self.openBtn, self.prevBtn, self.nextBtn, self.backBtn):
			b.Disable()
		self.micBtn = buttons(((_("Turn my &microphone on"), self.mute), (_("&Play or pause"), self.toggle),
			(_("&Back 30 seconds"), lambda: self.skip(-30)), (_("&Forward 30 seconds"), lambda: self.skip(30)),
			(_("Volume &up"), lambda: self.volume(10)), (_("Volume &down"), lambda: self.volume(-10)),
			(_("&Add a friend"), self.invite), (_("&Leave room"), calls.end)) + (
			((_("Dele&te this room"), self.delete_room),) if self.is_host() else ()))[0]
		self.muteBtn = self.micBtn
		screen = wx.StaticText(self, label="", size=(560, 200), style=wx.CLIP_CHILDREN)
		screen.SetBackgroundColour(wx.BLACK)
		s.Add(screen, 1, wx.EXPAND | wx.ALL, 3)
		self.media = Media(screen)
		self.SetSizerAndFit(s)
		self.CentreOnScreen()
		self.query.Bind(wx.EVT_TEXT_ENTER, lambda ev: self.search())
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda ev: self.choose())
		self.list.Bind(wx.EVT_LISTBOX, lambda ev: self.update_buttons())
		self.list.Bind(wx.EVT_KEY_DOWN, lambda ev: self.choose() if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) else ev.Skip())
		self.Bind(wx.EVT_CLOSE, lambda ev: calls.end())
		self.Bind(wx.EVT_CHAR_HOOK, lambda ev: calls.end() if ev.GetKeyCode() == wx.WXK_ESCAPE else ev.Skip())
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda ev: self.tick(), self.timer)

	def is_host(self):
		room = rooms.mine(self.ctrl).get(self.secret)
		return bool(room) and room["h"] == self.ctrl.engine.me

	def delete_room(self):
		delete(self.ctrl, self.secret, self.room)

	# ---- used by calls.end()
	def close_camera(self):
		self.media.stop()

	def save_recording(self):
		pass

	# ---- finding something to play
	def search(self):
		text = self.query.GetValue().strip()
		if not text:
			return
		if safe_url(text):
			if is_youtube(text) and "list=" in text and "watch" not in text:
				return self.load_results(lambda: youtube.look_up(text))
			self.queue, self.playing = [], -1
			self.update_buttons()
			return self.start(text, text)
		if self.source.GetSelection() == 0:
			self.load_results(lambda: youtube.look_up(text))
		else:
			self.load_results(lambda: [("show", n, u) for n, u in catalog.podcasts("All", "All", text)])

	def load_results(self, job):
		self.ticket += 1
		ticket = self.ticket
		ui.message(_("Searching"))

		def work():
			try:
				found, error = job(), ""
			except Exception as e:
				found, error = [], str(e)
			wx.CallAfter(show, found, error)

		def show(found, error):
			if not self or ticket != self.ticket:
				return
			self.show_results(found)
			ui.message(error or _("%d found") % len(found))
		threading.Thread(target=work, daemon=True).start()

	def show_results(self, found, selection=0):
		self.found = found
		if found and found[0][0] == "show":
			self.shows = found
		self.list.Set([x[1] for x in found])
		if found:
			self.list.SetSelection(selection)
			self.list.SetFocus()
		self.update_buttons()

	def update_buttons(self):
		i = self.list.GetSelection()
		kind = self.found[i][0] if 0 <= i < len(self.found) else None
		labels = {"show": _("&Open podcast"), "episode": _("Play &episode"), "video": _("Play &video"), "list": _("Open pla&ylist")}
		if kind:
			self.openBtn.SetLabel(labels.get(kind, _("&Open podcast")))
		self.openBtn.Enable(bool(kind))
		self.prevBtn.Enable(self.playing > 0)
		self.nextBtn.Enable(0 <= self.playing < len(self.queue) - 1)
		self.backBtn.Enable(kind == "episode" and bool(self.shows))
		self.Layout()

	def back(self):
		self.ticket += 1
		self.show_results(self.shows)

	def step(self, change):
		"""Plays the episode before or after the one playing, in the order of the list."""
		i = self.playing + change
		if not 0 <= i < len(self.queue):
			return
		self.playing = i
		title, url = self.queue[i][1:3]
		if self.found == self.queue:
			self.list.SetSelection(i)
		self.start(url, title)
		self.update_buttons()

	def choose(self):
		i = self.list.GetSelection()
		if not 0 <= i < len(self.found):
			return
		kind, title, url = self.found[i][:3]
		if kind == "show":
			self.load_results(lambda: [("episode", n, u) for n, u in catalog.episodes(url)])
		elif kind == "list":
			self.load_results(lambda: youtube.look_up(url))
		else:
			if kind == "episode":
				self.queue, self.playing = self.found, i
			else:
				self.queue, self.playing = [], -1
			self.start(url, title)
			self.update_buttons()

	# ---- playing, for everyone
	def start(self, url, title):
		if not safe_url(url):
			return ui.message(_("This link cannot be played"))
		self.sync.change("load", url=url, title=title, pos=0.0, paused=False)
		self.media.load(url)
		ui.message(_("Loading %s for everyone") % title)
		self.send()

	def toggle(self):
		if not self.sync.url:
			return ui.message(_("Choose something to play first"))
		paused = not self.sync.paused
		where = self.media.position()
		self.sync.change("pause" if paused else "play", paused=paused, pos=self.sync.pos if where is None else where)
		self.media.pause(paused)
		speak(_("Paused for everyone") if paused else _("Playing for everyone"))
		self.send()

	def skip(self, seconds):
		where = self.media.position()
		if where is None:
			return ui.message(_("Cannot skip now"))
		self.sync.change("seek", pos=max(0.0, where + seconds))
		self.media.seek(self.sync.pos)
		self.send()

	def volume(self, change):
		"""Only on this computer."""
		self.media.volume(change)
		ui.message(_("Volume %d percent") % self.media.level)

	def send(self):
		self.sent_at = time.time()
		message = self.sync.message(self.media.position() is not None)
		threading.Thread(target=self.call.send_text, args=(message, voice.SYNC), daemon=True).start()

	def tick(self):
		now = time.time()
		if self.sync.url and self.sync.o == self.sync.me:
			where = self.media.position()
			if where is not None:
				self.sync.pos = where
			if now - self.sent_at >= HEARTBEAT:
				self.send()
		elif self.sync.leader_gone(now):
			where = self.media.position()
			self.sync.change("", pos=self.sync.pos if where is None else where)
			self.send()
		names = self.call.names()
		text = _("In the room with you: %s") % ", ".join(names) if names else _("Waiting for friends.")
		if self.sync.url:
			text += "\n" + (_("Paused: %s") if self.sync.paused else _("Playing: %s")) % self.sync.title
		if not self.call.mic:
			text += "\n" + _("No microphone was found. You can listen, but not talk.")
		if text != self.status.GetValue() and not self.status.HasFocus():
			self.status.SetValue(text)

	def follow(self, who, text):
		before = self.sync.url
		result = self.sync.receive(text, time.time())
		if not result:
			return
		message, new = result
		if self.sync.url != before:
			self.queue, self.playing = [], -1
			self.update_buttons()
			self.media.load(self.sync.url, self.sync.pos, self.sync.paused)
			speak(_("%s is playing %s") % (who, self.sync.title))
			return
		if new:
			said = {"pause": _("%s paused"), "play": _("%s resumed"), "seek": _("%s skipped")}.get(self.sync.action)
			if said:
				speak(said % who)
		self.media.pause(self.sync.paused)
		where = self.media.position()
		if where is not None and (message.get("r") or new and self.sync.action == "seek"):
			target = self.sync.pos + (0 if self.sync.paused else 0.5)
			if abs(where - target) > (1 if new else DRIFT):
				self.media.seek(target)

	# ---- voice
	def mute(self):
		if not self.call.mic:
			return speak(_("No microphone was found"))
		self.call.muted = not self.call.muted
		sounds.play("walkie_off" if self.call.muted else "walkie_on")
		self.call.send_text(calls.MIC_OFF if self.call.muted else calls.MIC_ON, voice.NOTE)
		self.micBtn.SetLabel(_("Turn my &microphone on") if self.call.muted else _("Turn my &microphone off"))
		speak(_("Microphone off") if self.call.muted else _("Microphone on"))

	def invite(self):
		from .ui import pick_chat
		chat = pick_chat(self.ctrl.engine, _("Invite to listen together"))
		if not chat or not self:
			return
		error = self.ctrl.engine.send_text(chat, _('Listen together with me in "%s". Listen code: L%s') % (self.room, self.secret))
		speak(error or _("Invitation sent"))

	def onEvent(self, kind, value):
		"""Called from network threads."""
		def show():
			if not self:
				return
			if kind == "sync":
				self.follow(*value)
			elif kind == "note":
				who, text = value
				if text == calls.CLOSED:
					self.end_text = _("%s deleted this room") % who
					return calls.end()
				if text in (calls.MIC_ON, calls.MIC_OFF):
					sounds.play("walkie_on" if text == calls.MIC_ON else "walkie_off")
				speak("%s %s" % (who, text))
			elif kind == "joined":
				sounds.play("online")
				speak(_("%s joined the room") % value)
				if self.sync.url and self.sync.o == self.sync.me:
					self.send()
			elif kind == "left":
				sounds.play("offline")
				speak(_("%s left the room") % value)
			elif kind == "error":
				log.error("chatZone: listen together sound: %s" % value)
		wx.CallAfter(show)


def enter(ctrl, room, secret):
	if calls._window:
		speak(_("You are already in a call or a room. Leave it first."))
		calls._window.Raise()
		return
	window = ListenWindow(ctrl, room, secret)
	try:
		window.call.start()
	except Exception as e:
		log.error("chatZone: listen together could not start", exc_info=True)
		window.call.stop()
		window.Destroy()
		sounds.play("error")
		speak(str(e))
		return
	calls._window = window
	gui.mainFrame.prePopup()
	window.Show()
	window.Raise()
	gui.mainFrame.postPopup()
	window.timer.Start(1000)
	window.query.SetFocus()
	speak(_("You are in the listening room. Your microphone is off."))


def delete(ctrl, secret, name):
	"""Removes a room we created. People inside it are sent out."""
	if not confirm(_('Delete the room "%s" for everyone?') % name, _("Delete room")):
		return False
	window = calls._window
	if window and getattr(window, "secret", None) == secret:
		window.call.send_text(calls.CLOSED, voice.NOTE)
		window.end_text = _("Room deleted")
		calls.end()
	rooms.delete(ctrl, secret, lambda error: speak(
		_("The room will be removed from the list when the internet is back.") if error else _("The room is removed from the list.")))
	return True


class Panel(wx.Panel):
	"""The Listen together tab: the public rooms, and creating one."""

	def __init__(self, parent, ctrl):
		super().__init__(parent)
		self.ctrl, self.rooms = ctrl, []
		s = wx.BoxSizer(wx.VERTICAL)
		s.Add(wx.StaticText(self, label=_("Rooms are public: anyone using chatZone can join them and hear you. Use headphones.")), 0, wx.ALL, 6)
		s.Add(wx.StaticText(self, label=_("R&ooms (Enter to join):")), 0, wx.ALL, 4)
		self.list = wx.ListBox(self, size=(-1, 160))
		s.Add(self.list, 1, wx.EXPAND | wx.ALL, 4)
		row = wx.WrapSizer(wx.HORIZONTAL)

		def button(sizer, label, action):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev: action())
			sizer.Add(b, 0, wx.ALL, 4)
			return b

		button(row, _("&Join room"), self.join)
		button(row, _("Re&fresh rooms"), lambda: self.refresh(True))
		self.deleteBtn = button(row, _("Dele&te my room"), self.delete)
		self.deleteBtn.Disable()
		s.Add(row, 0, wx.EXPAND)
		s.Add(wx.StaticText(self, label=_("New room &name:")), 0, wx.ALL, 4)
		self.name = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
		s.Add(self.name, 0, wx.EXPAND | wx.ALL, 4)
		button(s, _("&Create room"), self.create)
		self.SetSizer(s)
		self.list.Bind(wx.EVT_LISTBOX, lambda ev: self.selected_changed())
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda ev: self.join())
		self.list.Bind(wx.EVT_KEY_DOWN, lambda ev: self.join() if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) else ev.Skip())
		self.name.Bind(wx.EVT_TEXT_ENTER, lambda ev: self.create())
		self.refresh(False)

	def refresh(self, aloud):
		if aloud:
			ui.message(_("Loading rooms"))

		def done(found, error):
			if not self:
				return
			if error:
				if aloud:
					ui.message(_("Could not load the rooms. Check your internet connection."))
				return
			self.show(found)
			if aloud:
				ui.message(_("%d rooms") % len(found))
		rooms.load(done)

	def show(self, found):
		chosen = self.selected()
		self.rooms = found
		self.list.Set([_("%s, host %s") % (name, host) for name, host, secret in found])
		if found:
			secrets = [r[2] for r in found]
			self.list.SetSelection(secrets.index(chosen[2]) if chosen and chosen[2] in secrets else 0)
		self.selected_changed()

	def selected(self):
		i = self.list.GetSelection()
		return self.rooms[i] if 0 <= i < len(self.rooms) else None

	def own(self, room):
		made = rooms.mine(self.ctrl).get(room[2]) if room else None
		return bool(made) and made["h"] == self.ctrl.engine.me

	def selected_changed(self):
		self.deleteBtn.Enable(self.own(self.selected()))

	def join(self):
		room = self.selected()
		if not room:
			return ui.message(_("Select a room first"))
		self.open(room[0], room[2])

	def create(self):
		name = self.name.GetValue().strip()[:60].replace('"', "'")
		if not name:
			return ui.message(_("Type a room name"))
		if calls._window:
			return ui.message(_("You are already in a call or a room. Leave it first."))
		secret = rooms.create(self.ctrl, name, lambda error: speak(
			_("The room is not in the public list yet. It will be added when the internet is back.") if error else _("Everyone can now see your room.")))
		self.open(name, secret)

	def delete(self):
		room = self.selected()
		if self.own(room) and delete(self.ctrl, room[2], room[0]):
			self.show([r for r in self.rooms if r[2] != room[2]])
			self.list.SetFocus()

	def open(self, room, secret):
		# The tools window is modal, so close it before the room opens.
		dialog = wx.GetTopLevelParent(self)
		ctrl = self.ctrl
		dialog.EndModal(wx.ID_CANCEL)
		wx.CallLater(300, enter, ctrl, room, secret)
