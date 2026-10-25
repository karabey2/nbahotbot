"""Star players: big names whose presence and big games add a small bonus.

The list is built automatically from a past season (top players by average impact)
plus manual additions in config/stars.yaml.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import yaml

from nbahot.data.base import GameDetail, PlayerLine

STARS_FILE = Path(__file__).resolve().parents[2] / "config" / "stars.yaml"


def impact(p: PlayerLine) -> float:
    """Simple box-score impact, weighted towards what makes a player a household name."""
    return p.points + 0.5 * p.rebounds + 0.7 * p.assists + p.steals + p.blocks


def build_star_list(details: list[GameDetail], top: int = 25, min_games: int = 40) -> list[dict]:
    totals: dict[str, float] = defaultdict(float)
    games: dict[str, int] = defaultdict(int)
    names: dict[str, str] = {}
    for detail in details:
        if detail.season_type != 2:  # regular season only, playoffs would favor deep runs
            continue
        for p in detail.players:
            if p.played:
                totals[p.id] += impact(p)
                games[p.id] += 1
                names[p.id] = p.name
    averages = {pid: totals[pid] / games[pid] for pid in totals if games[pid] >= min_games}
    best = sorted(averages, key=averages.get, reverse=True)[:top]
    return [{"name": names[pid], "espn_id": int(pid), "impact": round(averages[pid], 1)} for pid in best]


def normalize_name(name: str) -> str:
    """'Nikola Jokić' -> 'nikola jokic', 'Jaren Jackson Jr.' -> 'jaren jackson'."""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z ]", "", name.lower().replace("-", " "))
    return " ".join(w for w in name.split() if w not in {"jr", "sr", "ii", "iii", "iv"})


HOF_ROW = re.compile(r"^\s*\d+\.?\s*[\t,]\s*(?P<name>[^\t,]+?)\*?\s*[\t,]\s*(?P<prob>\d*\.?\d+)\s*(?P<pct>%?)\s*$")


def parse_hof_table(text: str) -> list[tuple[str, float]]:
    """Basketball-Reference "Hall of Fame Probability" table: "rank, player, probability" rows.

    Accepts both the table copied from the page (tab separated, "1.\tLeBron James\t1.0000")
    and the "Get table as CSV" export ("1,LeBron James,100.0%"). Header rows are skipped.
    """
    result = []
    for line in text.splitlines():
        m = HOF_ROW.match(line)
        if m:
            prob = float(m["prob"])
            result.append((m["name"].strip(), prob / 100 if m["pct"] or prob > 1 else prob))
    return result


def match_to_espn(names: list[str], details: list[GameDetail]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Map external player names to (espn_id, espn_name) using players seen in cached games."""
    known = {}
    for detail in details:
        for p in detail.players:
            known.setdefault(normalize_name(p.name), (p.id, p.name))
    matched, missing = {}, []
    for name in names:
        hit = known.get(normalize_name(name))
        if hit:
            matched[name] = hit
        else:
            missing.append(name)
    return matched, missing


def load_stars(path: Path = STARS_FILE) -> set[str]:
    if not path.exists():
        return set()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(s["espn_id"]) for key in ("auto", "hof", "manual") for s in data.get(key) or []}
