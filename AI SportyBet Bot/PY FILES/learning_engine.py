"""
learning_engine.py – saint obi's self-learning module.

Tracks accuracy per specific odds+outcome pattern using Bayesian updating.
After each settlement cycle:
  1. Fills actual results into the decision log
  2. Groups every booked match by its odds signature (FT_1/FT_X/FT_2 + market + prediction)
  3. Computes Bayesian win rate per pattern (prior 50%, weakened as samples grow)
  4. Applies progressive tightening: more total bookings → higher required win rate
  5. Saves learned pattern database to learned_params.json
  6. After 100+ settled matches, only books patterns with 90%+ proven accuracy
"""

import os
import sys
import json
import pandas as pd
import numpy as np
from datetime import datetime
from collections import defaultdict

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import profile_analyzer

# Prior: before seeing any data, assume 50% chance (weakened by prior_weight)
BAYES_PRIOR_WIN_RATE = 0.50
BAYES_PRIOR_WEIGHT = 2  # equivalent to 2 virtual matches at 50%

# Odds bucket size — turns "2.03 / 2.05 / 2.07" into one canonical bucket "2.05"
# so per-single-side patterns actually accumulate meaningful sample size.
ODDS_BUCKET_SIZE = 0.05

# Milestones for the intelligent pattern-recognition layer
INSIGHT_MIN_BOOKINGS   = 100   # only start using odds-placement insights after 100 settled matches
INSIGHT_MIN_BUCKET     = 8     # a single-side bucket needs 8+ samples before we quote it
INSIGHT_MIN_REFINEMENT = 6     # a stats-conditional refinement needs 6+ samples
INSIGHT_STRONG_RATE    = 0.65  # dominant-outcome rate that qualifies as "strong signal"


def load_decision_log():
    path = profile_analyzer.DECISION_LOG_PATH
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except Exception as e:
        print(f"[LearningEngine] Could not read decision log: {e}")
        return pd.DataFrame()


def bucket_odd(odd):
    """
    Round an odd to the nearest ODDS_BUCKET_SIZE and format as a 2-decimal string.
    Returns None on unparseable input.

    Examples:
      bucket_odd(2.03) → "2.05"
      bucket_odd(2.07) → "2.05"
      bucket_odd(2.08) → "2.10"
      bucket_odd(2.13) → "2.15"
    """
    try:
        v = float(odd)
        if v <= 1.0:
            return None
        b = round(v / ODDS_BUCKET_SIZE) * ODDS_BUCKET_SIZE
        return f"{b:.2f}"
    except (TypeError, ValueError):
        return None


def bucketed_signature(ft_1, ft_x, ft_2):
    """Canonical signature using bucketed odds (e.g. '2.05/3.50/3.20')."""
    b1 = bucket_odd(ft_1)
    bx = bucket_odd(ft_x)
    b2 = bucket_odd(ft_2)
    if not (b1 and bx and b2):
        return None
    return f"{b1}/{bx}/{b2}"


def odds_signature(ft_1, ft_x, ft_2):
    """
    Canonical signature — now uses bucketed odds so 2.03 / 2.05 / 2.07 all map
    to the same "2.05" bucket.  Falls back to unbucketed 2-decimal formatting
    only if bucketing fails.
    """
    b = bucketed_signature(ft_1, ft_x, ft_2)
    if b:
        return b
    try:
        return f"{float(ft_1):.2f}/{float(ft_x):.2f}/{float(ft_2):.2f}"
    except (TypeError, ValueError):
        return "unknown"

def pattern_key(row):
    """Build a unique pattern key from odds + market + predicted outcome."""
    sig = odds_signature(row.get('FT_1'), row.get('FT_X'), row.get('FT_2'))
    market = str(row.get('PREDICTED_MARKET', '1X2')).strip() or '1X2'
    outcome = str(row.get('PREDICTED', '')).strip()
    return f"{sig}|{market}|{outcome}"

