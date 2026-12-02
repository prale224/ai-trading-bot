"""Public PAPER research feed. Run with a persistent SQLite database path."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from xml.etree import ElementTree

FEEDS = {
    "Fed": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "ECB": "https://www.ecb.europa.eu/rss/press.html",
}


def ingest(db, source, body, received):
    root = ElementTree.fromstring(body)
    items = root.findall(".//item")
    if not items:
        raise ValueError("empty or unsupported RSS")
    with db:
        for item in items:
            identity = item.findtext("guid") or item.findtext("link")
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if not identity or published.tzinfo is None:
                raise ValueError("missing identifier or timezone")
            db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?)",
                       (source, identity, int(published.timestamp()), received, item.findtext("title") or ""))


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS events(source, id, published INTEGER, received INTEGER, title, PRIMARY KEY(source,id))")


def available_events(db, decision, window):
    """Exclude future releases, stale releases and items not yet received."""
    return db.execute("SELECT source,id,title FROM events WHERE published BETWEEN ? AND ? AND received<=? ORDER BY source,id",
                      (decision-window, decision, decision)).fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    with sqlite3.connect(parser.parse_args().database) as db:
        setup(db)
        for source, url in FEEDS.items():
            try:
                with urlopen(url, timeout=15) as response:
                    body = response.read(4000001)
                received = int(datetime.now(timezone.utc).timestamp())
                if len(body) > 4000000:
                    raise ValueError("oversized RSS")
                ingest(db, source, body, received)
                latest = db.execute("SELECT MAX(published) FROM events WHERE source=?", (source,)).fetchone()[0]
                print(source, "ok", "latest_age_seconds", received-latest)
            except (URLError, ValueError, TypeError, ElementTree.ParseError) as exc:
                print(source, "unavailable", str(exc), "retry_after",
                      exc.headers.get("Retry-After") if isinstance(exc, HTTPError) else None)


if __name__ == "__main__":
    main()
