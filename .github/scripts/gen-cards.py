#!/usr/bin/env python3
"""Generate the self-hosted pastel profile cards (light + dark).

Replaces third-party github-readme-stats cards, which kept dying with
"Downtime due to GitHub API rate limiting" on shared public instances.
Data comes from the workflow's own GITHUB_TOKEN (5000 req/h, per-run),
and the static SVGs are published to the output branch, next to the snake.

Outputs dist/cards/:
  card-<repo>.svg / card-<repo>-dark.svg   pinned project cards
  stats.svg / stats-dark.svg               GitHub stats card
  langs.svg / langs-dark.svg               top languages card
"""
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request

LOGIN = "octmicy"
PINNED = ["Mai_life", "OriCampus"]
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN", "")

THEMES = {
    "light": {
        "bg": "#fbf6ec", "border": "#e9ddc7", "title": "#e8909c",
        "text": "#6b5d4f", "muted": "#a89a8a", "accent": "#8a72b8",
        "accent2": "#b9a7e0", "track": "#efe6d6", "rule": "#e9ddc7",
    },
    "dark": {
        "bg": "#2a2535", "border": "#403a52", "title": "#ffc2d4",
        "text": "#cbbfe6", "muted": "#8d83a8", "accent": "#b9a7e0",
        "accent2": "#8a72b8", "track": "#3a3450", "rule": "#403a52",
    },
}
FONT = "'Segoe UI', 'PingFang SC', 'Microsoft YaHei', 'Noto Sans SC', sans-serif"

QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(privacy: PUBLIC, isFork: false, ownerAffiliations: OWNER,
                 first: 100, orderBy: {field: STARGAZERS, direction: DESC}) {
      totalCount
      nodes {
        name
        description
        stargazerCount
        forkCount
        pushedAt
        primaryLanguage { name color }
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}
"""


# ---------------------------------------------------------------- API layer

def api(url, payload=None):
    req = urllib.request.Request(url)
    req.add_header("Authorization", "bearer " + TOKEN)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "octmicy-profile-cards")
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, data=data, timeout=30) as resp:
        return json.load(resp)


def commit_count():
    try:
        q = urllib.parse.urlencode({"q": "author:" + LOGIN, "per_page": 1})
        return api("https://api.github.com/search/commits?" + q).get("total_count")
    except Exception as exc:  # commit count is optional, never fail the build
        print("warn: commit count unavailable: %s" % exc, file=sys.stderr)
        return None


def fetch():
    gql = api("https://api.github.com/graphql",
              {"query": QUERY, "variables": {"login": LOGIN}})
    if gql.get("errors"):
        raise RuntimeError("GraphQL errors: %s" % gql["errors"])
    repos = gql["data"]["user"]["repositories"]["nodes"]
    profile = api("https://api.github.com/users/" + LOGIN)
    return repos, profile, commit_count()


def aggregate_langs(repos):
    sizes, colors = {}, {}
    for repo in repos:
        for edge in (repo.get("languages") or {}).get("edges", []):
            name = edge["node"]["name"]
            sizes[name] = sizes.get(name, 0) + edge["size"]
            colors.setdefault(name, edge["node"].get("color"))
    total = sum(sizes.values()) or 1
    items = [(n, int(s), colors.get(n) or "#b9a7e0")
             for n, s in sorted(sizes.items(), key=lambda kv: kv[1], reverse=True)]
    return items, total


# ------------------------------------------------------------- text helpers

def esc(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def text(x, y, value, t, size=13, fill="text", weight="400", anchor="start"):
    return ('<text x="%s" y="%s" font-family="%s" font-size="%s" '
            'font-weight="%s" fill="%s" text-anchor="%s">%s</text>'
            % (x, y, FONT, size, weight, t.get(fill, fill), anchor, esc(value)))


TOKEN_RE = re.compile(r"[A-Za-z0-9_\-.#+/'@&]+|\s+|.")


def char_w(ch, fs):
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return fs
    if ch == " ":
        return fs * 0.28
    if ch.isupper():
        return fs * 0.64
    if ch.isdigit():
        return fs * 0.58
    if ch in "iljt.,;:'\"!|()[]-/":
        return fs * 0.32
    return fs * 0.55


def wrap_text(value, max_w, fs, max_lines):
    tokens = TOKEN_RE.findall(" ".join(str(value).split()))
    lines, cur, cur_w = [], "", 0.0
    for tok in tokens:
        tw = sum(char_w(c, fs) for c in tok)
        if cur and cur_w + tw > max_w:
            lines.append(cur.rstrip())
            cur, cur_w = "", 0.0
            if tok.isspace():
                continue
        if tw > max_w:
            for c in tok:
                cw = char_w(c, fs)
                if cur and cur_w + cw > max_w:
                    lines.append(cur)
                    cur, cur_w = "", 0.0
                cur += c
                cur_w += cw
        else:
            cur += tok
            cur_w += tw
    if cur.strip():
        lines.append(cur.rstrip())
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and sum(char_w(c, fs) for c in last) + char_w("…", fs) > max_w:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def svg_open(w, h):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" '
            'viewBox="0 0 %s %s" fill="none">\n' % (w, h, w, h))


def frame(w, h, t, title):
    out = [svg_open(w, h)]
    out.append('<rect x="0.5" y="0.5" width="%s" height="%s" rx="14" '
               'fill="%s" stroke="%s"/>' % (w - 1, h - 1, t["bg"], t["border"]))
    out.append('<rect x="18" y="14" width="3.5" height="16" rx="1.75" '
               'fill="%s"/>' % t["title"])
    out.append(text(29, 28, "✿ " + title, t, size=15.5, fill="title", weight="700"))
    return out


# ------------------------------------------------------------- card renderers

def pin_card(repo, t):
    W, H = 400, 120
    out = frame(W, H, t, repo["name"])
    out.append(text(W - 20, 28,
                    "★ %d  ·  Fork %d" % (repo["stargazerCount"], repo["forkCount"]),
                    t, size=11.5, fill="accent", weight="600", anchor="end"))
    desc = " ".join((repo.get("description") or "").split())
    if desc:
        for i, line in enumerate(wrap_text(desc, W - 48, 12.5, max_lines=2)):
            out.append(text(24, 56 + i * 19, line, t, size=12.5, fill="text"))
    else:
        out.append(text(24, 56, "（还没有写简介）", t, size=12.5, fill="muted"))
    lang = repo.get("primaryLanguage") or {}
    if lang.get("name"):
        out.append('<circle cx="27" cy="99" r="4" fill="%s"/>'
                   % esc(lang.get("color") or "#b9a7e0"))
        out.append(text(37, 103, lang["name"], t, size=12, fill="text", weight="600"))
    pushed = (repo.get("pushedAt") or "")[:10]
    if pushed:
        out.append(text(W - 20, 103, pushed + " 更新", t, size=11,
                        fill="muted", anchor="end"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def stats_card(t, cells):
    W, H = 400, 176
    out = frame(W, H, t, "观察记录")
    out.append(text(W - 20, 27, "@" + LOGIN, t, size=11.5, fill="muted", anchor="end"))
    out.append('<line x1="20" y1="42" x2="%s" y2="42" stroke="%s" '
               'stroke-width="1" stroke-dasharray="3 5"/>' % (W - 20, t["rule"]))
    centers = [81, 200, 319]
    for idx, (label, value) in enumerate(cells):
        row, col = divmod(idx, 3)
        cx = centers[col]
        out.append(text(cx, 82 if row == 0 else 138, value, t, size=21,
                        fill="accent", weight="700", anchor="middle"))
        out.append(text(cx, 100 if row == 0 else 156, label, t, size=11.5,
                        fill="muted", anchor="middle"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def langs_card(t, items, total):
    rows = items[:5]
    W = 400
    H = 46 + len(rows) * 29 + 15
    out = frame(W, H, t, "常用语言")
    out.append('<line x1="20" y1="42" x2="%s" y2="42" stroke="%s" '
               'stroke-width="1" stroke-dasharray="3 5"/>' % (W - 20, t["rule"]))
    for i, (name, size, color) in enumerate(rows):
        pct = size * 100.0 / total
        pct_label = "<0.1%" if pct < 0.1 else "%.1f%%" % pct
        label_y = 64 + i * 29
        bar_y = 71 + i * 29
        out.append(text(24, label_y, name, t, size=12.5, fill="text", weight="600"))
        out.append(text(W - 24, label_y, pct_label, t, size=11.5,
                        fill="muted", anchor="end"))
        out.append('<rect x="24" y="%s" width="352" height="6" rx="3" '
                   'fill="%s"/>' % (bar_y, t["track"]))
        fw = max(6.0, 352 * pct / 100.0)
        out.append('<rect x="24" y="%s" width="%.1f" height="6" rx="3" '
                   'fill="%s"/>' % (bar_y, fw, esc(color)))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------- main

def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else "dist"
    carddir = os.path.join(outdir, "cards")
    os.makedirs(carddir, exist_ok=True)

    repos, profile, commits = fetch()
    lang_items, lang_total = aggregate_langs(repos)

    fmt = lambda n: "—" if n is None else format(n, ",")
    cells = [
        ("仓库", fmt(profile.get("public_repos"))),
        ("获得 Star", fmt(sum(r["stargazerCount"] for r in repos))),
        ("被 Fork", fmt(sum(r["forkCount"] for r in repos))),
        ("关注者", fmt(profile.get("followers"))),
        ("正在关注", fmt(profile.get("following"))),
        ("提交数", fmt(commits)),
    ]

    for theme_name, t in THEMES.items():
        suffix = "" if theme_name == "light" else "-dark"
        for repo_name in PINNED:
            repo = next((r for r in repos if r["name"] == repo_name), None)
            if repo is None:
                print("warn: pinned repo not found: " + repo_name, file=sys.stderr)
                continue
            fn = "card-%s%s.svg" % (repo_name, suffix)
            with open(os.path.join(carddir, fn), "w", encoding="utf-8") as fh:
                fh.write(pin_card(repo, t))
            print("wrote", fn)
        for base, content in (
            ("stats", stats_card(t, cells)),
            ("langs", langs_card(t, lang_items, lang_total)),
        ):
            fn = base + suffix + ".svg"
            with open(os.path.join(carddir, fn), "w", encoding="utf-8") as fh:
                fh.write(content)
            print("wrote", fn)


if __name__ == "__main__":
    main()
