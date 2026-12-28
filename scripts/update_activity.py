#!/usr/bin/env python3
"""Generate a modern dark-themed GitHub Activity & Streak SVG card.

Runs automatically via GitHub Actions on push and on a daily schedule.
Uses only Python's standard library and the built-in GITHUB_TOKEN.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

USERNAME = os.environ.get("GITHUB_USERNAME", "hashim013")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUTPUT_PATH = pathlib.Path("assets/activity-card.svg")


def _request_json(url: str, *, method: str = "GET", payload: dict | None = None) -> dict | list:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{USERNAME}-profile-stats",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_contributions() -> dict:
    """Fetch contribution calendar via GitHub GraphQL API."""
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
                color
              }
            }
          }
        }
      }
    }
    """
    if not TOKEN:
        raise RuntimeError("GITHUB_TOKEN is required to query contributionCalendar via GraphQL.")

    res = _request_json(
        "https://api.github.com/graphql",
        method="POST",
        payload={"query": query, "variables": {"login": USERNAME}},
    )
    if isinstance(res, dict) and res.get("errors"):
        raise RuntimeError(f"GraphQL errors: {res['errors']}")
    return res["data"]["user"]["contributionsCollection"]["contributionCalendar"]


def fetch_repo_summary() -> tuple[int, int, list[tuple[str, int]]]:
    """Return (public_repo_count, total_stars, top_languages)."""
    repos = _request_json(
        f"https://api.github.com/users/{USERNAME}/repos?per_page=100&type=owner"
    )
    if not isinstance(repos, list):
        return 0, 0, []

    public_count = len(repos)
    stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    lang_counts: dict[str, int] = {}
    for repo in repos:
        lang = repo.get("language")
        if lang:
            lang_counts[lang] = lang_counts.get(lang, 0) + 1
    top_langs = sorted(lang_counts.items(), key=lambda x: (-x[1], x[0]))[:4]
    return public_count, stars, top_langs


def compute_streaks(days: list[dict]) -> tuple[int, int, str, str]:
    """Compute (current_streak, longest_streak, current_range, longest_range)."""
    if not days:
        return 0, 0, "No data", "No data"

    today_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    ordered = sorted(days, key=lambda d: d["date"])

    # Longest streak across the full window
    longest = 0
    longest_start = ""
    longest_end = ""
    run = 0
    run_start = ""
    for day in ordered:
        if day["contributionCount"] > 0:
            if run == 0:
                run_start = day["date"]
            run += 1
            if run >= longest:
                longest = run
                longest_start = run_start
                longest_end = day["date"]
        else:
            run = 0

    # Current streak ending today (or yesterday if today has 0 commits yet)
    idx = len(ordered) - 1
    while idx >= 0 and ordered[idx]["date"] > today_str:
        idx -= 1

    if idx >= 0 and ordered[idx]["contributionCount"] == 0 and ordered[idx]["date"] == today_str:
        idx -= 1

    current = 0
    curr_end = ordered[idx]["date"] if idx >= 0 else ""
    curr_start = curr_end
    while idx >= 0 and ordered[idx]["contributionCount"] > 0:
        curr_start = ordered[idx]["date"]
        current += 1
        idx -= 1

    def fmt_range(start: str, end: str, length: int) -> str:
        if length == 0 or not start or not end:
            return "Start today"
        s = dt.date.fromisoformat(start).strftime("%b %d")
        e = dt.date.fromisoformat(end).strftime("%b %d")
        return s if s == e else f"{s} – {e}"

    return (
        current,
        longest,
        fmt_range(curr_start, curr_end, current),
        fmt_range(longest_start, longest_end, longest),
    )


def render_heatmap(weeks: list[dict], x0: int = 76, y0: int = 184) -> str:
    """Render a crisp 52-week contribution heatmap with month & weekday labels."""
    recent_weeks = weeks[-52:] if len(weeks) > 52 else weeks
    cell = 11
    gap = 4.0
    step = cell + gap
    # GitHub-style dark emerald contribution palette
    palette = {
        0: "#161b22",
        1: "#0e4429",
        2: "#006d32",
        3: "#26a641",
        4: "#39d353",
    }

    elements: list[str] = []

    # Weekday labels (Mon=1, Wed=3, Fri=5 in Sunday-indexed GitHub weeks)
    for row_idx, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ly = y0 + row_idx * step + 8.5
        elements.append(
            f'<text x="{x0 - 8}" y="{ly:.1f}" fill="#94a3b8" class="mono" '
            f'font-size="9.5" text-anchor="end">{label}</text>'
        )

    # Month labels aligned to the first week containing each new month
    last_month = ""
    for wi, week in enumerate(recent_weeks):
        days = week.get("contributionDays", [])
        if not days:
            continue
        first_date = days[0].get("date", "")
        if len(first_date) >= 7:
            ym = first_date[:7]
            if ym != last_month:
                last_month = ym
                # Skip very first partial month if it would collide with next month
                if wi == 0 and len(recent_weeks) > 1:
                    next_days = recent_weeks[1].get("contributionDays", [])
                    if next_days and next_days[0].get("date", "")[:7] != ym:
                        continue
                month_name = dt.date.fromisoformat(first_date).strftime("%b")
                mx = x0 + wi * step
                elements.append(
                    f'<text x="{mx:.1f}" y="{y0 - 7}" fill="#94a3b8" class="mono" '
                    f'font-size="9.5">{month_name}</text>'
                )

    for wi, week in enumerate(recent_weeks):
        for di, day in enumerate(week.get("contributionDays", [])):
            count = int(day.get("contributionCount", 0))
            level = 0 if count == 0 else 1 if count <= 2 else 2 if count <= 5 else 3 if count <= 9 else 4
            color = palette[level]
            rx = x0 + wi * step
            ry = y0 + di * step
            title = html.escape(f"{day.get('date', '')}: {count} contributions")
            elements.append(
                f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{cell}" height="{cell}" rx="2.5" '
                f'fill="{color}" stroke="#0d1117" stroke-width="0.4"><title>{title}</title></rect>'
            )
    return "\n    ".join(elements)


