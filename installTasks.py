# -*- coding: UTF-8 -*-
"""chatZone used to be installed under the ID friendsMirror: remove that copy so only one runs."""
import addonHandler
from logHandler import log


def onInstall():
	try:
		for addon in addonHandler.getAvailableAddons():
			if addon.name == "friendsMirror" and not addon.isPendingRemove:
				addon.requestRemove()
	except Exception:
		log.error("chatZone: could not remove the old friendsMirror add-on", exc_info=True)