def compute_patterns(settled_df):
    """
    Group all settled+booked matches by pattern key.
    For each pattern, compute Bayesian win rate and confidence.
    """
    booked = settled_df[settled_df['BOOKED'] == 1]
    if booked.empty:
        return {}, 0, 0

    total_booked = len(booked)
    # Convert WAS_CORRECT to boolean (handles True/False strings, 1/0, etc.)
    wc_col = booked['WAS_CORRECT'].apply(lambda x: x == True or str(x).strip().lower() in ('true', '1', 'yes'))
    total_won = int(wc_col.sum())
    overall_win_rate = total_won / total_booked if total_booked > 0 else 0

    groups = defaultdict(lambda: {"wins": 0, "total": 0, "ft_1": None, "ft_x": None, "ft_2": None, "market": "", "outcome": ""})
    for _, row in booked.iterrows():
        pk = pattern_key(row)
        groups[pk]["total"] += 1
        wc = row.get('WAS_CORRECT')
        if wc == True or str(wc).strip().lower() == 'true':
            groups[pk]["wins"] += 1
        if groups[pk]["ft_1"] is None:
            groups[pk]["ft_1"] = row.get('FT_1')
            groups[pk]["ft_x"] = row.get('FT_X')
            groups[pk]["ft_2"] = row.get('FT_2')
            groups[pk]["market"] = str(row.get('PREDICTED_MARKET', '1X2'))
            groups[pk]["outcome"] = str(row.get('PREDICTED', ''))

    patterns = {}
    for pk, g in groups.items():
        n = g["total"]
        w = g["wins"]
        # Bayesian win rate: (wins + prior_weight * prior_rate) / (total + prior_weight)
        bayes_wr = (w + BAYES_PRIOR_WEIGHT * BAYES_PRIOR_WIN_RATE) / (n + BAYES_PRIOR_WEIGHT)
        # Confidence: how much we trust this rate (approaches 1 as n grows)
        confidence = 1 - (BAYES_PRIOR_WEIGHT / (n + BAYES_PRIOR_WEIGHT))
        # Empirical win rate (raw)
        empirical_wr = w / n if n > 0 else 0
        patterns[pk] = {
            "odds_signature": f"{g['ft_1']}/{g['ft_x']}/{g['ft_2']}",
            "market": g["market"],
            "outcome": g["outcome"],
            "total": n,
            "wins": w,
            "bayes_win_rate": round(bayes_wr, 4),
            "empirical_win_rate": round(empirical_wr, 4),
            "confidence": round(confidence, 4),
        }
    return patterns, total_booked, overall_win_rate


# ---------------------------------------------------------------------------
# INTELLIGENT PATTERN RECOGNITION
#
# Beyond the exact-triple pattern KB above, we track two additional layers:
#
#   1. Single-side buckets — for every ODD BUCKET the bookmaker has offered
#      on the home / draw / away side, we count how often each of 1 / X / 2
#      historically occurred.  This is the layer that answers "when I see
#      2.05 for the home team, what does history say?"
#
#   2. Stats-conditional refinement — for each single-side bucket with enough
#      sample size, we split by stat features (WP, form, H2H) to surface
#      "2.05 home odd BUT with league position ≤ 3 and form ≥ 70% →
#       history says home won 82% (23/28)".
#
# Both layers are populated from the same decision_log and stored inside
# learned_params.json alongside the existing triple-pattern KB.
# ---------------------------------------------------------------------------
_SIDE_TO_OUTCOME = {"home": "1", "draw": "X", "away": "2"}
_SIDE_TO_ODD_COL = {"home": "FT_1", "draw": "FT_X", "away": "FT_2"}


def _dominant_outcome(counts):
    """Return (outcome_code, rate) for the outcome with the highest share."""
    n = counts.get("total", 0)
    if not n:
        return (None, 0.0)
    triples = [
        ("1", counts.get("wins_home", 0) / n),
        ("X", counts.get("wins_draw", 0) / n),
        ("2", counts.get("wins_away", 0) / n),
    ]
    triples.sort(key=lambda t: -t[1])
    return triples[0]


