# -*- coding: UTF-8 -*-
"""TV and Podcast tabs. Playing happens inside the add-on."""
import json
import os
import threading

import addonHandler
import globalVars
import ui
import wx

from . import catalog, onlinetabs, player, public, tools, youtube, librivox, together

addonHandler.initTranslation()

class Panel(wx.Panel):
	def __init__(self, parent, kind):
		super().__init__(parent)
		self.kind, self.items, self.ticket = kind, [], 0
		self.path = os.path.join(globalVars.appArgs.configPath, "chatzone_media.json")
		tv = kind not in ("show", "story", "music")
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			if label:
				s.Add(wx.StaticText(self, label=label), 0, wx.ALL, 3)
			created = control()
			s.Add(created, grow, wx.EXPAND | wx.ALL, 3)
			return created
		self.lang = add(_("&Language:"), lambda: wx.Choice(self, choices=[n for n, c in catalog.LANGS]))
		self.cat = add(_("Ca&tegory:"), lambda: wx.Choice(self, choices={"tv": catalog.TV_CATS, "radio": catalog.RADIO_TAGS, "show": list(catalog.PODCAST_CATS), "story": list(catalog.STORY_CATS), "music": catalog.MUSIC_CATS}[kind]))
		self.query = add(_("&Search:"), lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
		button = add("", lambda: wx.Button(self, label=_("&Find")))
		self.list = add(_("&Results (Enter to play or open):"), lambda: wx.ListBox(self), 1)
		self.lang.SetSelection(0)
		self.cat.SetSelection(0)
		self.SetSizer(s)
		row = wx.BoxSizer(wx.HORIZONTAL)

		def action(label, handler):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, handler)
			row.Add(b, 0, wx.ALL, 3)
			return b
		action(_("&Play") if tv else _("&Play or open"), self.open)
		self.extra = []
		if not tv:
			self.extra = [action(_("Do&wnload episode"), lambda ev: self.download(False)),
				action(_("Download &all episodes"), lambda ev: self.download(True))]
		for b in self.extra:
			b.Disable()
		action(_("Add or remove fa&vourite"), self.favourite)
		if kind == "music":
			action(_("Add or remove from playl&ist"), self.playlist)
			action(_("&My playlist"), lambda ev: self.load(lambda: [tuple(x) for x in catalog.library(self.path)["list"]]))
		action(_("Favo&urites"), lambda ev: self.saved("fav"))
		action(_("S&hare with friends"), lambda ev: self.selected() and share(self, self.selected()))
		action(_("Co&ntinue listening") if kind == "story" else _("Rece&ntly played"), lambda ev: self.saved("recent"))
		if kind == "story":
			wx.CallAfter(self.find)  # show stories as soon as chatZone online opens
		s.Add(row)
		button.Bind(wx.EVT_BUTTON, self.find)
		self.query.Bind(wx.EVT_TEXT_ENTER, self.find)
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, self.open)
		self.list.Bind(wx.EVT_KEY_DOWN, self.key)

	def key(self, ev):
		if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.open()
		else:
			ev.Skip()

	def find(self, ev=None):
		lang, code = catalog.LANGS[self.lang.GetSelection()]
		cat, q = self.cat.GetStringSelection(), self.query.GetValue()
		if self.kind == "tv":
			self.load(lambda: [("tv", n, u) for n, u in catalog.channels(code, cat, q)])
		elif self.kind == "radio":
			self.load(lambda: [("radio", n, u) for n, u in catalog.radio(lang, cat, q)])
		elif self.kind == "music":
			self.load(lambda: [("album", n, "https://archive.org/details/" + u) for n, u in catalog.music(lang, cat, q)])
		elif self.kind == "story":
			self.load(lambda: [("story", n, u) for n, u in catalog.stories(lang, cat, q)])
		else:
			self.load(lambda: [("show", n, u) for n, u in catalog.podcasts(lang, cat, q)])

	def marks(self):
		try:
			with open(self.path + ".positions", encoding="utf-8") as f:
				return json.load(f)
		except (OSError, ValueError):
			return {}

	def saved(self, key):
		mine = {"show": ("episode", "show"), "story": ("chapter", "story"), "music": ("song", "album")}.get(self.kind, (self.kind,))
		self.load(lambda: [tuple(x) for x in catalog.library(self.path)[key] if x[0] in mine])

	def selected(self):
		i = self.list.GetSelection()
		return self.items[i] if 0 <= i < len(self.items) else None

	def playlist(self, ev=None):
		item = self.selected()
		if item and item[0] == "song":
			ui.message(_("Added to playlist") if catalog.remember(self.path, "list", item) else _("Removed from playlist"))

	def favourite(self, ev=None):
		item = self.selected()
		if item:
			ui.message(_("Added to favourites") if catalog.remember(self.path, "fav", item) else _("Removed from favourites"))

	def open(self, ev=None):
		item = self.selected()
		if not item:
			return
		kind, name, url = item
		if kind == "show":
			self.podcast = name
			self.load(lambda: [("episode", n, u) for n, u in catalog.episodes(url)])
		elif kind == "album":
			self.podcast = name
			self.load(lambda: [("song", n, u) for n, u in catalog.songs(url.rsplit("/details/", 1)[-1])])
		elif kind == "story":
			self.podcast = name
			self.load(lambda: [("chapter", n, u) for n, u in catalog.chapters(url)])
		else:
			catalog.remember(self.path, "recent", item)
			video = kind == "tv" or url.split("?")[0].lower().endswith((".mp4", ".m4v", ".mov"))
			# a story goes on to its next parts by itself
			later = [x[2] for x in self.items[self.list.GetSelection() + 1:][:30]] if kind in ("chapter", "song") else []
			if kind != "chapter":
				player.play(self, name, url, video, later)
				return
			marks = self.marks()
			stopped = player.play(self, name, url, video, later, marks.get(url, 0))
			if stopped:
				address, seconds = stopped
				marks[address] = max(0, seconds - 5)
				with open(self.path + ".positions", "w", encoding="utf-8") as f:
					json.dump(marks, f)
				# the story may have moved on to a later part by itself
				for part in self.items:
					if part[2] == address:
						catalog.remember(self.path, "recent", part)

	def load(self, fetch):
		self.ticket += 1
		ticket = self.ticket
		ui.message(_("Loading"))

		def work():
			try:
				found, error = fetch(), ""
			except Exception as e:
				found, error = [], str(e)
			wx.CallAfter(show, found, error)

		def show(found, error):
			if not self or ticket != self.ticket:
				return
			self.items = found
			for b in self.extra:
				b.Enable(bool(found) and found[0][0] in ("episode", "chapter", "song"))
			self.list.Set([x[1] for x in found])
			if found:
				self.list.SetSelection(0)
				self.list.SetFocus()
			ui.message(error or _("%d found") % len(found))
		threading.Thread(target=work, daemon=True).start()


	def download(self, everything):
		i = self.list.GetSelection()
		chosen = [(n, u) for k, n, u in (self.items if everything else self.items[i:i + 1] if i != wx.NOT_FOUND else []) if k in ("episode", "chapter", "song")]
		if not chosen or everything and wx.MessageBox(_("Download %d episodes?") % len(chosen), _("Download"), wx.YES_NO, self) != wx.YES:
			return
		folder = os.path.join(os.path.expanduser("~"), "Downloads", "chatZone", catalog.clean(getattr(self, "podcast", "podcast")))
		ui.message(_("Downloading to %s") % folder)

		def work():
			failed = 0
			for n, (title, url) in enumerate(chosen, 1):
				path = os.path.join(folder, catalog.file_name(title, url))
				try:
					catalog.save(url, path)
				except Exception:
					failed += 1
				if len(chosen) > 1 and n % 5 == 0:
					wx.CallAfter(ui.message, _("%d of %d done") % (n, len(chosen)))
			wx.CallAfter(ui.message, _("Download finished. %d saved, %d failed.") % (len(chosen) - failed, failed))
		threading.Thread(target=work, daemon=True).start()


