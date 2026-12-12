"""Survey job v1: checks every tool in umalyfe's survey/facts.md on GitHub.

Usage: python3 survey.py <umalyfe checkout> <summary file>
Needs GH_TOKEN (SURVEY_TOKEN) in the environment. Python standard library only.
Writes survey/facts.md (only when a fact changed) and appends to survey/news.md.
Writes a one-line summary (tools checked, changes, errors) to <summary file>.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
COLS = ["Repo", "Survey file", "Version", "Last commit", "Stars", "Licence",
        "README id", "State"]
NEWS_KEYS = ["Version", "Last commit", "README id", "State"]
TOP = ("Overwritten by the survey job (pub's `survey.py`) on each run; "
       "a tool is watched once it has a row. Formats: dates YYYY-MM-DD; Version = latest "
       "release tag; Last commit = date (UTC) of the newest commit on the default branch; "
       "Licence = GitHub's SPDX id, `none` when GitHub finds no licence; README id = "
       "GitHub's id of the README file, `none` when there is no README; State = `active`, "
       "`archived` or `gone` (GitHub answers not found); blank = not known yet. "
       "Last run = when the job last ran; Last updated = the last run "
       "that changed a fact in the table (both UTC+7).")


class Gone(Exception):
    pass


def get(path):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + os.environ["GH_TOKEN"],
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "umalyfe-survey"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Gone(path)
        if e.code == 409:  # empty repository
            return None
        raise


def read_updated(text):
    for line in text.splitlines():
        if line.startswith("Last updated:"):
            return line.split(":", 1)[1].replace("UTC+7", "").strip()
    return ""


def read_table(text):
    head, rows = [], []
    lines = text.splitlines()
    cols = None
    for line in lines:
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cols is None:
                cols = cells
            elif not set(line.replace("|", "").strip()) <= set("-: "):
                rows.append(dict(zip(cols, cells)))
        elif cols is None:
            head.append(line)
    return rows


def write_table(rows, last_run, updated):
    out = [TOP, "", "Last run: " + last_run + " UTC+7", "Last updated: " + updated + " UTC+7", "", "| " + " | ".join(COLS) + " |", "|" + "---|" * len(COLS)]
    for r in rows:
        out.append("| " + " | ".join(r.get(c, "") for c in COLS) + " |")
    return "\n".join(out) + "\n"


def check(repo):
    """Return the facts for one repo, or {'State': 'gone'}."""
    try:
        info = get("/repos/" + repo)
    except Gone:
        return {"State": "gone"}
    f = {"Stars": str(info.get("stargazers_count", "")),
         "Licence": (info.get("license") or {}).get("spdx_id") or "none",
         "State": "archived" if info.get("archived") else "active"}
    try:
        f["Version"] = get("/repos/%s/releases/latest" % repo)["tag_name"]
    except Gone:
        f["Version"] = ""
    commits = get("/repos/%s/commits?per_page=1" % repo)
    f["Last commit"] = commits[0]["commit"]["committer"]["date"][:10] if commits else ""
    try:
        f["README id"] = get("/repos/%s/readme" % repo)["sha"]
    except Gone:
        f["README id"] = "none"
    return f


def count_after(repo, day):
    nxt = datetime.date.fromisoformat(day) + datetime.timedelta(days=1)
    commits = get("/repos/%s/commits?per_page=100&since=%sT00:00:00Z" % (repo, nxt)) or []
    return "100+" if len(commits) >= 100 else str(len(commits))


def news_for(repo, old, new):
    lines = []
    if new["State"] != old.get("State", ""):
        if new["State"] == "gone":
            lines.append("gone (GitHub answers not found)")
        elif new["State"] == "archived":
            lines.append("archived by its owner")
        elif old.get("State") in ("gone", "archived"):
            lines.append("back (was %s)" % old["State"])
    if new["State"] == "gone":
        return lines
    o, n = old.get("Version", ""), new.get("Version", "")
    if o and n != o:
        lines.append("new release %s (was %s)" % (n, o) if n else "release %s removed" % o)
    o, n = old.get("Last commit", ""), new.get("Last commit", "")
    if o and n and n > o:
        c = count_after(repo, o)
        lines.append("%s new commit%s after %s (newest %s)" % (c, "" if c == "1" else "s", o, n))
    o, n = old.get("README id", ""), new.get("README id", "")
    if o and n != o:
        lines.append("README changed")
    return lines


def main():
    root, summary_path = sys.argv[1], sys.argv[2]
    facts_path = os.path.join(root, "survey", "facts.md")
    news_path = os.path.join(root, "survey", "news.md")
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
    today = now.strftime("%Y-%m-%d")
    with open(facts_path, encoding="utf-8") as fh:
        text = fh.read()
    rows, updated = read_table(text), read_updated(text)
    news, errors, changed = [], [], False
    first_run = not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "last-run.txt"))
    if first_run:
        news.append("%s survey job started: %d tools watched" % (today, len(rows)))
    for row in rows:
        repo = row["Repo"]
        try:
            new = check(repo)
            for line in news_for(repo, row, new):
                news.append("%s %s: %s" % (today, repo, line))
        except Exception as e:  # keep the old facts; report in last-run.txt
            errors.append("%s (%s)" % (repo, e))
            continue
        if new["State"] == "gone":
            new = {"State": "gone"}  # keep the last known facts
        for k, v in new.items():
            if row.get(k, "") != v:
                row[k] = v
                changed = True
    if changed or first_run or not updated:
        updated = now.strftime("%Y-%m-%d %H:%M")
    with open(facts_path, "w", encoding="utf-8") as fh:
        fh.write(write_table(rows, now.strftime("%Y-%m-%d %H:%M"), updated))
    if news:
        with open(news_path, "a", encoding="utf-8") as fh:
            fh.write("".join(l + "\n" for l in news))
    n_news = len(news) - (1 if first_run else 0)
    summary = "%s UTC+7: %d tools checked, %d changes" % (now.strftime("%Y-%m-%d %H:%M"), len(rows), n_news)
    if errors:
        summary += ", %d not checked (error): %s" % (len(errors), "; ".join(errors))
    with open(summary_path, "w", encoding="utf-8") as fh:
        fh.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
