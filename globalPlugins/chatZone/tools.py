# -*- coding: UTF-8 -*-
"""Map and learning services (OpenStreetMap, OSRM and other free sources), and the message used to share media."""
import json
import math
import re
import urllib.parse
import urllib.request

SHARE = re.compile(r"chatZone media: (tv|radio|show|story|episode|chapter|yt|song|album)\|(https?://\S+)")


def share_text(kind, name, url):
	what = {"tv": "TV channel", "radio": "radio station", "story": "story", "chapter": "story", "yt": "video", "song": "song", "album": "song album"}.get(kind, "podcast")
	return "Check out this %s!\n%s\nchatZone media: %s|%s" % (what, name, kind, url.replace(" ", "%20"))


def shared(text):
	"""(kind, name, url) when a message shares something, else None."""
	m = SHARE.search(text or "")
	if not m:
		return None
	lines = text[:m.start()].strip().splitlines()
	return m.group(1), lines[-1] if len(lines) > 1 else "Shared media", m.group(2)


def get(url, data=None, **query):
	if query:
		url += "?" + urllib.parse.urlencode(query)
	req = urllib.request.Request(url, data=data, headers={"User-Agent": "chatZone/1.0"})
	with urllib.request.urlopen(req, timeout=40) as r:
		return json.loads(r.read().decode("utf-8"))


def place(text):
	found = get("https://nominatim.openstreetmap.org/search", q=text.strip(), format="json", limit=1)
	if not found:
		raise ValueError("Place not found: " + text)
	return found[0]["display_name"], float(found[0]["lat"]), float(found[0]["lon"])


def two(text):
	parts = [p for p in text.split(" to ") if p.strip()]
	if len(parts) != 2:
		raise ValueError("Type like this: Chennai to Madurai")
	return place(parts[0]), place(parts[1])


def km(a, b, c, d):
	x = math.sin(math.radians(c - a) / 2) ** 2 + math.cos(math.radians(a)) * math.cos(math.radians(c)) * math.sin(math.radians(d - b) / 2) ** 2
	return 12742 * math.asin(math.sqrt(x))


def find_place(text):
	name, lat, lon = place(text)
	return "%s\nLatitude %.5f, longitude %.5f\nMap link: https://www.openstreetmap.org/#map=16/%.5f/%.5f\n(c) OpenStreetMap contributors" % (name, lat, lon, lat, lon)


def route(text):
	(a, la, lo), (b, lb, lob) = two(text)
	r = get("https://router.project-osrm.org/route/v1/driving/%f,%f;%f,%f" % (lo, la, lob, lb), overview="false", steps="true")["routes"][0]
	lines = ["From %s\nTo %s" % (a, b), "By road: %.1f km, about %d minutes by car" % (r["distance"] / 1000, r["duration"] / 60), ""]
	for s in r["legs"][0]["steps"]:
		move = s["maneuver"]
		turn = " ".join(x for x in (move["type"], move.get("modifier")) if x)
		lines.append("%s, %s, %.1f km" % (turn.capitalize(), s.get("name") or "unnamed road", s["distance"] / 1000))
	return "\n".join(lines)


def nearby(text):
	m = re.match(r"\s*(.+?)\s+near\s+(.+)", text)
	if not m:
		raise ValueError("Type like this: hospital near Adyar")
	what = m.group(1).lower().replace(" ", "_")
	what = {"bus_stop": "bus_stop", "hotel": "restaurant", "medical_shop": "pharmacy", "petrol_bunk": "fuel"}.get(what, what)
	name, lat, lon = place(m.group(2))
	kind = '"highway"="bus_stop"' if what == "bus_stop" else '"amenity"="%s"' % re.sub(r"\W", "", what)
	query = "[out:json][timeout:25];nwr[%s](around:3000,%f,%f);out center 60;" % (kind, lat, lon)
	found = get("https://overpass-api.de/api/interpreter", data=urllib.parse.urlencode({"data": query}).encode())["elements"]
	rows = []
	for e in found:
		spot, tags = e.get("center", e), e.get("tags", {})
		rows.append((km(lat, lon, spot["lat"], spot["lon"]), tags.get("name", "Unnamed"), tags.get("phone", "")))
	return "\n".join("%s, %.1f km %s" % (n, d, p) for d, n, p in sorted(rows)) or "Nothing found within 3 km."


def books(text):
	docs = get("https://openlibrary.org/search.json", q=text, limit=30)["docs"]
	return "\n".join("%s, %s, %s" % (d.get("title"), ", ".join(d.get("author_name", [])[:2]), d.get("first_publish_year", "")) for d in docs) or "No books found."


def universities(text):
	data = get("http://universities.hipolabs.com/search", name=text, country="India")
	return "\n\n".join("%s\n%s" % (u["name"], ", ".join(u["web_pages"])) for u in data[:40]) or "Nothing found."


def papers(text):
	data = get("https://www.ebi.ac.uk/europepmc/webservices/rest/search", query=text, format="json", pageSize=20)
	return "\n\n".join("%s\n%s %s" % (r.get("title"), r.get("authorString", ""), r.get("pubYear", "")) for r in data["resultList"]["result"]) or "Nothing found."


def jobs(text):
	data = get("https://remotive.com/api/remote-jobs", search=text, limit=20)["jobs"]
	return "\n\n".join("%s\n%s\n%s" % (j["title"], j["company_name"], j["url"]) for j in data) or "No jobs found."


def today(text):
	import datetime
	now = datetime.date.today()
	data = get("https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/events/%02d/%02d" % (now.month, now.day))
	return "\n".join("%s: %s" % (e.get("year"), e["text"]) for e in data["events"][:40])


TABS = (("Map", (("Find a place", "Place or address", find_place), ("Road route and directions", "Town to town", route),
		("Places nearby", "Like: hospital near Adyar", nearby))),
	("Learning and work", (("Today in history", "", today), ("Find books", "Book or author", books), ("Indian universities", "Part of the name", universities),
		("Research papers", "Topic in English", papers), ("Work from home jobs", "Job word", jobs))))