def compute_single_side_patterns(settled_df):
    """
    Group every booked+settled bet by (side, bucketed_odd, market) and count
    the actual outcomes.  Returns a dict keyed by "home_2.05_FT_1X2" etc.:

        {
          "home_2.05_FT_1X2": {
            "side": "home", "bucket": "2.05", "market": "FT_1X2",
            "total": 47, "wins_home": 36, "wins_draw": 6, "wins_away": 5,
            "pct_home": 0.766, "pct_draw": 0.128, "pct_away": 0.106,
            "dominant_outcome": "1", "dominant_rate": 0.766,
            "bayes_dominant_rate": 0.744,   # Bayesian-smoothed
          },
          ...
        }
    """
    if settled_df is None or settled_df.empty:
        return {}
    booked = settled_df[settled_df.get("BOOKED", 0) == 1]
    if booked.empty:
        return {}

    patterns = {}
    for _, row in booked.iterrows():
        actual = str(row.get("ACTUAL_RESULT", "")).strip()
        if actual not in ("1", "X", "2"):
            continue
        market = str(row.get("PREDICTED_MARKET", "FT_1X2")).strip() or "FT_1X2"

        for side, col in _SIDE_TO_ODD_COL.items():
            b = bucket_odd(row.get(col))
            if not b:
                continue
            key = f"{side}_{b}_{market}"
            p = patterns.setdefault(key, {
                "side": side, "bucket": b, "market": market,
                "total": 0, "wins_home": 0, "wins_draw": 0, "wins_away": 0,
            })
            p["total"] += 1
            if actual == "1":
                p["wins_home"] += 1
            elif actual == "X":
                p["wins_draw"] += 1
            elif actual == "2":
                p["wins_away"] += 1

    for k, p in patterns.items():
        n = p["total"]
        p["pct_home"] = round(p["wins_home"] / n, 4)
        p["pct_draw"] = round(p["wins_draw"] / n, 4)
        p["pct_away"] = round(p["wins_away"] / n, 4)
        dom_out, dom_rate = _dominant_outcome(p)
        p["dominant_outcome"] = dom_out
        p["dominant_rate"]    = round(dom_rate, 4)
        # Bayesian smoothing so a 3/3 bucket doesn't scream 100%.
        dom_wins = {"1": p["wins_home"], "X": p["wins_draw"], "2": p["wins_away"]}.get(dom_out, 0)
        p["bayes_dominant_rate"] = round(
            (dom_wins + BAYES_PRIOR_WEIGHT * (1/3)) / (n + BAYES_PRIOR_WEIGHT), 4
        )
    return patterns


