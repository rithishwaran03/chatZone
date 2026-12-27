# -*- coding: UTF-8 -*-
"""TV and Podcast tabs. Playing happens inside the add-on."""
import os
import threading

import addonHandler
import ui
import wx

from . import catalog, player

addonHandler.initTranslation()

class Panel(wx.Panel):
	def __init__(self, parent, tv):
		super().__init__(parent)
		self.tv, self.items, self.episodes, self.ticket = tv, [], False, 0
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			if label:
				s.Add(wx.StaticText(self, label=label), 0, wx.ALL, 3)
			created = control()
			s.Add(created, grow, wx.EXPAND | wx.ALL, 3)
			return created
		self.lang = add(_("&Language:"), lambda: wx.Choice(self, choices=[n for n, c in catalog.LANGS]))
		self.cat = add(_("Ca&tegory:"), lambda: wx.Choice(self, choices=catalog.TV_CATS if tv else list(catalog.PODCAST_CATS)))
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
		if self.tv:
			self.load(lambda: catalog.channels(code, cat, q), False)
		else:
			self.load(lambda: catalog.podcasts(lang, cat, q), False)

	def open(self, ev=None):
		i = self.list.GetSelection()
		if i == wx.NOT_FOUND or i >= len(self.items):
			return
		name, url = self.items[i]
		if self.tv or self.episodes:
			player.play(self, name, url)
		else:
			self.podcast = name
			self.load(lambda: catalog.episodes(url), True)

	def load(self, fetch, episodes):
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
			self.items, self.episodes = found, episodes
			for b in self.extra:
				b.Enable(episodes and bool(found))
			self.list.Set([n for n, u in found])
			if found:
				self.list.SetSelection(0)
				self.list.SetFocus()
			ui.message(error or _("%d found") % len(found))
		threading.Thread(target=work, daemon=True).start()


	def download(self, everything):
		i = self.list.GetSelection()
		chosen = list(self.items) if everything else self.items[i:i + 1] if i != wx.NOT_FOUND else []
		if not chosen or everything and wx.MessageBox(_("Download %d episodes?") % len(chosen), _("Download"), wx.YES_NO, self) != wx.YES:
			return
		folder = os.path.join(os.path.expanduser("~"), "Downloads", "chatZone", catalog.clean(self.podcast))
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


def show(parent):
	d = wx.Dialog(parent, title=_("chatZone TV and podcasts"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
	book = wx.Notebook(d, size=(620, 460))
	book.AddPage(Panel(book, True), _("TV"))
	book.AddPage(Panel(book, False), _("Podcasts"))
	s = wx.BoxSizer(wx.VERTICAL)
	s.Add(book, 1, wx.EXPAND | wx.ALL, 8)
	s.Add(wx.Button(d, wx.ID_CANCEL, _("C&lose")), 0, wx.ALIGN_RIGHT | wx.ALL, 8)
	d.SetSizerAndFit(s)
	d.ShowModal()
	d.Destroy()