CTRL = None


def share(window, item):
	chats = CTRL.engine.chat_list("all")
	if not chats:
		return ui.message(_("You have no chats yet"))
	d = wx.SingleChoiceDialog(window, _("Send to:"), _("Share with friends"), [CTRL.engine.chat_title(c) for c in chats])
	if d.ShowModal() == wx.ID_OK:
		error = CTRL.engine.send_text(chats[d.GetSelection()], tools.share_text(*item[:3]))
		ui.message(error or _("Shared"))
	d.Destroy()


def show(parent, ctrl, start=None, listen=False):
	global CTRL
	CTRL = ctrl
	d = wx.Dialog(parent, title=_("chatZone Thunder"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
	book = wx.Notebook(d, size=(620, 460))
	book.AddPage(Panel(book, "tv"), _("TV"))
	book.AddPage(Panel(book, "radio"), _("Live radio"))
	book.AddPage(Panel(book, "show"), _("Podcasts"))
	book.AddPage(Panel(book, "music"), _("Music"))
	for tab, label in (("News", _("News")), ("Weather", _("Weather")), ("Wikipedia", _("Wikipedia"))):
		book.AddPage(onlinetabs.Panel(book, tab), label)
	book.AddPage(youtube.Panel(book), "YouTube")
	book.AddPage(librivox.Panel(book), "LibriVox Books")
	for label, services in tools.TABS:
		book.AddPage(public.Panel(book, services), label)
	book.AddPage(together.Panel(book, ctrl), _("Listen together"))
	s = wx.BoxSizer(wx.VERTICAL)
	s.Add(book, 1, wx.EXPAND | wx.ALL, 8)
	s.Add(wx.Button(d, wx.ID_CANCEL, _("C&lose")), 0, wx.ALIGN_RIGHT | wx.ALL, 8)
	d.SetSizerAndFit(s)
	if listen:
		page = book.GetPageCount() - 1
		book.SetSelection(page)
		wx.CallAfter(book.GetPage(page).list.SetFocus)
	if start:
		# a friend shared this: open its tab and start it
		page = {"tv": 0, "radio": 1, "story": 2, "chapter": 2, "song": 3, "album": 3}.get(start[0], 2)
		book.SetSelection(page)
		panel = book.GetPage(page)
		panel.items = [start]
		panel.list.Set([start[1]])
		panel.list.SetSelection(0)
		wx.CallAfter(panel.open)
	d.ShowModal()
	d.Destroy()
