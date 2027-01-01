# -*- coding: UTF-8 -*-
"""Small helper that keeps the built-in service addresses out of plain sight. Developer: Rithishwaran."""
import base64

_K = "FM|Rithishwaran|v1"


def reveal(s):
	b = base64.b64decode(s)
	return bytes(c ^ ord(_K[i % len(_K)]) ^ ((i * 7 + 3) & 255) for i, c in enumerate(b)).decode("utf-8")