def render_svg(
    *,
    total_contribs: int,
    current_streak: int,
    longest_streak: int,
    curr_range: str,
    longest_range: str,
    public_repos: int,
    total_stars: int,
    top_langs: list[tuple[str, int]],
    weeks: list[dict],
) -> str:
    updated_utc = dt.datetime.now(dt.timezone.utc).strftime("%b %d, %Y · %H:%M UTC")
    lang_summary = " · ".join(name for name, _ in top_langs) if top_langs else "Dart · Python · JS"
    heatmap_svg = render_heatmap(weeks)

    # Ring progress for current streak (cap visually at 30 days)
    radius = 34
    circumference = 2 * 3.14159265 * radius
    progress = min(current_streak / 30.0, 1.0) if current_streak > 0 else 0.03
    dash_offset = circumference * (1.0 - progress)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 328" width="100%" height="100%">
  <defs>
    <linearGradient id="actBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#080c14" />
      <stop offset="50%" stop-color="#0b1324" />
      <stop offset="100%" stop-color="#060911" />
    </linearGradient>

    <radialGradient id="actGlowCyan" cx="12%" cy="18%" r="50%">
      <stop offset="0%" stop-color="#0284c7" stop-opacity="0.24" />
      <stop offset="100%" stop-color="#0284c7" stop-opacity="0" />
    </radialGradient>

    <radialGradient id="actGlowPurple" cx="88%" cy="82%" r="48%">
      <stop offset="0%" stop-color="#6366f1" stop-opacity="0.20" />
      <stop offset="100%" stop-color="#6366f1" stop-opacity="0" />
    </radialGradient>

    <linearGradient id="ringGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#38bdf8" />
      <stop offset="100%" stop-color="#818cf8" />
    </linearGradient>

    <linearGradient id="topAccent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38bdf8" stop-opacity="0" />
      <stop offset="30%" stop-color="#38bdf8" stop-opacity="0.85" />
      <stop offset="70%" stop-color="#818cf8" stop-opacity="0.85" />
      <stop offset="100%" stop-color="#34d399" stop-opacity="0" />
    </linearGradient>

    <pattern id="actDots" x="0" y="0" width="22" height="22" patternUnits="userSpaceOnUse">
      <circle cx="2" cy="2" r="1" fill="#334155" fill-opacity="0.18" />
    </pattern>
  </defs>

  <style>
    .mono {{ font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace; }}
    .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }}
  </style>

  <!-- Card Frame -->
  <rect x="2" y="2" width="896" height="324" rx="14" fill="url(#actBg)" stroke="#1e293b" stroke-width="1.5" />
  <rect x="2" y="2" width="896" height="324" rx="14" fill="url(#actGlowCyan)" />
  <rect x="2" y="2" width="896" height="324" rx="14" fill="url(#actGlowPurple)" />
  <rect x="2" y="2" width="896" height="324" rx="14" fill="url(#actDots)" />
  <path d="M 100 2 L 800 2" stroke="url(#topAccent)" stroke-width="2" stroke-linecap="round" />

  <!-- Header Row -->
  <g transform="translate(44, 34)">
    <circle cx="5" cy="-3" r="4" fill="#10b981" />
    <text x="16" y="1" fill="#e2e8f0" class="sans" font-size="14" font-weight="700" letter-spacing="0.2">Live Engineering Activity &amp; Streak</text>
    <text x="812" y="1" fill="#64748b" class="mono" font-size="11" text-anchor="end">AUTO-UPDATED · {html.escape(updated_utc)}</text>
  </g>

  <line x1="44" y1="48" x2="856" y2="48" stroke="#1e293b" stroke-width="1" />

  <!-- Metrics Row -->
  <!-- Column 1: Total Contributions -->
  <g transform="translate(44, 72)">
    <text x="0" y="0" fill="#94a3b8" class="mono" font-size="10.5" font-weight="700" letter-spacing="1">TOTAL CONTRIBUTIONS</text>
    <text x="0" y="38" fill="#f8fafc" class="sans" font-size="34" font-weight="800">{total_contribs:,}</text>
    <text x="0" y="60" fill="#64748b" class="mono" font-size="11">Last 12 months</text>
  </g>

  <line x1="255" y1="64" x2="255" y2="144" stroke="#1e293b" stroke-width="1" />

  <!-- Column 2: Current Streak with Ring -->
  <g transform="translate(290, 62)">
    <g transform="translate(42, 42)">
      <circle cx="0" cy="0" r="{radius}" fill="none" stroke="#1e293b" stroke-width="6" />
      <circle cx="0" cy="0" r="{radius}" fill="none" stroke="url(#ringGrad)" stroke-width="6"
              stroke-linecap="round"
              stroke-dasharray="{circumference:.1f}"
              stroke-dashoffset="{dash_offset:.1f}"
              transform="rotate(-90)" />
      <text x="0" y="7" fill="#38bdf8" class="sans" font-size="22" font-weight="800" text-anchor="middle">{current_streak}</text>
    </g>
    <g transform="translate(96, 20)">
      <text x="0" y="0" fill="#38bdf8" class="mono" font-size="10.5" font-weight="700" letter-spacing="1">CURRENT STREAK</text>
      <text x="0" y="25" fill="#f8fafc" class="sans" font-size="19" font-weight="700">{current_streak} {"day" if current_streak == 1 else "days"}</text>
      <text x="0" y="45" fill="#64748b" class="mono" font-size="11">{html.escape(curr_range)}</text>
    </g>
  </g>

  <line x1="560" y1="64" x2="560" y2="144" stroke="#1e293b" stroke-width="1" />

  <!-- Column 3: Longest Streak & Repos -->
  <g transform="translate(588, 72)">
    <text x="0" y="0" fill="#818cf8" class="mono" font-size="10.5" font-weight="700" letter-spacing="1">LONGEST STREAK</text>
    <text x="0" y="31" fill="#f8fafc" class="sans" font-size="26" font-weight="800">{longest_streak} {"day" if longest_streak == 1 else "days"}</text>
    <text x="0" y="48" fill="#64748b" class="mono" font-size="10.5">{html.escape(longest_range)}</text>
    <text x="0" y="68" fill="#94a3b8" class="mono" font-size="10.5">{public_repos} public repos · {total_stars} stars</text>
  </g>

  <!-- Heatmap Label -->
  <g transform="translate(44, 158)">
    <text x="0" y="0" fill="#64748b" class="mono" font-size="10" letter-spacing="0.8">CONTRIBUTION HEATMAP (LAST 52 WEEKS)</text>
    <text x="812" y="0" fill="#64748b" class="mono" font-size="10" text-anchor="end">{html.escape(lang_summary)}</text>
  </g>

  <!-- Heatmap Cells -->
  <g>
    {heatmap_svg}
  </g>

  <!-- Legend -->
  <g transform="translate(756, 300)">
    <text x="-8" y="8" fill="#64748b" class="mono" font-size="9.5" text-anchor="end">Less</text>
    <rect x="0" y="0" width="9" height="9" rx="2" fill="#161b22" />
    <rect x="13" y="0" width="9" height="9" rx="2" fill="#0e4429" />
    <rect x="26" y="0" width="9" height="9" rx="2" fill="#006d32" />
    <rect x="39" y="0" width="9" height="9" rx="2" fill="#26a641" />
    <rect x="52" y="0" width="9" height="9" rx="2" fill="#39d353" />
    <text x="69" y="8" fill="#64748b" class="mono" font-size="9.5">More</text>
  </g>

  <text x="44" y="308" fill="#475569" class="mono" font-size="9.5">github.com/{html.escape(USERNAME)} · powered by GitHub Actions</text>
</svg>
"""


def main() -> int:
    try:
        calendar = fetch_contributions()
        weeks = calendar.get("weeks", [])
        total_contribs = int(calendar.get("totalContributions", 0))
        all_days = [d for w in weeks for d in w.get("contributionDays", [])]
        current_streak, longest_streak, curr_range, longest_range = compute_streaks(all_days)
    except Exception as exc:
        print(f"Error fetching contribution calendar: {exc}", file=sys.stderr)
        return 1

    try:
        public_repos, total_stars, top_langs = fetch_repo_summary()
    except urllib.error.URLError as exc:
        print(f"Warning: could not fetch repo summary ({exc})", file=sys.stderr)
        public_repos, total_stars, top_langs = 0, 0, []

    svg = render_svg(
        total_contribs=total_contribs,
        current_streak=current_streak,
        longest_streak=longest_streak,
        curr_range=curr_range,
        longest_range=longest_range,
        public_repos=public_repos,
        total_stars=total_stars,
        top_langs=top_langs,
        weeks=weeks,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")
    print(
        f"Updated {OUTPUT_PATH}: total={total_contribs}, "
        f"current_streak={current_streak}, longest_streak={longest_streak}, repos={public_repos}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
