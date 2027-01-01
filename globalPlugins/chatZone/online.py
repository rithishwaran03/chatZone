# -*- coding: UTF-8 -*-
"""Public information: news headlines, weather and Wikipedia. No account or key is needed."""
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET

from .catalog import _get

LANGS = [("Tamil", "ta"), ("English", "en"), ("Hindi", "hi"), ("Telugu", "te"), ("Malayalam", "ml")]
NEWS = {"Top stories": "", "India": "NATION", "World": "WORLD", "Business": "BUSINESS", "Technology": "TECHNOLOGY",
	"Entertainment": "ENTERTAINMENT", "Sports": "SPORTS", "Science": "SCIENCE", "Health": "HEALTH"}


def _json(url, q):
	return json.loads(_get(url + "?" + urllib.parse.urlencode(q)).decode("utf-8"))


def find(tab, lang="ta", category="Top stories", search=""):
	"""[(title, kind, value)] for the tab "News", "Weather" or "Wikipedia"."""
	search = search.strip()
	if tab == "News":
		from . import news
		return [(t, "article", link + "\n" + summary) for t, link, summary in news.headlines(lang, category, search)]
	if tab == "":
		url = "https://news.google.com/rss"
		q = {"hl": lang, "gl": "IN", "ceid": "IN:" + lang}
		if search:
			url, q["q"] = url + "/search", search
		elif NEWS.get(category):
			url += "/headlines/section/topic/" + NEWS[category]
		items = ET.fromstring(_get(url + "?" + urllib.parse.urlencode(q))).iter("item")
		return [(i.findtext("title", ""), "text", "%s\n\n%s\n%s\n\n%s" % (i.findtext("title", ""),
			i.findtext("source", ""), i.findtext("pubDate", ""), i.findtext("link", ""))) for i in items][:50]
	if not search:
		raise ValueError("Type a town name first." if tab == "Weather" else "Type what you want to read about.")
	if tab == "Weather":
		places = _json("https://geocoding-api.open-meteo.com/v1/search", {"name": search, "count": 5}).get("results", [])
		return [(", ".join(x for x in (p["name"], p.get("admin1"), p.get("country")) if x), "weather",
			"%s,%s" % (p["latitude"], p["longitude"])) for p in places]
	data = _json("https://%s.wikipedia.org/w/api.php" % lang,
		{"action": "query", "list": "search", "srsearch": search, "srlimit": 20, "format": "json"})
	return [(r["title"], "wiki", lang + "|" + r["title"]) for r in data["query"]["search"]]


def read(kind, value):
	"""The full text for one result."""
	if kind == "article":
		from . import news
		return news.article(*value.split("\n", 1))
	if kind == "weather":
		lat, lon = value.split(",")
		d = _json("https://api.open-meteo.com/v1/forecast", {"latitude": lat, "longitude": lon, "timezone": "auto",
			"current": "temperature_2m,relative_humidity_2m,wind_speed_10m",
			"daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
		now, day = d["current"], d["daily"]
		lines = ["Now: %s °C, humidity %s%%, wind %s km/h" % (now["temperature_2m"], now["relative_humidity_2m"], now["wind_speed_10m"])]
		for row in zip(day["time"], day["temperature_2m_max"], day["temperature_2m_min"], day["precipitation_probability_max"]):
			lines.append("%s: high %s, low %s, chance of rain %s%%" % row)
		return "\n".join(lines + ["Weather data: Open-Meteo.com"])
	if kind == "wiki":
		lang, title = value.split("|", 1)
		d = _json("https://%s.wikipedia.org/w/api.php" % lang,
			{"action": "query", "prop": "extracts", "explaintext": 1, "titles": title, "format": "json"})
		text = next(iter(d["query"]["pages"].values())).get("extract", "")
		return re.sub(r"\n{3,}", "\n\n", text) + "\n\nFrom Wikipedia (CC BY-SA)"
	return value
