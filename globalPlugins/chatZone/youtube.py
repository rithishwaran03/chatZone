# -*- coding: UTF-8 -*-
"""YouTube inside the add-on: search, open channels and playlists, play and download (uses yt-dlp)."""
import json
import os
import subprocess
import threading

import addonHandler
import globalVars
import ui
import wx

from . import catalog, downloader, player

addonHandler.initTranslation()

FOLDER = os.path.join(os.path.dirname(__file__), "bin")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(args, timeout=None):
	env = dict(os.environ, PATH=FOLDER + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
	p = subprocess.run([os.path.join(FOLDER, "yt-dlp.exe"), "--encoding", "utf-8"] + args, capture_output=True,
		env=env, creationflags=FLAGS, timeout=timeout)
	if p.returncode:
		lines = p.stderr.decode("utf-8", "replace").strip().splitlines()
		raise OSError(lines[-1] if lines else "yt-dlp failed")
	return p.stdout.decode("utf-8", "replace")


def look_up(text):
	"""Words are searched; a link to a video, channel or playlist is opened. Returns [(kind, title, url)]."""
	text = text.strip()
	link = text.startswith(("https://", "http://"))
	data = json.loads(run(["--flat-playlist", "--playlist-end", "100", "-J", "--", text if link else "ytsearch40:" + text], 120))
	found = []
	for e in data.get("entries") or [data]:
		url = e.get("url") if "entries" in data else e.get("webpage_url")
		if not url:
			continue
		kind = "list" if "list=" in url and "watch" not in url or e.get("_type") == "playlist" else "video"
		title = e.get("title") or url
		who = e.get("channel") or e.get("uploader")
		if who:
			title += ", " + who
		found.append((kind, title, url, e.get("channel_url") or ""))
	return found


class Panel(wx.Panel):
	def __init__(self, parent):
		super().__init__(parent)
		self.items = []
		self.path = os.path.join(globalVars.appArgs.configPath, "chatzone_youtube.json")
		s = wx.BoxSizer(wx.VERTICAL)
		s.Add(wx.StaticText(self, label=_("&Search YouTube by name:")), 0, wx.ALL, 3)
		self.query = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
		s.Add(self.query, 0, wx.EXPAND | wx.ALL, 3)
		s.Add(wx.StaticText(self, label=_("&Results:")), 0, wx.ALL, 3)
		self.list = wx.ListBox(self)
		s.Add(self.list, 1, wx.EXPAND | wx.ALL, 3)
		row = wx.WrapSizer(wx.HORIZONTAL)
		for label, action in ((_("&Play or open"), self.open), (_("Open c&hannel"), self.channel),
				(_("&Download"), self.download_window),
				(_("Add or remove fa&vourite"), self.favourite), (_("S&hare with friends"), self.share), (_("Favo&urites"), lambda: self.saved("fav")),
				(_("Rece&ntly played"), lambda: self.saved("recent")), (_("&Update YouTube engine"), self.update)):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
			row.Add(b, 0, wx.ALL, 3)
		s.Add(row, 0, wx.EXPAND)
		self.SetSizer(s)
		self.query.Bind(wx.EVT_TEXT_ENTER, lambda ev: self.search(self.query.GetValue()))
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda ev: self.open())
		self.list.Bind(wx.EVT_KEY_DOWN, lambda ev: self.open() if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) else ev.Skip())

	def work(self, job, done, message):
		ui.message(message)

		def go():
			try:
				result = job()
			except Exception as e:
				wx.CallAfter(ui.message, _("Failed: %s") % e)
			else:
				wx.CallAfter(done, result)
		threading.Thread(target=go, daemon=True).start()

	def show(self, found):
		if not self:
			return
		self.items = found
		self.list.Set([x[1] for x in found])
		if found:
			self.list.SetSelection(0)
			self.list.SetFocus()
		ui.message(_("%d found") % len(found))

	def search(self, text):
		if text.strip():
			self.work(lambda: look_up(text), self.show, _("Searching"))

	def saved(self, key):
		self.show([tuple(x) for x in catalog.library(self.path)[key]])

	def selected(self):
		i = self.list.GetSelection()
		return self.items[i] if 0 <= i < len(self.items) else None

	def open(self):
		item = self.selected()
		if not item:
			return
		if item[0] == "list":
			return self.search(item[2])
		catalog.remember(self.path, "recent", item)
		later = [x[2] for x in self.items[self.list.GetSelection() + 1:][:30] if x[0] == "video"]
		player.play(self, item[1], item[2], True, later)

	def channel(self):
		item = self.selected()
		if item and item[3]:
			self.search(item[3].rstrip("/") + "/videos")
		else:
			ui.message(_("No channel for this result"))

	def share(self):
		from . import mediahub
		item = self.selected()
		if item and item[0] == "video":
			mediahub.share(self, ("yt", item[1], item[2]))

	def favourite(self):
		item = self.selected()
		if item:
			ui.message(_("Added to favourites") if catalog.remember(self.path, "fav", item) else _("Removed from favourites"))

	def download_window(self):
		"""Cut times and every download option, in one window."""
		if not self.selected() and not downloader.manager.busy and not downloader.manager.failed:
			return ui.message(_("Search and choose a video first"))
		d = wx.Dialog(self, title=_("Download"), style=wx.DEFAULT_DIALOG_STYLE)
		s = wx.BoxSizer(wx.VERTICAL)
		times = []
		for label in (_("Cut s&tart time,"), _("Cut &end time,")):
			line = wx.BoxSizer(wx.HORIZONTAL)
			boxes = []
			for part, count in ((_("minutes"), 601), (_("seconds"), 60)):
				line.Add(wx.StaticText(d, label="%s %s:" % (label, part)), 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 3)
				box = wx.Choice(d, choices=[str(n) for n in range(count)])
				box.SetSelection(0)
				line.Add(box, 0, wx.ALL, 3)
				boxes.append(box)
			s.Add(line, 0)
			times.append(boxes)
		self.start, self.end = times
		for label, action in ((_("Download &video"), lambda: self.download("video")), (_("Download &audio"), lambda: self.download("audio")),
				(_("Download a&ll in list"), lambda: self.download(None, True)), (_("Retr&y failed"), downloader.retry),
				(_("Cancel do&wnload"), downloader.manager.cancel), (_("Download &progress"), downloader.sayStatus),
				(_("Open download fol&der"), downloader.openFolder)):
			b = wx.Button(d, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
			s.Add(b, 0, wx.EXPAND | wx.ALL, 3)
		s.Add(wx.Button(d, wx.ID_CANCEL, _("C&lose")), 0, wx.ALL, 3)
		d.SetSizerAndFit(s)
		times[0][0].SetFocus()
		d.ShowModal()
		d.Destroy()

	def askKind(self):
		d = wx.MessageDialog(self, _("Download as video or audio?"), "chatZone", wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
		d.SetYesNoCancelLabels(_("&Video"), _("&Audio"), _("Cancel"))
		answer = d.ShowModal()
		d.Destroy()
		return {wx.ID_YES: "video", wx.ID_NO: "audio"}.get(answer)

	def download(self, kind, everything=False):
		chosen = self.items if everything else [x for x in [self.selected()] if x]
		videos = [x for x in chosen if x[0] == "video"]
		if not videos:
			return ui.message(_("Search and choose a video first"))
		first, last = (m.GetSelection() * 60 + sec.GetSelection() for m, sec in (self.start, self.end))
		if last and last <= first:
			return ui.message(_("The end time must be after the start time"))
		start, end = ("%d:%02d" % divmod(t, 60) if t else "" for t in (first, last))
		kind = kind or self.askKind()
		if not kind:
			return
		playlist = self.query.GetValue().strip() or "YouTube" if everything else ""
		if downloader.manager.download([(n, v[1], v[2]) for n, v in enumerate(videos, 1)], kind, playlist, start, end):
			ui.message(_("Download started"))

	def update(self):
		downloader.update()