def refine_pattern_by_stats(settled_df, side, bucket, market,
                             min_samples=INSIGHT_MIN_REFINEMENT,
                             strong_rate=INSIGHT_STRONG_RATE):
    """
    For a single-side bucket, split by stat features to surface high-signal
    sub-patterns.  Returns a list of dicts:

        [
          {
            "feature": "HOME_FORM_WINS",  "condition": "form_hot (≥4/5)",
            "total": 15,   "wins_home": 12, "wins_draw": 2, "wins_away": 1,
            "dominant_outcome": "1",       "dominant_rate": 0.80,
          },
          ...
        ]

    Only conditions where dominant_rate ≥ strong_rate AND total ≥ min_samples
    are surfaced.
    """
    if settled_df is None or settled_df.empty:
        return []
    booked = settled_df[settled_df.get("BOOKED", 0) == 1]
    if booked.empty:
        return []
    odd_col = _SIDE_TO_ODD_COL.get(side)
    if not odd_col:
        return []

    booked = booked[booked["ACTUAL_RESULT"].isin(["1", "X", "2"])]
    booked = booked[booked.get("PREDICTED_MARKET", "FT_1X2").astype(str) == market]
    if booked.empty:
        return []

    booked = booked[booked[odd_col].apply(lambda v: bucket_odd(v) == bucket)]
    if len(booked) < min_samples:
        return []

    # ---- Feature splits ----
    #   Each entry is (dataframe_column, [(label, predicate), ...]).
    splits = [
        ("WP_HOME", [
            ("wp_home ≥ 50",     lambda v: _num(v) >= 50),
            ("wp_home 30–49",    lambda v: 30 <= _num(v) < 50),
            ("wp_home < 30",     lambda v: _num(v) < 30),
        ]),
        ("WP_AWAY", [
            ("wp_away ≥ 50",     lambda v: _num(v) >= 50),
            ("wp_away 30–49",    lambda v: 30 <= _num(v) < 50),
            ("wp_away < 30",     lambda v: _num(v) < 30),
        ]),
        ("WP_DRAW", [
            ("wp_draw ≥ 35",     lambda v: _num(v) >= 35),
        ]),
        ("HOME_FORM_WINS", [
            ("form_hot (≥4/5)",  lambda v: _num(v) >= 4),
            ("form_avg (2–3/5)", lambda v: 2 <= _num(v) <= 3),
            ("form_cold (<2/5)", lambda v: _num(v) < 2),
        ]),
        ("AWAY_FORM_WINS", [
            ("away_form_hot (≥4/5)",  lambda v: _num(v) >= 4),
            ("away_form_cold (<2/5)", lambda v: _num(v) < 2),
        ]),
        ("HOME_WIN_PCT_H2H", [
            ("h2h_home_dom (≥50%)",   lambda v: _num(v) >= 0.50),
            ("h2h_balanced (30–50%)", lambda v: 0.30 <= _num(v) < 0.50),
            ("h2h_home_weak (<30%)",  lambda v: _num(v) < 0.30),
        ]),
        ("AWAY_WIN_PCT_H2H", [
            ("h2h_away_dom (≥50%)",   lambda v: _num(v) >= 0.50),
        ]),
        ("HOME_BTTS_PCT", [
            ("high_btts (≥60)",       lambda v: _num(v) >= 60),
        ]),
        ("HOME_OVER25_PCT", [
            ("high_over25 (≥60)",     lambda v: _num(v) >= 60),
        ]),
    ]

    refined = []
    for feature, buckets in splits:
        if feature not in booked.columns:
            continue
        for label, cond in buckets:
            try:
                sub = booked[booked[feature].apply(lambda v: bool(cond(v)))]
            except Exception:
                continue
            if len(sub) < min_samples:
                continue
            wins_home = int((sub["ACTUAL_RESULT"] == "1").sum())
            wins_draw = int((sub["ACTUAL_RESULT"] == "X").sum())
            wins_away = int((sub["ACTUAL_RESULT"] == "2").sum())
            n = int(len(sub))
            dom, rate = _dominant_outcome({"total": n,
                                            "wins_home": wins_home,
                                            "wins_draw": wins_draw,
                                            "wins_away": wins_away})
            if rate < strong_rate:
                continue
            refined.append({
                "feature":          feature,
                "condition":        label,
                "total":            n,
                "wins_home":        wins_home,
                "wins_draw":        wins_draw,
                "wins_away":        wins_away,
                "dominant_outcome": dom,
                "dominant_rate":    round(rate, 4),
            })
    # Return strongest signals first
    refined.sort(key=lambda r: (-r["dominant_rate"], -r["total"]))
    return refined


def _num(v):
    """Coerce a decision-log cell to float safely."""
    if v is None:
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        try:
            return float(str(v).replace(",", ".").strip())
        except Exception:
            return 0.0


