"""Read-only FOMO research. Run: python fomo_research.py"""
import os, json, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timezone

def get(path, params=None):
    key = os.environ.get("FOMO_API_KEY")
    if not key:
        raise SystemExit("FOMO_API_KEY missing")
    url = "https://api.fomoapi.io" + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)

def main():
    handle = urllib.parse.quote(os.getenv("FOMO_HANDLE", "LomahCrypto"), safe="")
    try:
        profile = get("/v2/users/" + handle)
        pages = []
        cursor = "start"
        seen = set()
        for _ in range(10):
            if cursor in seen:
                break
            seen.add(cursor)
            page = get("/v2/users/" + handle + "/positions", {"cursor": cursor})
            pages.append(page)
            cursor = page.get("nextCursor")
            if not cursor or page.get("available") is False:
                break
        result = {"mode":"RESEARCH_ONLY", "captured_at":datetime.now(timezone.utc).isoformat(), "handle":handle, "profile":profile, "position_pages":pages, "next_cursor":cursor}
        print("FOMO_RESEARCH " + json.dumps(result, ensure_ascii=True))
    except urllib.error.HTTPError as exc:
        print("FOMO_RESEARCH_ERROR HTTP", exc.code)
        raise SystemExit(1)
    except (OSError, ValueError):
        print("FOMO_RESEARCH_ERROR network_or_response")
        raise SystemExit(1)

if __name__ == "__main__":
    main()
