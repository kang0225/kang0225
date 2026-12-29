"""Render the profile's GitHub Activity card with current numbers.

Counts activity in public repositories only:
  * totals cover all time
  * rings and active months cover the last 12 calendar months, including this one

Nothing is written unless every number was read, so a failed run leaves the
published card as it was. Uses the Python standard library only.

Usage: GH_TOKEN=... python3 render.py OUTPUT_DIR
"""

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOGIN = "kang0225"
KST = timezone(timedelta(hours=9))
MONTHS = 12
TEMPLATES = ("rings.svg", "rings-mobile.svg")

# key, radius, gradient stops, track color. Outermost ring first.
RINGS = (
    ("commits", 125, ("#fc164f", "#ff0454", "#ff356b"), "#fc164f"),
    ("prs", 94, ("#7add00", "#a3fa04", "#c3ff08"), "#a3fa04"),
    ("issues", 63, ("#00afbc", "#00dfeb", "#38f5ff"), "#00dfeb"),
    ("reviews", 32, ("#8153ff", "#a888ff", "#c0a0ff"), "#a888ff"),
)
# The overlapping tip of a closed ring. Rings not listed use their last stop.
TIP_COLORS = {"commits": "#ff3a80"}

CONTRIBUTION_FIELDS = {
    "commits": "totalCommitContributions",
    "prs": "totalPullRequestContributions",
    "issues": "totalIssueContributions",
    "reviews": "totalPullRequestReviewContributions",
}


# --- Reading the numbers ----------------------------------------------------


def graphql(query, attempts=4):
    request = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": LOGIN}}).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "Content-Type": "application/json",
            "User-Agent": "activity-card",
        },
    )
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = json.load(response)
            # GitHub can answer 200 with errors next to partial data.
            if body.get("errors"):
                raise RuntimeError(f"GraphQL errors: {body['errors']}")
            if not (body.get("data") or {}).get("user"):
                raise RuntimeError(f"no data for user {LOGIN}")
            return body["data"]["user"]
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as error:
            if attempt == attempts:
                raise
            print(f"attempt {attempt} failed: {error}", file=sys.stderr)
            time.sleep(5 * 2**attempt)


