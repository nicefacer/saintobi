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

def load_decision_log():
    path = profile_analyzer.DECISION_LOG_PATH
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except Exception as e:
        print(f"[LearningEngine] Could not read decision log: {e}")
        return pd.DataFrame()

def odds_signature(ft_1, ft_x, ft_2):
    """Normalise odds to a canonical signature string."""
    try:
        return f"{float(ft_1):.2f}/{float(ft_x):.2f}/{float(ft_2):.2f}"
    except:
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

    profile_analyzer.save_learned_params(params)
    print(f"[LearningEngine] Learned params saved. "
          f"Next milestone: {max(0, 20 - total_booked)} more bookings → tighter thresholds.")
    return params

if __name__ == "__main__":
    retune()
