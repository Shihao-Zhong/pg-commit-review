#!/usr/bin/env python3
"""Fetch the mailing list discussion a commit message points at.

  thread.py <commit message file> <out file>

Follows the Discussion: lines, keeps the text of each message, and writes one
plain text file. Missing threads are noted in the file and are not an error.
"""
import html
import re
import sys
import urllib.parse
import urllib.request

LIMIT = 400_000  # characters kept in total

LINK = re.compile(
    r"https?://(?:postgr\.es/m/(?:flat/)?|(?:www\.)?postgresql\.org/message-id/(?:flat/)?)(\S+)", re.I
)


def text_of(page):
    page = re.sub(r"<(script|style|nav|header|footer)\b.*?</\1>", "", page, flags=re.S | re.I)
    page = re.sub(r"<(br|/p|/div|/tr|/h\d|/li|hr)[^>]*>", "\n", page, flags=re.I)
    page = html.unescape(re.sub(r"<[^>]+>", "", page))
    page = "\n".join(line.rstrip() for line in page.splitlines())
    return re.sub(r"\n{3,}", "\n\n", page).strip()


def main():
    message, out = sys.argv[1:3]
    ids = []
    for raw in LINK.findall(open(message, encoding="utf-8", errors="replace").read()):
        mid = urllib.parse.unquote(raw).rstrip(".,;)>/")
        if mid and mid not in ids:
            ids.append(mid)

    parts = []
    for mid in ids:
        url = "https://www.postgresql.org/message-id/flat/" + urllib.parse.quote(mid, safe="")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "post-commit-review"})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = text_of(r.read().decode("utf-8", "replace"))
        except Exception as e:  # a missing thread must not stop the review
            body = f"(could not fetch this thread: {e})"
        parts.append(f"===== thread {url}\n\n{body}")

    text = "\n\n".join(parts) or "(the commit message has no Discussion link)"
    if len(text) > LIMIT:
        text = text[: LIMIT // 2] + "\n\n(... middle of the thread cut ...)\n\n" + text[-LIMIT // 2 :]
    with open(out, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"{len(ids)} thread(s), {len(text)} characters")


if __name__ == "__main__":
    main()