def find_odds_placement_insight(h2h_stats, ft_1, ft_x, ft_2, market, params,
                                 total_booked=None):
    """
    Consult the single-side pattern KB (built by compute_single_side_patterns)
    to produce a human-readable insight for the current match's odds+stats.

    Returns a dict:
      {
        "available": bool,     # True only if total_booked ≥ INSIGHT_MIN_BOOKINGS
        "signal": "1"|"X"|"2"|None,  # dominant outcome across the 3 sides
        "confidence_boost": float,   # 0..1 → analyser adds this to its home/draw/away score
        "insights": [str, ...],      # human-readable lines to append to rationale
      }

    Below the INSIGHT_MIN_BOOKINGS threshold, returns {"available": False, ...}
    so the bot behaves exactly as before the KB was mature.
    """
    insight = {"available": False, "signal": None,
               "confidence_boost": 0.0, "insights": []}

    if total_booked is None:
        total_booked = int(params.get("total_booked", 0) or 0)

    if total_booked < INSIGHT_MIN_BOOKINGS:
        return insight

    single_patterns = params.get("single_odd_patterns", {}) or {}
    if not single_patterns:
        return insight

    insight["available"] = True

    # ---- Look up each side's bucket for this market ----
    votes = {"1": 0.0, "X": 0.0, "2": 0.0}
    per_side_lines = []
    for side, odd_v in (("home", ft_1), ("draw", ft_x), ("away", ft_2)):
        b = bucket_odd(odd_v)
        if not b:
            continue
        key = f"{side}_{b}_{market}"
        p = single_patterns.get(key)
        if not p or p.get("total", 0) < INSIGHT_MIN_BUCKET:
            continue
        dom = p.get("dominant_outcome")
        rate = float(p.get("bayes_dominant_rate") or p.get("dominant_rate") or 0)
        wins_key = {"1": "wins_home", "X": "wins_draw", "2": "wins_away"}[dom]
        wins_n = p.get(wins_key, 0)
        line = (f"SportyBet offered {b} on {side} in {market} {p['total']} times; "
                f"outcome was {dom} in {rate*100:.0f}% ({wins_n}/{p['total']}).")
        per_side_lines.append(line)
        if dom in votes:
            # Weight the vote by (sample size ratio) × (dominance strength)
            votes[dom] += rate * min(1.0, p["total"] / 40.0)

    if not per_side_lines:
        return insight

    insight["insights"].extend(per_side_lines)

    # ---- Merge to a single-signal recommendation ----
    winner, top = max(votes.items(), key=lambda kv: kv[1])
    if top > 0:
        insight["signal"] = winner
        insight["confidence_boost"] = round(min(0.35, top * 0.4), 3)

    # ---- Also consult refined sub-patterns tied to the dominant side ----
    refined_all = params.get("single_odd_refinements", {}) or {}
    dominant_side = None
    if insight["signal"] == "1": dominant_side = "home"
    elif insight["signal"] == "2": dominant_side = "away"
    elif insight["signal"] == "X": dominant_side = "draw"

    if dominant_side:
        b = bucket_odd({"home": ft_1, "draw": ft_x, "away": ft_2}[dominant_side])
        rk = f"{dominant_side}_{b}_{market}"
        for r in refined_all.get(rk, []):
            # Check if h2h_stats meets the condition (best-effort match by feature name)
            if _stats_meet_refinement(h2h_stats, r):
                insight["insights"].append(
                    f"↳ REFINED: when {r['condition']}, "
                    f"outcome {r['dominant_outcome']} occurred {r['dominant_rate']*100:.0f}% "
                    f"({r['wins_home']}H / {r['wins_draw']}D / {r['wins_away']}A of {r['total']})."
                )
                insight["confidence_boost"] = round(
                    min(0.5, insight["confidence_boost"] + 0.15), 3
                )

    return insight


def _stats_meet_refinement(h2h_stats, refinement):
    """
    Check whether the current h2h_stats dict satisfies the refinement's
    stat-feature condition.  Best-effort mapping between decision-log column
    names and h2h_stats keys.
    """
    if not h2h_stats:
        return False
    feature = refinement.get("feature", "")
    condition = str(refinement.get("condition", ""))

    # Map decision-log column → h2h_stats key
    feature_map = {
        "WP_HOME":            h2h_stats.get("win_prob_home_pct"),
        "WP_DRAW":            h2h_stats.get("win_prob_draw_pct"),
        "WP_AWAY":            h2h_stats.get("win_prob_away_pct"),
        "HOME_FORM_WINS":     str(h2h_stats.get("home_form_last5", "")).count("W"),
        "AWAY_FORM_WINS":     str(h2h_stats.get("away_form_last5", "")).count("W"),
        "HOME_WIN_PCT_H2H":   (h2h_stats.get("home_wins", 0) /
                               max(h2h_stats.get("total_meetings", 1), 1)),
        "AWAY_WIN_PCT_H2H":   (h2h_stats.get("away_wins", 0) /
                               max(h2h_stats.get("total_meetings", 1), 1)),
        "HOME_BTTS_PCT":      h2h_stats.get("home_btts_pct") or h2h_stats.get("hth_btts_pct"),
        "HOME_OVER25_PCT":    h2h_stats.get("home_over25_pct") or h2h_stats.get("hth_over_25_pct"),
    }
    val = feature_map.get(feature)
    if val is None:
        return False
    val_f = _num(val)

    # Very simple predicate parser — recognise "≥ N", "< N", "N–M"
    import re as _re
    m = _re.search(r"≥\s*([\-\d.]+)", condition)
    if m:
        return val_f >= float(m.group(1))
    m = _re.search(r"<\s*([\-\d.]+)", condition)
    if m:
        return val_f < float(m.group(1))
    m = _re.search(r"(\d+)\s*[–-]\s*(\d+)", condition)
    if m:
        return float(m.group(1)) <= val_f <= float(m.group(2))
    return False


