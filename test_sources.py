"""Test temporaire : quelles sources officielles répondent ? (sera supprimé)"""
import json
import re
import urllib.request
import xml.etree.ElementTree as ET

UA = "Mozilla/5.0 (compatible; veille-boursiere/1.0)"
CANDIDATS = [
    ("Apple", "https://www.apple.com/newsroom/rss-feed.rss"),
    ("Apple", "https://www.apple.com/fr/newsroom/rss-feed.rss"),
    ("Nvidia", "https://nvidianews.nvidia.com/releases.xml"),
    ("Nvidia", "https://nvidianews.nvidia.com/rss.xml"),
    ("Nvidia", "https://blogs.nvidia.com/feed/"),
    ("Nvidia", "https://investor.nvidia.com/rss/news-releases.xml"),
    ("Airbus", "https://www.airbus.com/en/rss/press-releases"),
    ("Airbus", "https://www.airbus.com/rss.xml"),
    ("Airbus", "https://www.airbus.com/en/newsroom/press-releases"),
    ("TotalEnergies", "https://totalenergies.com/rss.xml"),
    ("TotalEnergies", "https://totalenergies.com/media/news/press-releases"),
    ("LVMH", "https://www.lvmh.com/rss.xml"),
    ("LVMH", "https://www.lvmh.com/en/news-lvmh"),
    ("Anthropic", "https://www.anthropic.com/rss.xml"),
    ("Anthropic", "https://www.anthropic.com/news/rss.xml"),
    ("Anthropic", "https://www.anthropic.com/news"),
    ("SEC", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000320193&type=8-K&dateb=&owner=include&count=10&output=atom"),
    ("SEC", "https://www.sec.gov/files/company_tickers.json"),
]
for site in ["apple.com/newsroom", "nvidianews.nvidia.com", "airbus.com", "totalenergies.com", "lvmh.com", "anthropic.com"]:
    CANDIDATS.append(("GoogleNews site:" + site,
                      f"https://news.google.com/rss/search?q=site:{site}%20when:7d&hl=en-US&gl=US&ceid=US:en"))

for nom, url in CANDIDATS:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=25) as r:
            brut = r.read()
            statut, ctype = r.status, r.headers.get("Content-Type", "")
        resume = ""
        try:
            racine = ET.fromstring(brut)
            titres = [e.text for e in racine.iter() if e.tag.split("}")[-1] == "title" and e.text][:4]
            resume = f"XML, {len([e for e in racine.iter() if e.tag.split('}')[-1] in ('item', 'entry')])} éléments : {titres}"
        except ET.ParseError:
            if "json" in ctype:
                d = json.loads(brut)
                trouve = [v for v in d.values() if str(v.get("ticker", "")).upper() == "ANT"] if isinstance(d, dict) else []
                resume = f"JSON, ticker ANT : {trouve}"
            else:
                liens = re.findall(r'href="([^"]*(?:news|press)[^"]*)"', brut.decode(errors="ignore"))
                resume = f"HTML {len(brut)} octets, liens news/press : {liens[:6]}"
        print(f"OK  {statut} {nom:28} {url}\n    {ctype} | {resume[:400]}")
    except Exception as e:  # noqa: BLE001
        print(f"ERR {nom:28} {url}\n    {type(e).__name__} {str(e)[:150]}")