def month_starts(now):
    """First moment of each of the last MONTHS calendar months, oldest first."""
    last = now.year * 12 + now.month - 1
    return [
        datetime(index // 12, index % 12 + 1, 1, tzinfo=KST)
        for index in range(last - MONTHS + 1, last + 1)
    ]


def contributions(prefix, starts, now):
    """Query parts for back-to-back periods, the last one ending now."""
    ends = [start - timedelta(seconds=1) for start in starts[1:]] + [now]
    fields = " ".join(CONTRIBUTION_FIELDS.values())
    return "\n".join(
        f'{prefix}{i}: contributionsCollection(from: "{start.isoformat()}", to: "{end.isoformat()}")'
        f" {{ {fields} }}"
        for i, (start, end) in enumerate(zip(starts, ends))
    )


def fetch_stats(now):
    # The built-in Actions token only sees public repositories.
    user = graphql(
        "query($login: String!) { user(login: $login) { createdAt"
        " merged: pullRequests(states: MERGED) { totalCount } } }"
    )
    stats = {"merged": user["merged"]["totalCount"]}

    # One contributions query spans at most a year, so add up the calendar years.
    first_year = datetime.fromisoformat(user["createdAt"].replace("Z", "+00:00")).year
    years = [datetime(year, 1, 1, tzinfo=KST) for year in range(first_year, now.year + 1)]
    months = month_starts(now)
    periods = graphql(
        "query($login: String!) { user(login: $login) {\n"
        f"{contributions('y', years, now)}\n{contributions('m', months, now)} }} }}"
    )
    for key, field in CONTRIBUTION_FIELDS.items():
        stats[key] = sum(periods[f"y{i}"][field] for i in range(len(years)))
        stats[f"{key}_months"] = sum(periods[f"m{i}"][field] > 0 for i in range(MONTHS))

    if not any(stats[key] for key in CONTRIBUTION_FIELDS):
        raise RuntimeError("GitHub reported no activity at all")
    return stats


# --- Drawing the card -------------------------------------------------------


def point(radius, degrees):
    angle = math.radians(degrees)
    return radius * math.sin(angle), -radius * math.cos(angle)


def arc(radius, start, end):
    (x1, y1), (x2, y2) = point(radius, start), point(radius, end)
    large = int(end - start > 180)
    return f"M{x1:.3f} {y1:.3f}A{radius} {radius} 0 {large} 1 {x2:.3f} {y2:.3f}"


def gradient(tag, name, position, stops):
    body = "".join(
        f'<stop offset="{offset:.4f}" stop-color="{color}" stop-opacity="{opacity}"/>'
        for offset, color, opacity in stops
    )
    return f'<{tag} id="{name}" {position}>{body}</{tag}>'


def draw_ring(prefix, index, months):
    """Return (defs, shapes) for one ring, filled for `months` out of MONTHS."""
    key, radius, colors, track = RINGS[index]
    fill = f"{prefix}-p{index}"
    stops = list(zip((0, 0.5, 1), colors, (1, 1, 1)))
    shapes = [
        f'<circle cx="0" cy="0" r="{radius}" fill="none" opacity="1" stroke="{track}"'
        ' stroke-width="27.6" stroke-opacity="0.19"/>'
    ]
    if months <= 0:
        return [], shapes

    if months >= MONTHS:
        suffix = str(index) if index else ""
        shine, bump = f"{prefix}-shine{suffix}", f"{prefix}-bump{suffix}"
        tip = TIP_COLORS.get(key, colors[-1])
        defs = [
            gradient("linearGradient", fill, 'x1="0.16" y1="0.9" x2="0.84" y2="0.08"', stops),
            gradient(
                "linearGradient", shine, 'x1="0" y1="1" x2="0" y2="0"',
                [(0, colors[0], 1), (1, tip, 1)],
            ),
            f'<filter id="{bump}" x="-80%" y="-80%" width="260%" height="260%"'
            ' color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="3"/></filter>',
        ]
        shapes += [
            f'<circle cx="0" cy="0" r="{radius}" fill="none" opacity="1" stroke="url(#{fill})"'
            ' stroke-width="27.6" stroke-opacity="1"/>',
            f'<path d="{arc(radius, 234, 357)}" fill="none" stroke="url(#{shine})"'
            ' stroke-width="27.6" opacity="1" />',
            f'<circle cx="3" cy="{1 - radius}" r="13.8" fill="black" opacity="0.55"'
            f' filter="url(#{bump})"/>',
            f'<path d="{arc(radius, 339, 360)}" fill="none" stroke="{tip}"'
            ' stroke-width="27.6" opacity="1" />',
            f'<circle cx="0" cy="{-radius}" r="13.8" fill="{tip}" opacity="1" />',
        ]
    else:
        degrees = 360 * months / MONTHS
        high = f"{prefix}-high{index}"
        end_x, end_y = point(radius, degrees)
        defs = [
            gradient("linearGradient", fill, 'x1="0.02" y1="0.5" x2="0.98" y2="0.4"', stops),
            gradient(
                "radialGradient", high, 'cx="0.65" cy="0.25" r="0.8"',
                [(0, "#ffffff", ".22"), (1, "#ffffff", 0)],
            ),
        ]
        shapes += [
            f'<path d="{arc(radius, 0, degrees)}" fill="none" stroke="url(#{fill})"'
            ' stroke-width="27.6" opacity="1" stroke-linecap="round"/>',
            f'<circle cx="0" cy="{-radius}" r="13.8" fill="{colors[1]}" opacity="1" />',
            f'<circle cx="{round(end_x, 3):g}" cy="{round(end_y, 3):g}" r="13.8"'
            f' fill="url(#{high})" opacity="1" />',
        ]
    shapes += [
        f'<g transform="translate(0 {-radius})" fill="none" stroke="#090a0c"'
        ' stroke-width="2.55" stroke-linecap="round" stroke-linejoin="round">\n'
        '<path d="M-6 0H6M1 -5 6 0 1 5"/>\n</g>'
    ]
    return defs, shapes


def render(template, prefix, stats):
    defs, shapes = [], []
    for index, (key, *_) in enumerate(RINGS):
        ring_defs, ring_shapes = draw_ring(prefix, index, stats[f"{key}_months"])
        defs += ring_defs
        shapes += ring_shapes

    text = {key: f"{value:,}" for key, value in stats.items()}
    rate = 100 * stats["merged"] / stats["prs"] if stats["prs"] else 0
    values = {
        **text,
        "merged_rate": f"{rate:.1f}%",
        "ring_defs": "\n".join(defs),
        "rings": "\n".join(shapes),
        "summary": (
            f"@{LOGIN} on GitHub, public repositories, all time:"
            f" {text['commits']} commits, {text['prs']} pull requests ({text['merged']} merged),"
            f" {text['issues']} issues, {text['reviews']} PR reviews."
        ),
        "months_summary": (
            f"Rings show active months out of the last {MONTHS}. Commits {text['commits_months']}/{MONTHS},"
            f" PRs {text['prs_months']}/{MONTHS}, issues {text['issues_months']}/{MONTHS},"
            f" PR reviews {text['reviews_months']}/{MONTHS}."
        ),
    }
    svg = re.sub(r"\{\{(\w+)\}\}", lambda match: values[match.group(1)], template)
    ET.fromstring(svg)  # Refuse to publish a broken image.
    return svg


def main():
    output = Path(sys.argv[1])
    stats = fetch_stats(datetime.now(KST).replace(microsecond=0))
    print(json.dumps(stats))

    here = Path(__file__).resolve().parent
    cards = {
        name: render((here / name).read_text(encoding="utf-8"), Path(name).stem, stats)
        for name in TEMPLATES
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, svg in cards.items():
        (output / name).write_text(svg, encoding="utf-8")


if __name__ == "__main__":
    main()