def required_win_rate(total_booked):
    """
    Progressive tightening: the more the bot has booked, the higher the
    minimum win rate required to approve a new match.
    
    0-20  booked → 50%
    20-50 booked → 60%
    50-80 booked → 75%
    80-100+      → 90% (expert level)
    """
    if total_booked < 20:
        return 0.50
    elif total_booked < 50:
        return 0.60
    elif total_booked < 80:
        return 0.75
    else:
        return 0.90

def required_confidence(total_booked):
    """
    Minimum confidence (Bayesian reliability) needed.
    Small samples are less trusted.
    """
    if total_booked < 20:
        return 0.30
    elif total_booked < 50:
        return 0.50
    elif total_booked < 80:
        return 0.65
    else:
        return 0.80

def best_pattern_for_match(patterns, ft_1, ft_x, ft_2, market, outcome, total_booked):
    """
    Given a match's odds + proposed prediction, find the best matching pattern.
    Returns (pattern_dict, meets_expert_threshold) or (None, False).
    """
    sig = odds_signature(ft_1, ft_x, ft_2)
    pk_exact = f"{sig}|{market}|{outcome}"

    req_wr = required_win_rate(total_booked)
    req_conf = required_confidence(total_booked)

    candidates = []

    # 1. Exact odds + market + outcome match
    if pk_exact in patterns:
        p = patterns[pk_exact]
        candidates.append((p["bayes_win_rate"], p["confidence"], p["total"], p))

    # 2. Same odds, same outcome but different market (e.g. HT_1X2 vs 1X2)
    for pk, p in patterns.items():
        if pk == pk_exact:
            continue
        if p["odds_signature"] == sig and p["outcome"] == outcome:
            candidates.append((p["bayes_win_rate"], p["confidence"], p["total"], p))

    if not candidates:
        return None, False

    # Pick the candidate with highest confidence-weighted win rate
    def score(c):
        bayes_wr, conf, n, _ = c
        return bayes_wr * conf
    candidates.sort(key=score, reverse=True)
    best = candidates[0]
    best_p = best[3]

    meets = (best_p["bayes_win_rate"] >= req_wr and best_p["confidence"] >= req_conf)
    return best_p, meets

def update_settled_results():
    """Copy actual results from h2h_new.csv into decision_log.csv."""
    log = load_decision_log()
    if log.empty:
        return 0
    h2n_path = profile_analyzer.H2H_NEW_PATH
    if not os.path.exists(h2n_path):
        return 0
    try:
        h2n = pd.read_csv(h2n_path)
    except:
        return 0
    updated = 0
    for _, hr in h2n.iterrows():
        code = str(hr.get('BOOKING_CODE', '')).strip()
        actual = str(hr.get('ACTUAL_RESULT', '')).strip()
        if not code or not actual:
            continue
        mask = (log['BOOKING_CODE'] == code) & ((log['ACTUAL_RESULT'].isna()) | (log['ACTUAL_RESULT'] == ''))
        if mask.any():
            log.loc[mask, 'ACTUAL_RESULT'] = actual
            log.loc[mask, 'WAS_CORRECT'] = log.loc[mask, 'PREDICTED'] == actual
            updated += mask.sum()
    if updated > 0:
        log.to_csv(profile_analyzer.DECISION_LOG_PATH, index=False)
    return updated

def export_certified_patterns(patterns, total_booked):
    """Return only patterns that meet expert-level criteria."""
    req_wr = required_win_rate(total_booked)
    req_conf = required_confidence(total_booked)
    certified = {}
    for pk, p in patterns.items():
        if p["bayes_win_rate"] >= req_wr and p["confidence"] >= req_conf:
            certified[pk] = p
    return certified

