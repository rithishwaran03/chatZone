# -*- coding: UTF-8 -*-
"""News, Weather and Wikipedia tabs. Text opens in a read only box inside NVDA."""
import threading

import addonHandler
import ui
import wx

from . import online

addonHandler.initTranslation()


def show_text(parent, title, text):
	d = wx.Dialog(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
	s = wx.BoxSizer(wx.VERTICAL)
	box = wx.TextCtrl(d, value=text, size=(600, 380), style=wx.TE_MULTILINE | wx.TE_READONLY)
	s.Add(box, 1, wx.EXPAND | wx.ALL, 8)
	s.Add(wx.Button(d, wx.ID_CANCEL, _("C&lose")), 0, wx.ALIGN_RIGHT | wx.ALL, 8)
	d.SetSizerAndFit(s)
	box.SetFocus()
	d.ShowModal()
	d.Destroy()


class Panel(wx.Panel):
	def __init__(self, parent, tab):
		super().__init__(parent)
		self.tab, self.items = tab, []
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			text = wx.StaticText(self, label=label)
			created = control()
			s.Add(text, 0, wx.ALL, 3)
			s.Add(created, grow, wx.EXPAND | wx.ALL, 3)
			if tab == "Weather" and created.__class__ is wx.Choice:
				text.Hide()
				created.Hide()
			return created
		self.lang = add(_("&Language:"), lambda: wx.Choice(self, choices=[n for n, c in online.LANGS]))
		self.lang.SetSelection(0)
		if tab == "News":
			self.cat = add(_("Ca&tegory:"), lambda: wx.Choice(self, choices=list(online.NEWS)))
			self.cat.SetSelection(0)
		self.query = add(_("Town name (&search):") if tab == "Weather" else _("&Search:"), lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
		button = wx.Button(self, label=_("&Find"))
		s.Add(button, 0, wx.ALL, 3)
		self.list = add(_("&Results (Enter to read):"), lambda: wx.ListBox(self), 1)
		read = wx.Button(self, label=_("&Read"))
		s.Add(read, 0, wx.ALL, 3)
		self.SetSizer(s)
		button.Bind(wx.EVT_BUTTON, self.find)
		self.query.Bind(wx.EVT_TEXT_ENTER, self.find)
		read.Bind(wx.EVT_BUTTON, self.read)
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, self.read)
		self.list.Bind(wx.EVT_KEY_DOWN, lambda ev: self.read() if ev.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) else ev.Skip())

	def run(self, job, done):
		ui.message(_("Loading"))

		def work():
			try:
				result = job()
			except Exception as e:
				wx.CallAfter(ui.message, str(e))
			else:
				wx.CallAfter(lambda: self and done(result))
		threading.Thread(target=work, daemon=True).start()

	def find(self, ev=None):
		code = online.LANGS[self.lang.GetSelection()][1]
		cat = self.cat.GetStringSelection() if self.tab == "News" else ""
		q = self.query.GetValue()

		def done(found):
			self.items = found
			self.list.Set([x[0] for x in found])
			if found:
				self.list.SetSelection(0)
				self.list.SetFocus()
			ui.message(_("%d found") % len(found))
		self.run(lambda: online.find(self.tab, code, cat, q), done)

	def read(self, ev=None):
		i = self.list.GetSelection()
		if 0 <= i < len(self.items):
			title, kind, value = self.items[i]
			self.run(lambda: online.read(kind, value), lambda text: show_text(self, title, text))
