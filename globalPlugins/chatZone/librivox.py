# -*- coding: UTF-8 -*-
"""LibriVox Books: free audiobooks, chapter by chapter, continuing where you stopped."""
import json
import os
import threading
import urllib.parse

import addonHandler
import globalVars
import ui
import wx

from . import catalog, player

addonHandler.initTranslation()

LANGS = (("English", "English OR eng"), ("Tamil", "Tamil OR tam"), ("Hindi", "Hindi OR hin"), ("All languages", ""))


def books(language, search):
	"""[(title, identifier)]: LibriVox books as kept on the Internet Archive, most played first."""
	query = "collection:librivoxaudio"
	if language:
		query += " AND language:(%s)" % language
	words = " ".join("".join(c for c in w if c.isalnum() or ord(c) > 127) for w in search.split()).strip()
	if words:
		query += " AND (%s)" % words
	q = {"q": query, "fl[]": ["identifier", "title"], "rows": 80, "sort[]": "downloads desc", "output": "json"}
	data = json.loads(catalog._get("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(q, doseq=True)).decode("utf-8"))
	return [(str(d.get("title") or d["identifier"]), d["identifier"]) for d in data["response"]["docs"]]


class Panel(wx.Panel):
	def __init__(self, parent):
		super().__init__(parent)
		self.items, self.chapters, self.book, self.ticket = [], False, None, 0
		self.path = os.path.join(globalVars.appArgs.configPath, "chatzone_librivox.json")
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			s.Add(wx.StaticText(self, label=label), 0, wx.ALL, 3)
			c = control()
			s.Add(c, grow, wx.EXPAND | wx.ALL, 3)
			return c
		self.lang = add(_("&Language:"), lambda: wx.Choice(self, choices=[x[0] for x in LANGS]))
		self.lang.SetSelection(0)
		self.query = add(_("&Search:"), lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
		self.list = add(_("Books and &chapters:"), lambda: wx.ListBox(self), 1)
		row = wx.WrapSizer(wx.HORIZONTAL)
		for label, action in ((_("&Find"), self.find), (_("&Open or play"), self.open), (_("Co&ntinue listening"), self.resume),
				(_("&Back to books"), self.find), (_("&Download all chapters"), self.download)):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
			row.Add(b, 0, wx.ALL, 3)
		s.Add(row, 0, wx.EXPAND)
		self.SetSizer(s)
		self.query.Bind(wx.EVT_TEXT_ENTER, lambda ev: self.find())
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda ev: self.open())
		self.list.Bind(wx.EVT_KEY_DOWN, lambda ev: self.open() if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) else ev.Skip())
		self.find(quiet=True)

	def load(self, job, chapters, quiet=False, then=None):
		self.ticket += 1
		ticket = self.ticket
		if not quiet:
			ui.message(_("Loading"))

		def done(found, error):
			if not self or ticket != self.ticket:
				return
			self.items, self.chapters = found, chapters
			self.list.Set([x[0] for x in found])
			if found:
				self.list.SetSelection(0)
			if quiet:
				return
			ui.message(error or _("%d found") % len(found))
			self.list.SetFocus()
			if then and found:
				then()

		def work():
			try:
				found, error = job(), ""
			except Exception as e:
				found, error = [], str(e)
			wx.CallAfter(done, found, error)
		threading.Thread(target=work, daemon=True).start()

	def find(self, quiet=False):
		language, search = LANGS[self.lang.GetSelection()][1], self.query.GetValue()
		self.load(lambda: books(language, search), False, quiet)

	def open(self):
		i = self.list.GetSelection()
		if not 0 <= i < len(self.items):
			return
		if self.chapters:
			self.play(i)
		else:
			self.book = self.items[i]
			self.load(lambda: catalog.songs(self.book[1]), True)

	def play(self, i, start=0):
		later = [x[1] for x in self.items[i + 1:][:60]]
		stopped = player.play(self, self.items[i][0], self.items[i][1], False, later, start)
		address, seconds = stopped or (self.items[i][1], 0)
		# the book may have moved on to a later chapter by itself
		i = next((n for n, x in enumerate(self.items) if x[1] == address), i)
		self.list.SetSelection(i)
		with open(self.path, "w", encoding="utf-8") as f:
			json.dump({"book": self.book, "chapter": i, "seconds": max(0, seconds - 5)}, f)

	def resume(self):
		try:
			with open(self.path, encoding="utf-8") as f:
				last = json.load(f)
		except (OSError, ValueError):
			return ui.message(_("Nothing to continue yet"))
		self.book = tuple(last["book"])
		self.load(lambda: catalog.songs(self.book[1]), True,
			then=lambda: self.play(min(last["chapter"], len(self.items) - 1), last.get("seconds", 0)))

	def download(self):
		if not self.chapters or not self.items:
			return ui.message(_("Open a book first"))
		folder = os.path.join(os.path.expanduser("~"), "Documents", "chatZone", "Books", catalog.clean(self.book[0]))
		chosen = list(self.items)
		ui.message(_("Downloading to %s") % folder)

		def work():
			failed = 0
			for n, (title, url) in enumerate(chosen, 1):
				try:
					catalog.save(url, os.path.join(folder, "%03d %s" % (n, catalog.file_name(title, url))))
				except Exception:
					failed += 1
			wx.CallAfter(ui.message, _("Download finished. %d saved, %d failed.") % (len(chosen) - failed, failed))
		threading.Thread(target=work, daemon=True).start()