def retune():
    """Main entry: update settled results, compute patterns, save parameters."""
    print("\n[LearningEngine] Running self-learning cycle...")

    updated = update_settled_results()
    print(f"[LearningEngine] Synced {updated} settled results into decision log.")

    df = load_decision_log()
    if df.empty:
        print("[LearningEngine] Decision log empty. Skipping.")
        return

    settled = df[df['ACTUAL_RESULT'].notna() & (df['ACTUAL_RESULT'] != '')].copy()
    total_settled = len(settled)
    print(f"[LearningEngine] Total settled entries: {total_settled}")

    patterns, total_booked, overall_wr = compute_patterns(settled)
    print(f"[LearningEngine] Booked & settled: {total_booked}, Win rate: {overall_wr*100:.1f}%")
    print(f"[LearningEngine] Distinct patterns learned: {len(patterns)}")

    req_wr = required_win_rate(total_booked)
    req_conf = required_confidence(total_booked)
    certified = export_certified_patterns(patterns, total_booked)
    print(f"[LearningEngine] Expert-level patterns (≥{req_wr*100:.0f}% wr, ≥{req_conf*100:.0f}% conf): {len(certified)}")

    if certified:
        print("[LearningEngine] Certified patterns:")
        for pk, p in sorted(certified.items(), key=lambda x: -x[1]["bayes_win_rate"]):
            print(f"  {p['odds_signature']} | {p['market']} → {p['outcome']}: "
                  f"{p['bayes_win_rate']*100:.0f}% bayes ({p['wins']}/{p['total']}) "
                  f"conf {p['confidence']*100:.0f}%")
    elif patterns:
        print("[LearningEngine] Top patterns (not yet certified):")
        for pk, p in sorted(patterns.items(), key=lambda x: -x[1]["bayes_win_rate"])[:5]:
            print(f"  {p['odds_signature']} | {p['market']} → {p['outcome']}: "
                  f"{p['bayes_win_rate']*100:.0f}% bayes ({p['wins']}/{p['total']})")

    # ---- Intelligent pattern recognition layer ----
    single_patterns = compute_single_side_patterns(settled)
    print(f"[LearningEngine] Single-side buckets learned: {len(single_patterns)}")
    if total_booked >= INSIGHT_MIN_BOOKINGS and single_patterns:
        print(f"[LearningEngine] Top single-side signals:")
        for k, sp in sorted(single_patterns.items(),
                             key=lambda kv: -kv[1]["dominant_rate"])[:5]:
            if sp["total"] >= INSIGHT_MIN_BUCKET:
                print(f"  {sp['side']:5s} @ {sp['bucket']} [{sp['market']}]: "
                      f"outcome {sp['dominant_outcome']} in "
                      f"{sp['dominant_rate']*100:.0f}% "
                      f"({sp['wins_home']}H/{sp['wins_draw']}D/{sp['wins_away']}A of {sp['total']})")

    # Refine only the buckets that reached the sample-size threshold
    refinements = {}
    if total_booked >= INSIGHT_MIN_BOOKINGS:
        for k, sp in single_patterns.items():
            if sp["total"] < INSIGHT_MIN_BUCKET:
                continue
            r = refine_pattern_by_stats(settled, sp["side"], sp["bucket"], sp["market"])
            if r:
                refinements[k] = r

    # Save everything
    params = profile_analyzer.load_learned_params()
    params["total_settled"] = total_settled
    params["total_booked"] = total_booked
    params["overall_win_rate"] = round(overall_wr, 4)
    params["patterns"] = {k: {
        "odds_signature": v["odds_signature"],
        "market": v["market"],
        "outcome": v["outcome"],
        "total": v["total"],
        "wins": v["wins"],
        "bayes_win_rate": v["bayes_win_rate"],
        "confidence": v["confidence"],
    } for k, v in patterns.items()}
    params["certified_patterns"] = list(certified.keys())
    params["required_win_rate"] = req_wr
    params["required_confidence"] = req_conf
    params["last_tune_date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params["total_patterns"] = len(patterns)
    params["total_certified"] = len(certified)
    # New: intelligent pattern recognition
    params["single_odd_patterns"]     = single_patterns
    params["single_odd_refinements"]  = refinements
    params["insight_layer_active"]    = total_booked >= INSIGHT_MIN_BOOKINGS
    params["insight_min_bookings"]    = INSIGHT_MIN_BOOKINGS

    profile_analyzer.save_learned_params(params)
    print(f"[LearningEngine] Learned params saved. "
          f"Next milestone: {max(0, 20 - total_booked)} more bookings → tighter thresholds.")
    return params

if __name__ == "__main__":
    retune()
