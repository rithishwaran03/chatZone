# -*- coding: UTF-8 -*-
"""Plays TV, video and audio inside the add-on window using the bundled mpv engine."""
import json
import os
import subprocess
import tempfile

import addonHandler
import ui
import wx

addonHandler.initTranslation()

MPV = os.path.join(os.path.dirname(__file__), "bin", "mpv.exe")
LOG = os.path.join(tempfile.gettempdir(), "chatzone-mpv.log")


class PlayerDialog(wx.Dialog):
	def __init__(self, parent, name, url):
		super().__init__(parent, title=name, size=(720, 520), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
		self.proc = self.pipe = None
		self.waited, self.started, self.number = 0, False, 0
		self.screen = wx.Window(self)
		self.screen.SetBackgroundColour(wx.BLACK)
		s = wx.BoxSizer(wx.VERTICAL)
		s.Add(self.screen, 1, wx.EXPAND)
		row = wx.WrapSizer(wx.HORIZONTAL)
		for label, action in ((_("&Play or pause"), self.toggle), (_("Back 30 seconds (&B)"), lambda: self.skip(-30)),
				(_("&Forward 30 seconds"), lambda: self.skip(30)), (_("Volume &up"), lambda: self.volume(10)),
				(_("Volume &down"), lambda: self.volume(-10)), (_("&Mute"), self.mute)):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
			row.Add(b, 0, wx.ALL, 3)
		row.Add(wx.Button(self, wx.ID_CANCEL, _("C&lose")), 0, wx.ALL, 3)
		s.Add(row, 0, wx.EXPAND)
		self.SetSizer(s)
		self.Layout()
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self.check, self.timer)
		self.address = r"\\.\pipe\chatzone-mpv-%d" % os.getpid()
		try:
			self.proc = subprocess.Popen([MPV, "--no-config", "--no-terminal", "--force-window=yes", "--keep-open=yes",
				"--ytdl=no", "--wid=%d" % self.screen.GetHandle(), "--input-ipc-server=" + self.address,
				"--log-file=" + LOG, "--", url], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
			ui.message(_("Loading %s") % name)
			self.timer.Start(1000)
		except OSError as e:
			wx.CallAfter(ui.message, _("Cannot start the player: %s") % e)

	def command(self, *args):
		"""Send one command to mpv. Returns its answer, or None when the player is not there."""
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

	def check(self, ev):
		self.waited += 1
		if self.proc.poll() is not None:
			self.timer.Stop()
			ui.message(_("This could not be played. It may be offline."))
		elif (self.value("playback-time") or 0) > 0:
			self.timer.Stop()
			ui.message(_("Playing"))
		elif self.waited == 25:
			ui.message(_("Still loading. The channel may be offline."))

	def toggle(self):
		self.command("cycle", "pause")
		paused = self.value("pause")
		ui.message(_("Not ready") if paused is None else _("Paused") if paused else _("Playing"))

	def skip(self, seconds):
		answer = self.command("seek", seconds, "relative")
		if not answer or answer.get("error") != "success":
			ui.message(_("Cannot skip now"))

	def volume(self, change):
		self.command("add", "volume", change)
		level = self.value("volume")
		ui.message(_("Not ready") if level is None else _("Volume %d percent") % level)

	def mute(self):
		self.command("cycle", "mute")
		ui.message(_("Muted") if self.value("mute") else _("Sound on"))

	def close(self):
		self.timer.Stop()
		self.command("quit")
		if self.pipe:
			self.pipe.close()
			self.pipe = None
		if self.proc:
			try:
				self.proc.wait(2)
			except subprocess.TimeoutExpired:
				self.proc.kill()
			self.proc = None


def play(parent, name, url):
	d = PlayerDialog(parent, name, url)
	try:
		d.ShowModal()
	finally:
		d.close()
		d.Destroy()
