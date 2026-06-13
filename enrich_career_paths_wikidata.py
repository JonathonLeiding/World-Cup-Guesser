#!/usr/bin/env python3
"""
Enrich World Cup Guesser players.json with careerPath values from Wikidata.

Why Wikidata:
- It is the structured-data project behind Wikipedia.
- Player club histories are usually stored as P54 "member of sports team" statements.
- Each club stint may include P580 start time and P582 end time qualifiers.

Usage:
  python enrich_career_paths_wikidata.py input_players.json output_players.json

Notes:
- Requires internet access.
- Does not invent career paths. If no Wikidata match or no teams are found, careerPath stays unchanged/empty.
- Adds careerPathSource and careerPathNeedsReview fields.
- Uses polite rate limiting.
"""

import json
import re
import sys
import time
import unicodedata
from collections import defaultdict
from urllib.parse import quote

import requests

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
HEADERS = {
    "User-Agent": "WorldCupGuesserCareerPathEnricher/1.0 (personal project; contact: local script)"
}

P54 = "P54"      # member of sports team
P580 = "P580"    # start time
P582 = "P582"    # end time
P106 = "P106"    # occupation
Q937857 = "Q937857"  # association football player


def normalize(s: str) -> str:
    s = s or ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def wbsearch(name, country=None):
    """Search Wikidata entities for a player name."""
    params = {
        "action": "wbsearchentities",
        "search": name,
        "language": "en",
        "format": "json",
        "limit": 8,
    }
    r = requests.get(WIKIDATA_API, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.json().get("search", [])


def wbgetentities(qids):
    if not qids:
        return {}
    params = {
        "action": "wbgetentities",
        "ids": "|".join(qids),
        "languages": "en",
        "props": "labels|claims|descriptions",
        "format": "json",
    }
    r = requests.get(WIKIDATA_API, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json().get("entities", {})


def claim_qid(claim):
    try:
        dv = claim["mainsnak"]["datavalue"]["value"]
        if "id" in dv:
            return dv["id"]
        if "numeric-id" in dv:
            return "Q" + str(dv["numeric-id"])
    except Exception:
        return None
    return None


def qualifier_time(claim, prop):
    try:
        quals = claim.get("qualifiers", {}).get(prop, [])
        if not quals:
            return None
        val = quals[0]["datavalue"]["value"]["time"]
        # Example: +2018-07-10T00:00:00Z
        m = re.search(r"(\d{4})", val)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def is_footballer(entity):
    for c in entity.get("claims", {}).get(P106, []):
        if claim_qid(c) == Q937857:
            return True
    # Sometimes occupation missing; if P54 exists it is still likely useful.
    return bool(entity.get("claims", {}).get(P54))


def choose_entity(player, candidates, entities):
    target = normalize(player["name"])
    best = None
    best_score = -1
    for cand in candidates:
        qid = cand.get("id")
        ent = entities.get(qid, {})
        if not is_footballer(ent):
            continue
        label = ent.get("labels", {}).get("en", {}).get("value", cand.get("label", ""))
        desc = cand.get("description", "") or ent.get("descriptions", {}).get("en", {}).get("value", "")
        score = 0
        if normalize(label) == target:
            score += 100
        elif target in normalize(label) or normalize(label) in target:
            score += 60
        if "football" in desc.lower() or "soccer" in desc.lower():
            score += 25
        if normalize(player.get("country", "")) in normalize(desc):
            score += 10
        # Penalize disambiguation-ish labels
        if "born" in label.lower() or "footballer" in label.lower():
            score -= 5
        if score > best_score:
            best = qid
            best_score = score
    return best, best_score


def get_team_labels(qids):
    labels = {}
    for i in range(0, len(qids), 50):
        ents = wbgetentities(qids[i:i+50])
        for qid, ent in ents.items():
            labels[qid] = ent.get("labels", {}).get("en", {}).get("value")
    return labels


def career_from_entity(entity):
    stints = []
    team_qids = []
    for claim in entity.get("claims", {}).get(P54, []):
        qid = claim_qid(claim)
        if not qid:
            continue
        start = qualifier_time(claim, P580)
        end = qualifier_time(claim, P582)
        rank = claim.get("rank", "normal")
        stints.append({"qid": qid, "start": start, "end": end, "rank": rank})
        team_qids.append(qid)

    team_labels = get_team_labels(sorted(set(team_qids)))

    # Sort by start year, then end year; unknown dates last but before current-ranked if no dates.
    stints.sort(key=lambda s: (s["start"] is None, s["start"] or 9999, s["end"] or 9999))

    path = []
    for s in stints:
        label = team_labels.get(s["qid"])
        if not label:
            continue
        # Skip obvious national teams for a club-career hint.
        low = label.lower()
        if "national" in low and "team" in low:
            continue
        if label not in path:
            path.append(label)
    return path


def enrich(players):
    report = []
    changed = 0
    for idx, p in enumerate(players, 1):
        existing = p.get("careerPath")
        if existing and len(existing) > 0:
            p.setdefault("careerPathSource", "Existing JSON")
            p.setdefault("careerPathNeedsReview", False)
            continue

        name = p.get("name", "")
        try:
            candidates = wbsearch(name, p.get("country"))
            qids = [c["id"] for c in candidates if c.get("id")]
            entities = wbgetentities(qids)
            qid, score = choose_entity(p, candidates, entities)
            if not qid:
                p["careerPath"] = existing or []
                p["careerPathSource"] = "No Wikidata match"
                p["careerPathNeedsReview"] = True
                report.append({"name": name, "status": "no_match"})
            else:
                path = career_from_entity(entities[qid])
                if path:
                    p["careerPath"] = path
                    p["careerPathSource"] = f"Wikidata P54 member of sports team ({qid})"
                    p["careerPathNeedsReview"] = False
                    changed += 1
                    report.append({"name": name, "status": "filled", "qid": qid, "careerPath": path})
                else:
                    p["careerPath"] = existing or []
                    p["careerPathSource"] = f"Wikidata match but no club path ({qid})"
                    p["careerPathNeedsReview"] = True
                    report.append({"name": name, "status": "empty_path", "qid": qid})
        except Exception as e:
            p["careerPath"] = existing or []
            p["careerPathSource"] = "Error during Wikidata lookup"
            p["careerPathNeedsReview"] = True
            report.append({"name": name, "status": "error", "error": str(e)})

        if idx % 25 == 0:
            print(f"Processed {idx}/{len(players)} players; filled {changed} career paths")
        time.sleep(0.15)
    return players, report, changed


def main():
    if len(sys.argv) < 3:
        print("Usage: python enrich_career_paths_wikidata.py input_players.json output_players.json")
        sys.exit(1)
    in_path, out_path = sys.argv[1], sys.argv[2]
    players = json.load(open(in_path, "r", encoding="utf-8"))
    players, report, changed = enrich(players)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(players, f, ensure_ascii=False, indent=2)
    report_path = out_path.replace(".json", "_career_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"Done. Filled {changed} career paths.")
    print(f"Wrote {out_path}")
    print(f"Wrote {report_path}")


if __name__ == "__main__":
    main()
