# -*- coding: UTF-8 -*-
"""The Map and Learning tabs."""
import datetime
import json
import os
import threading

import addonHandler
import ui
import wx

addonHandler.initTranslation()


class Panel(wx.Panel):
	def __init__(self, parent, services):
		super().__init__(parent)
		self.services, self.ticket = services, 0
		s = wx.BoxSizer(wx.VERTICAL)

		def add(label, control, grow=0):
			text = wx.StaticText(self, label=label)
			c = control()
			s.Add(text, 0, wx.ALL, 3)
			s.Add(c, grow, wx.EXPAND | wx.ALL, 3)
			return c
		self.choice = add(_("Ser&vice:"), lambda: wx.Choice(self, choices=[x[0] for x in services]))
		self.hint = wx.StaticText(self, label="")
		s.Add(self.hint, 0, wx.ALL, 3)
		self.query = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
		s.Add(self.query, 0, wx.EXPAND | wx.ALL, 3)
		button = wx.Button(self, label=_("&Show"))
		s.Add(button, 0, wx.ALL, 3)
		self.result = add(_("&Result:"), lambda: wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY), 1)
		row = wx.BoxSizer(wx.HORIZONTAL)
		for label, action in ((_("C&opy result"), self.copy), (_("Sa&ve result"), self.save)):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda ev, action=action: action())
			row.Add(b, 0, wx.ALL, 3)
		s.Add(row)
		self.SetSizer(s)
		self.choice.SetSelection(0)
		self.choice.Bind(wx.EVT_CHOICE, self.change)
		button.Bind(wx.EVT_BUTTON, self.show)
		self.query.Bind(wx.EVT_TEXT_ENTER, self.show)
		self.change()

	def copy(self):
		text = self.result.GetValue()
		if text and wx.TheClipboard.Open():
			wx.TheClipboard.SetData(wx.TextDataObject(text))
			wx.TheClipboard.Close()
			ui.message(_("Copied"))
		else:
			ui.message(_("Nothing was copied"))

	def save(self):
		text = self.result.GetValue()
		if not text:
			return ui.message(_("Nothing to save"))
		folder = os.path.join(os.path.expanduser("~"), "Downloads", "chatZone")
		name = "%s %s.txt" % (self.services[self.choice.GetSelection()][0].split(",")[0], datetime.datetime.now().strftime("%Y-%m-%d %H%M%S"))
		try:
			os.makedirs(folder, exist_ok=True)
			with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
				f.write(text)
		except OSError as e:
			return ui.message(_("Could not save: %s") % e)
		ui.message(_("Saved in Downloads, chatZone"))

	def change(self, ev=None):
		hint = self.services[self.choice.GetSelection()][1]
		self.hint.SetLabel(hint + ":" if hint else _("Nothing to type. Press Show."))
		self.query.SetName(hint)
		self.query.Enable(bool(hint))
		self.query.SetValue("")
		self.result.SetValue("")
		self.ticket += 1

	def show(self, ev=None):
		name, hint, job = self.services[self.choice.GetSelection()]
		text = self.query.GetValue().strip()
		if hint and not text:
			return ui.message(_("Type this first: %s") % hint)
		self.ticket += 1
		ticket = self.ticket
		ui.message(_("Loading"))

		def done(answer):
			if self and ticket == self.ticket:
				self.result.SetValue(answer)
				self.result.SetFocus()

		def work():
			try:
				answer = job(text)
			except Exception as e:
				answer = "Could not get this. %s" % e
			wx.CallAfter(done, answer)
		threading.Thread(target=work, daemon=True).start()
