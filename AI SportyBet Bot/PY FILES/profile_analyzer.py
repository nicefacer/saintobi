import os
import json
import pandas as pd
import numpy as np

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_DIR = os.path.join(BASE_DIR, 'CSV FILES')
WINNING_PROFILES_PATH = os.path.join(CSV_DIR, 'winning_profiles.csv')
LOSING_PROFILES_PATH = os.path.join(CSV_DIR, 'losing_profiles.csv')
TEAM_MEMORY_PATH = os.path.join(CSV_DIR, 'team_memory.json')
H2H_DATA_PATH = os.path.join(CSV_DIR, 'h2h_data.csv')
H2H_NEW_PATH = os.path.join(CSV_DIR, 'h2h_new.csv')
ODDS_SNAPSHOTS_PATH = os.path.join(CSV_DIR, 'odds_snapshots.csv')
DECISION_LOG_PATH = os.path.join(CSV_DIR, 'decision_log.csv')
LEARNED_PARAMS_PATH = os.path.join(CSV_DIR, 'learned_params.json')
PREDICTIONS_PENDING_PATH = os.path.join(CSV_DIR, 'predictions_pending.csv')

os.makedirs(CSV_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Learned parameters (dynamic thresholds from learning engine)
# ---------------------------------------------------------------------------
_learned_params = None

def load_learned_params():
    global _learned_params
    if _learned_params is not None:
        return _learned_params
    defaults = {
        "confidence_threshold_fallback": 0.35,
        "confidence_threshold_profile": 0.75,
        "profile_similarity_threshold": 0.75,
        "feature_weights": {
            "h2h_ratio": 0.35,
            "win_probability": 0.25,
            "form": 0.20,
            "goal_stats": 0.10,
            "league_pos": 0.10
        },
        "min_samples_before_tune": 20,
        "last_tune_date": "",
        "total_settled": 0,
        "win_rate": 0.0,
        "optimal_thresholds_history": []
    }
    if os.path.exists(LEARNED_PARAMS_PATH):
        try:
            with open(LEARNED_PARAMS_PATH, 'r', encoding='utf-8') as f:
                saved = json.load(f)
                defaults.update(saved)
        except Exception:
            pass
    _learned_params = defaults
    return defaults

def save_learned_params(params):
    global _learned_params
    _learned_params = params
    try:
        with open(LEARNED_PARAMS_PATH, 'w', encoding='utf-8') as f:
            json.dump(params, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[Params Error] Could not save learned params: {e}")

# ---------------------------------------------------------------------------
# Decision Log – record every prediction attempt for later ML analysis
# ---------------------------------------------------------------------------
def log_decision(entry):
    df_new = pd.DataFrame([entry])
    if os.path.exists(DECISION_LOG_PATH):
        try:
            df_old = pd.read_csv(DECISION_LOG_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(DECISION_LOG_PATH, index=False)
        except Exception as e:
            print(f"[DecisionLog Error] {e}")
    else:
        df_new.to_csv(DECISION_LOG_PATH, index=False)

# ---------------------------------------------------------------------------
# Team Memory (JSON) – lightweight key-value store for quick lookups
# ---------------------------------------------------------------------------
def load_json_memory():
    if os.path.exists(TEAM_MEMORY_PATH):
        try:
            with open(TEAM_MEMORY_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"[Memory Error] Could not read team memory: {e}")
    return {}

def save_json_memory(memory):
    try:
        with open(TEAM_MEMORY_PATH, 'w', encoding='utf-8') as f:
            json.dump(memory, f, indent=4, ensure_ascii=False)
    except Exception as e:
        print(f"[Memory Error] Could not write team memory: {e}")

def update_team_memory(home_team, away_team, h2h_data):
    memory = load_json_memory()
    key = f"{home_team} vs {away_team}".lower()
    entry = {
        "home_team": home_team,
        "away_team": away_team,
        "total_meetings": h2h_data.get("total_meetings", 0),
        "home_wins": h2h_data.get("home_wins", 0),
        "draws": h2h_data.get("draws", 0),
        "away_wins": h2h_data.get("away_wins", 0),
        "home_goals": h2h_data.get("home_goals", 0),
        "away_goals": h2h_data.get("away_goals", 0),
        "home_form": h2h_data.get("home_form", ""),
        "away_form": h2h_data.get("away_form", ""),
        "home_league_pos": h2h_data.get("home_league_pos", ""),
        "away_league_pos": h2h_data.get("away_league_pos", ""),
        "home_avg_goals_scored": h2h_data.get("home_avg_goals_scored", 0),
        "away_avg_goals_scored": h2h_data.get("away_avg_goals_scored", 0),
        "home_win_prob": h2h_data.get("home_win_prob", 0),
        "draw_prob": h2h_data.get("draw_prob", 0),
        "away_win_prob": h2h_data.get("away_win_prob", 0),
        "home_btts_pct": h2h_data.get("home_btts_pct", 0),
        "away_btts_pct": h2h_data.get("away_btts_pct", 0),
        "home_over25_pct": h2h_data.get("home_over25_pct", 0),
        "away_over25_pct": h2h_data.get("away_over25_pct", 0),
        "home_ht_win_pct": h2h_data.get("home_ht_win_pct", 0),
        "away_ht_win_pct": h2h_data.get("away_ht_win_pct", 0),
        "home_fts_pct": h2h_data.get("home_fts_pct", 0),
        "away_fts_pct": h2h_data.get("away_fts_pct", 0),
        "last_updated": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    memory[key] = entry
    save_json_memory(memory)

def get_team_memory(home_team, away_team):
    memory = load_json_memory()
    key = f"{home_team} vs {away_team}".lower()
    reverse_key = f"{away_team} vs {home_team}".lower()
    if key in memory:
        return memory[key]
    elif reverse_key in memory:
        rev = memory[reverse_key]
        return {
            "home_team": home_team,
            "away_team": away_team,
            "total_meetings": rev["total_meetings"],
            "home_wins": rev["away_wins"],
            "draws": rev["draws"],
            "away_wins": rev["home_wins"],
            "home_goals": rev["away_goals"],
            "away_goals": rev["home_goals"],
            "home_form": rev.get("away_form", ""),
            "away_form": rev.get("home_form", ""),
            "home_league_pos": rev.get("away_league_pos", ""),
            "away_league_pos": rev.get("home_league_pos", ""),
            "home_avg_goals_scored": rev.get("away_avg_goals_scored", 0),
            "away_avg_goals_scored": rev.get("home_avg_goals_scored", 0),
            "home_win_prob": rev.get("away_win_prob", 0),
            "draw_prob": rev.get("draw_prob", 0),
            "away_win_prob": rev.get("home_win_prob", 0),
            "last_updated": rev["last_updated"]
        }
    return None

# ---------------------------------------------------------------------------
# Odds Validation
# ---------------------------------------------------------------------------
X_ODDS_VALUES = [2.85, 3.00, 3.50, 3.60, 3.90, 4.00]
X_ODDS_TOLERANCE = 0.03

def validate_odds(ft_1, ft_x, ft_2):
    try:
        ft_1 = float(ft_1)
        ft_x = float(ft_x)
        ft_2 = float(ft_2)
    except (ValueError, TypeError):
        return {"valid": False, "reason": "Invalid odd format"}

    # Exception odds: specific home-odd values that bypass standard range checks
    if abs(ft_1 - 1.44) <= 0.02:
        return {"valid": True, "type": "exception_1.44", "prediction": "1"}
    if abs(ft_1 - 1.88) <= 0.02:
        return {"valid": True, "type": "exception_1.88", "prediction": "X"}
    if abs(ft_1 - 1.99) <= 0.02:
        return {"valid": True, "type": "exception_1.99", "prediction": None}

    # Home and away must be in 2.05-6.50
    if not (2.05 <= ft_1 <= 6.50 and 2.05 <= ft_2 <= 6.50):
        return {"valid": False, "reason": f"Home/away outside 2.05-6.50 (H={ft_1}, A={ft_2})"}

    # Draw must be one of the accepted values (within tolerance)
    x_matches = any(abs(ft_x - v) <= X_ODDS_TOLERANCE for v in X_ODDS_VALUES)
    if not x_matches:
        return {"valid": False, "reason": f"Draw {ft_x} not in accepted list {X_ODDS_VALUES}"}

    return {"valid": True, "type": "standard", "prediction": None}

def validate_ht_odds(ht_1, ht_2):
    """Check if Halftime odds qualify for HT analysis (both sides in 2.05-6.50)."""
    if ht_1 is None or ht_2 is None:
        return False
    try:
        return (2.05 <= float(ht_1) <= 6.50) and (2.05 <= float(ht_2) <= 6.50)
    except (ValueError, TypeError):
        return False

# ---------------------------------------------------------------------------
# Profile persistence (winning / losing)
# ---------------------------------------------------------------------------
def load_profiles(won=True):
    path = WINNING_PROFILES_PATH if won else LOSING_PROFILES_PATH
    if os.path.exists(path):
        try:
            return pd.read_csv(path)
        except Exception as e:
            print(f"[Profile Error] Failed to load profiles from {path}: {e}")
    return pd.DataFrame()

def save_profile(profile_data, won=True):
    path = WINNING_PROFILES_PATH if won else LOSING_PROFILES_PATH
    df_new = pd.DataFrame([profile_data])
    if os.path.exists(path):
        try:
            df_old = pd.read_csv(path)
            dup_cols = ['HOME_TEAM', 'AWAY_TEAM', 'FT_ODDS_1', 'FT_ODDS_X', 'FT_ODDS_2']
            if all(c in df_old.columns for c in dup_cols):
                matching_rows = df_old[
                    (df_old['HOME_TEAM'] == profile_data['HOME_TEAM']) &
                    (df_old['AWAY_TEAM'] == profile_data['AWAY_TEAM']) &
                    (df_old['FT_ODDS_1'] == profile_data['FT_ODDS_1']) &
                    (df_old['FT_ODDS_X'] == profile_data['FT_ODDS_X']) &
                    (df_old['FT_ODDS_2'] == profile_data['FT_ODDS_2'])
                ]
                if not matching_rows.empty:
                    return
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(path, index=False)
        except Exception as e:
            print(f"[Profile Error] Failed to save profile: {e}")
    else:
        df_new.to_csv(path, index=False)

# ---------------------------------------------------------------------------
# H2H DATA – stores the full H2H tab data at booking time
# ---------------------------------------------------------------------------
def save_h2h_snapshot(home_team, away_team, h2h, booking_code, kickoff_time):
    today_str = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    row = {
        "DATE": today_str,
        "HOME_TEAM": home_team,
        "AWAY_TEAM": away_team,
        "KICKOFF_TIME": kickoff_time,
        "BOOKING_CODE": booking_code,
        # H2H Tab – previous meetings
        "TOTAL_MEETINGS": h2h.get("total_meetings", 0),
        "HOME_WINS": h2h.get("home_wins", 0),
        "DRAWS": h2h.get("draws", 0),
        "AWAY_WINS": h2h.get("away_wins", 0),
        "HOME_GOALS": h2h.get("home_goals", 0),
        "AWAY_GOALS": h2h.get("away_goals", 0),
        "HIGHEST_HOME_WIN": h2h.get("highest_home_win", ""),
        "HOME_AVG_PTS": h2h.get("home_avg_pts", 0),
        "AWAY_AVG_PTS": h2h.get("away_avg_pts", 0),
        "HOME_AVG_GOALS_SCORED": h2h.get("home_avg_goals_scored", 0),
        "AWAY_AVG_GOALS_SCORED": h2h.get("away_avg_goals_scored", 0),
        # H2H Tab – form
        "HOME_LEAGUE_POS": h2h.get("home_league_pos", ""),
        "AWAY_LEAGUE_POS": h2h.get("away_league_pos", ""),
        "HOME_FORM_PCT": h2h.get("home_form_pct", 0),
        "AWAY_FORM_PCT": h2h.get("away_form_pct", 0),
        "HOME_FORM_LAST5": h2h.get("home_form_last5", ""),
        "AWAY_FORM_LAST5": h2h.get("away_form_last5", ""),
        # H2H(new) Tab – season averages & percentages
        "SEASON_HOME_GOALS_AVG": h2h.get("season_home_goals_avg", 0),
        "SEASON_AWAY_GOALS_AVG": h2h.get("season_away_goals_avg", 0),
        "HOME_BTTS_PCT": h2h.get("home_btts_pct", 0),
        "AWAY_BTTS_PCT": h2h.get("away_btts_pct", 0),
        "HOME_OVER15_PCT": h2h.get("home_over15_pct", 0),
        "AWAY_OVER15_PCT": h2h.get("away_over15_pct", 0),
        "HOME_OVER25_PCT": h2h.get("home_over25_pct", 0),
        "AWAY_OVER25_PCT": h2h.get("away_over25_pct", 0),
        "HOME_HT_OVER05_PCT": h2h.get("home_ht_over05_pct", 0),
        "AWAY_HT_OVER05_PCT": h2h.get("away_ht_over05_pct", 0),
        "HOME_HT_OVER15_PCT": h2h.get("home_ht_over15_pct", 0),
        "AWAY_HT_OVER15_PCT": h2h.get("away_ht_over15_pct", 0),
        "HOME_WIN_PROB": h2h.get("home_win_prob", 0),
        "DRAW_PROB": h2h.get("draw_prob", 0),
        "AWAY_WIN_PROB": h2h.get("away_win_prob", 0),
        # Team-specific detailed stats
        "HOME_MP": h2h.get("home_mp", 0),
        "HOME_PTS": h2h.get("home_pts", 0),
        "HOME_WIN_PCT": h2h.get("home_win_pct", 0),
        "HOME_HT_WIN_PCT": h2h.get("home_ht_win_pct", 0),
        "HOME_FTS_PCT": h2h.get("home_fts_pct", 0),
        "HOME_CS_PCT": h2h.get("home_cs_pct", 0),
        "HOME_TOTAL_GOALS": h2h.get("home_total_goals", 0),
        "HOME_AVG_GOALS_CONCEDED": h2h.get("home_avg_goals_conceded", 0),
        "HOME_YELLOW_CARDS": h2h.get("home_yellow_cards", 0),
        "HOME_TOTAL_CARDS": h2h.get("home_total_cards", 0),
        "AWAY_MP": h2h.get("away_mp", 0),
        "AWAY_PTS": h2h.get("away_pts", 0),
        "AWAY_WIN_PCT": h2h.get("away_win_pct", 0),
        "AWAY_HT_WIN_PCT": h2h.get("away_ht_win_pct", 0),
        "AWAY_FTS_PCT": h2h.get("away_fts_pct", 0),
        "AWAY_CS_PCT": h2h.get("away_cs_pct", 0),
        "AWAY_TOTAL_GOALS": h2h.get("away_total_goals", 0),
        "AWAY_AVG_GOALS_CONCEDED": h2h.get("away_avg_goals_conceded", 0),
        "AWAY_YELLOW_CARDS": h2h.get("away_yellow_cards", 0),
        "AWAY_TOTAL_CARDS": h2h.get("away_total_cards", 0),
        # Win probability from H2H(new) tab
        "WIN_PROB_HOME_PCT": h2h.get("win_prob_home_pct", 0),
        "WIN_PROB_DRAW_PCT": h2h.get("win_prob_draw_pct", 0),
        "WIN_PROB_AWAY_PCT": h2h.get("win_prob_away_pct", 0),
    }
    df_new = pd.DataFrame([row])
    if os.path.exists(H2H_DATA_PATH):
        try:
            df_old = pd.read_csv(H2H_DATA_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(H2H_DATA_PATH, index=False)
        except Exception as e:
            print(f"[H2H Error] Failed to save H2H snapshot: {e}")
    else:
        df_new.to_csv(H2H_DATA_PATH, index=False)

# ---------------------------------------------------------------------------
# H2H NEW – stores updated H2H after settlement (old stats + actual result)
# ---------------------------------------------------------------------------
def save_h2h_new(home_team, away_team, h2h, actual_result, booking_code):
    today_str = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    prev_total = h2h.get("total_meetings", 0)
    prev_hw = h2h.get("home_wins", 0)
    prev_dr = h2h.get("draws", 0)
    prev_aw = h2h.get("away_wins", 0)
    new_total = prev_total + 1
    new_hw = prev_hw + (1 if actual_result == "1" else 0)
    new_dr = prev_dr + (1 if actual_result == "X" else 0)
    new_aw = prev_aw + (1 if actual_result == "2" else 0)

    row = {
        "DATE": today_str,
        "HOME_TEAM": home_team,
        "AWAY_TEAM": away_team,
        "BOOKING_CODE": booking_code,
        "ACTUAL_RESULT": actual_result,
        # Previous H2H
        "PREV_TOTAL": prev_total,
        "PREV_HOME_WINS": prev_hw,
        "PREV_DRAWS": prev_dr,
        "PREV_AWAY_WINS": prev_aw,
        # Updated H2H
        "NEW_TOTAL": new_total,
        "NEW_HOME_WINS": new_hw,
        "NEW_DRAWS": new_dr,
        "NEW_AWAY_WINS": new_aw,
        # Form & position at settlement
        "HOME_LEAGUE_POS": h2h.get("home_league_pos", ""),
        "AWAY_LEAGUE_POS": h2h.get("away_league_pos", ""),
        "HOME_FORM_LAST5": h2h.get("home_form_last5", ""),
        "AWAY_FORM_LAST5": h2h.get("away_form_last5", ""),
        "HOME_WIN_PROB": h2h.get("home_win_prob", 0),
        "DRAW_PROB": h2h.get("draw_prob", 0),
        "AWAY_WIN_PROB": h2h.get("away_win_prob", 0),
        "HOME_BTTS_PCT": h2h.get("home_btts_pct", 0),
        "AWAY_BTTS_PCT": h2h.get("away_btts_pct", 0),
        "HOME_OVER25_PCT": h2h.get("home_over25_pct", 0),
        "AWAY_OVER25_PCT": h2h.get("away_over25_pct", 0),
    }
    df_new = pd.DataFrame([row])
    if os.path.exists(H2H_NEW_PATH):
        try:
            df_old = pd.read_csv(H2H_NEW_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(H2H_NEW_PATH, index=False)
        except Exception as e:
            print(f"[H2H New Error] Failed to save updated H2H: {e}")
    else:
        df_new.to_csv(H2H_NEW_PATH, index=False)

# ---------------------------------------------------------------------------
# ODDS SNAPSHOTS – all market odds at booking time
# ---------------------------------------------------------------------------
def save_odds_snapshot(match_data):
    row = {
        "DATE": match_data.get("date", pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")),
        "HOME_TEAM": match_data.get("home_team", ""),
        "AWAY_TEAM": match_data.get("away_team", ""),
        "FT_1": match_data.get("ft_1"),
        "FT_X": match_data.get("ft_x"),
        "FT_2": match_data.get("ft_2"),
        "DC_1X": match_data.get("dc_1x"),
        "DC_12": match_data.get("dc_12"),
        "DC_X2": match_data.get("dc_x2"),
        "HT_1X2_1": match_data.get("ht_1"),
        "HT_1X2_X": match_data.get("ht_x"),
        "HT_1X2_2": match_data.get("ht_2"),
        "KICKOFF_TIME": match_data.get("kickoff_time", ""),
        "BOOKING_CODE": match_data.get("booking_code", ""),
        "SELECTED_MARKET": match_data.get("market", ""),
        "SELECTED_PREDICTION": match_data.get("prediction", ""),
        "SELECTED_ODDS": match_data.get("odds", "")
    }
    htft = match_data.get("htft")
    if htft:
        for k, v in [("1_1","HTFT_1_1"),("1_x","HTFT_1_X"),("1_2","HTFT_1_2"),
                      ("x_1","HTFT_X_1"),("x_x","HTFT_X_X"),("x_2","HTFT_X_2"),
                      ("2_1","HTFT_2_1"),("2_x","HTFT_2_X"),("2_2","HTFT_2_2")]:
            row[v] = htft.get(k)
    else:
        for col in ["HTFT_1_1","HTFT_1_X","HTFT_1_2","HTFT_X_1","HTFT_X_X","HTFT_X_2","HTFT_2_1","HTFT_2_X","HTFT_2_2"]:
            row[col] = None

    df_new = pd.DataFrame([row])
    if os.path.exists(ODDS_SNAPSHOTS_PATH):
        try:
            df_old = pd.read_csv(ODDS_SNAPSHOTS_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(ODDS_SNAPSHOTS_PATH, index=False)
        except Exception as e:
            print(f"[OddsSnapshot Error] Failed to save odds snapshot: {e}")
    else:
        df_new.to_csv(ODDS_SNAPSHOTS_PATH, index=False)

# ---------------------------------------------------------------------------
# Loss Reason Research
# ---------------------------------------------------------------------------
def analyze_loss_reason(home_team, away_team, h2h, ft_odds, actual_result, predicted_result):
    reasons = []
    # Check form contrast
    home_form = h2h.get("home_form_last5", "")
    away_form = h2h.get("away_form_last5", "")
    home_wins_in_form = home_form.count("W")
    away_wins_in_form = away_form.count("W")
    if predicted_result == "1" and actual_result != "1":
        if away_wins_in_form >= 3:
            reasons.append("Away team had strong recent form despite H2H indicating home win")
        if h2h.get("away_win_prob", 0) > 30:
            reasons.append("Win probability model gave away team significant chance")
    if predicted_result == "2" and actual_result != "2":
        if home_wins_in_form >= 3:
            reasons.append("Home team had strong recent form despite H2H indicating away win")
    if predicted_result == "X" and actual_result != "X":
        if h2h.get("home_win_prob", 0) > 45 or h2h.get("away_win_prob", 0) > 45:
            reasons.append("Win probability heavily favored one side, draw was unlikely")
    # BTTS failure analysis
    home_btts = h2h.get("home_btts_pct", 50)
    away_btts = h2h.get("away_btts_pct", 50)
    if home_btts < 35 or away_btts < 35:
        reasons.append("One of the teams has low BTTS rate, goal-scoring matchup was overestimated")
    # Over/under analysis
    home_over25 = h2h.get("home_over25_pct", 50)
    away_over25 = h2h.get("away_over25_pct", 50)
    if home_over25 < 40 and away_over25 < 40:
        reasons.append("Both teams have low over 2.5 rates, defensive match expected")
    if not reasons:
        reasons.append("Standard tactical upset or unexpected squad rotation/injury")
    return "; ".join(reasons)

# ---------------------------------------------------------------------------
# MAIN ANALYSIS ENGINE – uses dynamically learned parameters
# ---------------------------------------------------------------------------
def analyze_and_predict(home_team, away_team, ft_odds, ht_odds, h2h_stats, odds_analysis=None, booking_code=None):
    ft_1, ft_x, ft_2 = ft_odds
    ht_1, ht_x, ht_2 = ht_odds if ht_odds else (None, None, None)
    now_str = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")

    # Load learned parameters
    params = load_learned_params()
    fw = params["feature_weights"]
    conf_fallback = params["confidence_threshold_fallback"]
    conf_profile = params["confidence_threshold_profile"]
    sim_threshold = params["profile_similarity_threshold"]

    validation = validate_odds(ft_1, ft_x, ft_2)
    if not validation["valid"]:
        return None, f"Odds validation failed: {validation.get('reason')}"

    meetings = h2h_stats.get("total_meetings", 0)
    # Allow odds-only predictions when H2H data is unavailable
    if meetings <= 1:
        print(f"  Limited H2H data ({meetings} meetings), using odds-only analysis")

    update_team_memory(home_team, away_team, h2h_stats)
    winning_df = load_profiles(won=True)
    losing_df = load_profiles(won=False)

    # Feature extraction
    home_win_pct = h2h_stats.get("home_wins", 0) / meetings if meetings > 0 else 0
    away_win_pct = h2h_stats.get("away_wins", 0) / meetings if meetings > 0 else 0
    draw_pct = h2h_stats.get("draws", 0) / meetings if meetings > 0 else 0

    wp_home = h2h_stats.get("win_prob_home_pct", 50)
    wp_draw = h2h_stats.get("win_prob_draw_pct", 25)
    wp_away = h2h_stats.get("win_prob_away_pct", 25)

    home_form_last5 = h2h_stats.get("home_form_last5", "")
    away_form_last5 = h2h_stats.get("away_form_last5", "")
    home_form_wins = home_form_last5.count("W")
    away_form_wins = away_form_last5.count("W")
    home_form_losses = home_form_last5.count("L")
    away_form_losses = away_form_last5.count("L")

    home_pos = h2h_stats.get("home_league_pos", "")
    away_pos = h2h_stats.get("away_league_pos", "")

    home_avg_goals = h2h_stats.get("home_avg_goals_scored", 0)
    away_avg_goals = h2h_stats.get("away_avg_goals_scored", 0)
    home_avg_conceded = h2h_stats.get("home_avg_goals_conceded", 0)
    away_avg_conceded = h2h_stats.get("away_avg_goals_conceded", 0)
    home_btts = h2h_stats.get("home_btts_pct", 50)
    away_btts = h2h_stats.get("away_btts_pct", 50)

    # -- Exception odds (these bypass the scoring system) --
    if validation["type"] == "exception_1.44":
        decision = {"prediction": "1", "market": "1X2", "odds": ft_1, "confidence": 0.95,
                    "rationale": "Special 1.44 home odd exception (Guaranteed Home Win profile)."}
        log_decision(build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h_stats,
                                         validation["type"], decision, None, now_str, booking_code))
        return decision, "Success"

    if validation["type"] == "exception_1.88":
        decision = {"prediction": "X", "market": "1X2", "odds": ft_x, "confidence": 0.85,
                    "rationale": "Special 1.88 home odd exception (Guaranteed Draw profile)."}
        log_decision(build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h_stats,
                                         validation["type"], decision, None, now_str, booking_code))
        return decision, "Success"

    if validation["type"] == "exception_1.99":
        if not winning_df.empty:
            matches_199 = winning_df[winning_df['FT_ODDS_1'] == 1.99]
            if not matches_199.empty:
                best_outcome = matches_199['RESULT'].value_counts().index[0]
                decision = {"prediction": str(best_outcome), "market": "1X2",
                            "odds": ft_1 if str(best_outcome) == '1' else ft_x,
                            "confidence": 0.80,
                            "rationale": f"1.99 resolved to {best_outcome} based on history."}
                log_decision(build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h_stats,
                                                 validation["type"], decision, None, now_str, booking_code))
                return decision, "Success"

        if wp_home >= 50 or (home_win_pct >= 0.50 and wp_home >= 40):
            decision = {"prediction": "1", "market": "1X2", "odds": ft_1, "confidence": 0.75,
                        "rationale": f"1.99 Home Win (H2H {home_win_pct*100:.0f}%, WP {wp_home}%)."}
        elif wp_draw >= 35 or draw_pct >= 0.40:
            decision = {"prediction": "X", "market": "1X2", "odds": ft_x, "confidence": 0.70,
                        "rationale": f"1.99 Draw (WP Draw {wp_draw}%, H2H Draw {draw_pct*100:.0f}%)."}
        else:
            decision = {"prediction": "1", "market": "1X2", "odds": ft_1, "confidence": 0.65,
                        "rationale": "1.99 defaulting to Home Win based on odds structure."}
        log_decision(build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h_stats,
                                         validation["type"], decision, None, now_str, booking_code))
        return decision, "Success"

    # -- Standard odds --
    # Determine the best outcome using scoring
    def compute_raw_scores():
        hs = home_win_pct * fw["h2h_ratio"] * 3 + (wp_home / 100) * fw["win_probability"] * 3
        hs += (home_form_wins / 5) * fw["form"] * 3
        if home_avg_goals > 1.5 and away_avg_conceded > 1.5:
            hs += fw["goal_stats"] * 2
        # Boost score if odds analysis supports home win
        if odds_analysis and "home favored" in odds_analysis.get("overall_odds_logic", ""):
            hs += fw["goal_stats"] * 1.5
        aws = away_win_pct * fw["h2h_ratio"] * 3 + (wp_away / 100) * fw["win_probability"] * 3
        aws += (away_form_wins / 5) * fw["form"] * 3
        if away_avg_goals > 1.5 and home_avg_conceded > 1.5:
            aws += fw["goal_stats"] * 2
        # Boost score if odds analysis supports away win
        if odds_analysis and "away favored" in odds_analysis.get("overall_odds_logic", ""):
            aws += fw["goal_stats"] * 1.5
        ds = draw_pct * fw["h2h_ratio"] * 3 + (wp_draw / 100) * fw["win_probability"] * 3
        ds += ((5 - home_form_wins - home_form_losses) / 5 +
               (5 - away_form_wins - away_form_losses) / 5) * fw["form"] * 0.5
        if home_btts > 55 or away_btts > 55:
            ds += fw["goal_stats"] * 0.5
        # Boost score if odds analysis suggests balanced match
        if odds_analysis and "balanced" in odds_analysis.get("overall_odds_logic", ""):
            ds += fw["goal_stats"] * 0.5
        return hs, aws, ds

    hs, aws, ds = compute_raw_scores()
    total = hs + aws + ds

    decision = None
    skip_reason = None
    predicted_market = "1X2"

    if total == 0:
        skip_reason = "Insufficient data to compute scores."
    else:
        home_conf = hs / total
        away_conf = aws / total
        draw_conf = ds / total
        best_conf = max(home_conf, away_conf, draw_conf)
        best_outcome = "1" if home_conf == best_conf else ("2" if away_conf == best_conf else "X")

        # Check losing trap
        trap_flag = False
        if not losing_df.empty:
            traps = losing_df[(losing_df['RESULT'] == best_outcome) &
                              (np.abs(losing_df['FT_ODDS_1'] - ft_1) < 0.15)]
            if not traps.empty:
                trap_flag = True

        # --- PATTERN-BASED EXPERT SYSTEM ---
        total_booked = params.get("total_booked", 0)
        patterns = params.get("patterns", {})

        # Try to find a matching certified pattern
        best_pattern = None
        pattern_meets_expert = False
        if patterns:
            from learning_engine import best_pattern_for_match
            market = "1X2"
            best_pattern, pattern_meets_expert = best_pattern_for_match(
                patterns, ft_1, ft_x, ft_2, market, best_outcome, total_booked
            )

        if pattern_meets_expert and best_pattern and not trap_flag:
            # Expert pattern found – use it
            pred_odds = ft_1 if best_outcome == '1' else (ft_x if best_outcome == 'X' else ft_2)
            decision = {
                "prediction": best_outcome,
                "market": "1X2",
                "odds": pred_odds,
                "confidence": round(best_pattern["bayes_win_rate"], 2),
                "rationale": (f"Expert pattern: {best_pattern['odds_signature']} → {best_outcome} "
                              f"({best_pattern['bayes_win_rate']*100:.0f}% bayes, "
                              f"{best_pattern['wins']}/{best_pattern['total']} history)")
            }
        elif total_booked >= 80 and not pattern_meets_expert:
            # Expert mode (100+ booked) – only book certified patterns
            if trap_flag:
                skip_reason = "Losing trap avoided (expert mode)."
            else:
                skip_reason = (f"Expert mode: no certified pattern for {ft_1}/{ft_x}/{ft_2} → {best_outcome}. "
                               f"Need {params.get('required_win_rate', 0.9)*100:.0f}%+ bayes wr.")
        else:
            # Learning phase – use enhanced pattern matching or fallback scoring
            # Try odds pattern analyzer first for pattern-based learning
            try:
                import odds_pattern_analyzer
                similar_patterns = odds_pattern_analyzer.find_similar_odds_patterns(ft_odds, h2h_stats)
                if similar_patterns and len(similar_patterns) >= 2:
                    # Use pattern-based prediction
                    home_wins = sum(1 for p in similar_patterns if p['actual_result'] == '1')
                    draws = sum(1 for p in similar_patterns if p['actual_result'] == 'X')
                    away_wins = sum(1 for p in similar_patterns if p['actual_result'] == '2')
                    total = len(similar_patterns)
                    
                    pattern_best = '1' if home_wins >= draws and home_wins >= away_wins else ('X' if draws >= away_wins else '2')
                    pattern_conf = max(home_wins, draws, away_wins) / total
                    
                    if pattern_conf >= conf_fallback and not trap_flag:
                        pred_odds = ft_1 if pattern_best == '1' else (ft_x if pattern_best == 'X' else ft_2)
                        decision = {
                            "prediction": pattern_best,
                            "market": "1X2",
                            "odds": pred_odds,
                            "confidence": pattern_conf,
                            "rationale": f"Pattern-based: {pattern_best} ({pattern_conf*100:.0f}%) from {total} similar odds+stat matches"
                        }
                        predicted_market = "1X2"
            except:
                pass

            # If no pattern-based decision, fall back to profile matching
            if not decision and not winning_df.empty:
                best_match_idx = -1
                highest_similarity = -1.0
                for idx, row in winning_df.iterrows():
                    try:
                        o1, ox, o2 = float(row['FT_ODDS_1']), float(row['FT_ODDS_X']), float(row['FT_ODDS_2'])
                        odds_dist = np.sqrt((ft_1 - o1)**2 + (ft_x - ox)**2 + (ft_2 - o2)**2)
                        odds_sim = max(0, 1 - (odds_dist / 2.0))
                    except:
                        odds_sim = 0.0
                    try:
                        p_meetings = float(row.get('TOTAL_MEETINGS', meetings))
                        p_hw = float(row.get('HOME_WINS', 0)) / p_meetings if p_meetings > 0 else 0
                        p_aw = float(row.get('AWAY_WINS', 0)) / p_meetings if p_meetings > 0 else 0
                        p_dr = float(row.get('DRAWS', 0)) / p_meetings if p_meetings > 0 else 0
                        h2h_dist = np.sqrt((home_win_pct - p_hw)**2 + (away_win_pct - p_aw)**2 + (draw_pct - p_dr)**2)
                        h2h_sim = max(0, 1 - (h2h_dist / np.sqrt(2)))
                    except:
                        h2h_sim = 0.0
                    try:
                        p_wp_h = float(row.get('WIN_PROB_HOME_PCT', 50))
                        p_wp_a = float(row.get('WIN_PROB_AWAY_PCT', 25))
                        wp_dist = abs(wp_home - p_wp_h) + abs(wp_away - p_wp_a)
                        wp_sim = max(0, 1 - (wp_dist / 100))
                    except:
                        wp_sim = 0.0
                    similarity = 0.5 * odds_sim + 0.3 * h2h_sim + 0.2 * wp_sim
                    if similarity > highest_similarity:
                        highest_similarity = similarity
                        best_match_idx = idx

                if highest_similarity >= sim_threshold and best_match_idx != -1 and not trap_flag:
                    match_row = winning_df.iloc[best_match_idx]
                    pred_outcome = str(match_row['RESULT'])
                    pred_market = str(match_row.get('MARKET', '1X2'))
                    if pred_market == 'HT_1X2':
                        pred_odds = ht_1 if pred_outcome == '1' else (ht_x if pred_outcome == 'X' else ht_2)
                        if not pred_odds:
                            pred_market = '1X2'
                            pred_odds = ft_1 if pred_outcome == '1' else (ft_x if pred_outcome == 'X' else ft_2)
                    else:
                        pred_odds = ft_1 if pred_outcome == '1' else (ft_x if pred_outcome == 'X' else ft_2)
                    decision = {"prediction": pred_outcome, "market": pred_market, "odds": float(pred_odds),
                                "confidence": float(highest_similarity),
                                "rationale": f"Profile match ({highest_similarity*100:.0f}%) like {match_row['HOME_TEAM']} vs {match_row['AWAY_TEAM']}"}
                    predicted_market = pred_market
                elif not trap_flag and best_conf >= conf_fallback:
                    pred_odds = ft_1 if best_outcome == '1' else (ft_x if best_outcome == 'X' else ft_2)
                    decision = {"prediction": best_outcome, "market": "1X2", "odds": pred_odds,
                                "confidence": round(best_conf, 2),
                                "rationale": f"Scored {best_outcome} ({best_conf*100:.0f}%) | H2H {home_win_pct*100:.0f}%|{away_win_pct*100:.0f}% WP {wp_home}%|{wp_away}%"}
                elif trap_flag:
                    # Instead of just avoiding, learn from the trap
                    skip_reason = f"Trap pattern detected - learning why {best_outcome} failed at these odds"
                else:
                    skip_reason = f"No confident prediction (best {best_conf*100:.0f}% vs {conf_fallback*100:.0f}%)."
            else:
                if not trap_flag and best_conf >= conf_fallback:
                    pred_odds = ft_1 if best_outcome == '1' else (ft_x if best_outcome == 'X' else ft_2)
                    decision = {"prediction": best_outcome, "market": "1X2", "odds": pred_odds,
                                "confidence": round(best_conf, 2),
                                "rationale": f"Bootstrapping: {best_outcome} ({best_conf*100:.0f}%)"}
                elif trap_flag:
                    skip_reason = "Trap pattern detected - learning from historical failures"
                else:
                    skip_reason = f"Bootstrapping: best confidence {best_conf*100:.0f}% below {conf_fallback*100:.0f}%."

    # Build log entry (include predicted market)
    log_entry = build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h_stats,
                                    validation["type"], decision, skip_reason, now_str, booking_code,
                                    predicted_market)
    log_decision(log_entry)

    if decision:
        return decision, "Success"
    return None, skip_reason

# ---------------------------------------------------------------------------
# Build a decision log row for ML training
# ---------------------------------------------------------------------------
def build_decision_log(home_team, away_team, ft_odds, ht_odds, h2h, odds_type, decision, skip_reason, timestamp, booking_code, predicted_market="1X2"):
    ft_1, ft_x, ft_2 = ft_odds
    ht_1, ht_x, ht_2 = ht_odds if ht_odds else (None, None, None)
    row = {
        "TIMESTAMP": timestamp,
        "HOME_TEAM": home_team,
        "AWAY_TEAM": away_team,
        "ODDS_TYPE": odds_type,
        "FT_1": ft_1, "FT_X": ft_x, "FT_2": ft_2,
        "HT_1": ht_1, "HT_X": ht_x, "HT_2": ht_2,
        "BOOKED": 1 if decision else 0,
        "PREDICTED_MARKET": predicted_market if decision else "",
        "PREDICTED": decision["prediction"] if decision else "",
        "CONFIDENCE": decision["confidence"] if decision else 0,
        "SKIP_REASON": skip_reason or "",
        "BOOKING_CODE": booking_code or "",
        "ACTUAL_RESULT": "",
        "WAS_CORRECT": "",
        # Features for ML
        "HOME_WIN_PCT_H2H": h2h.get("home_wins", 0) / max(h2h.get("total_meetings", 1), 1),
        "AWAY_WIN_PCT_H2H": h2h.get("away_wins", 0) / max(h2h.get("total_meetings", 1), 1),
        "DRAW_PCT_H2H": h2h.get("draws", 0) / max(h2h.get("total_meetings", 1), 1),
        "TOTAL_MEETINGS": h2h.get("total_meetings", 0),
        "WP_HOME": h2h.get("win_prob_home_pct", 0),
        "WP_DRAW": h2h.get("win_prob_draw_pct", 0),
        "WP_AWAY": h2h.get("win_prob_away_pct", 0),
        "HOME_FORM_WINS": h2h.get("home_form_last5", "").count("W"),
        "AWAY_FORM_WINS": h2h.get("away_form_last5", "").count("W"),
        "HOME_FORM_LOSSES": h2h.get("home_form_last5", "").count("L"),
        "AWAY_FORM_LOSSES": h2h.get("away_form_last5", "").count("L"),
        "HOME_BTTS_PCT": h2h.get("home_btts_pct", 0),
        "AWAY_BTTS_PCT": h2h.get("away_btts_pct", 0),
        "HOME_OVER25_PCT": h2h.get("home_over25_pct", 0),
        "AWAY_OVER25_PCT": h2h.get("away_over25_pct", 0),
        "HOME_AVG_GOALS": h2h.get("home_avg_goals_scored", 0),
        "AWAY_AVG_GOALS": h2h.get("away_avg_goals_scored", 0),
        "HOME_AVG_CONCEDED": h2h.get("home_avg_goals_conceded", 0),
        "AWAY_AVG_CONCEDED": h2h.get("away_avg_goals_conceded", 0),
        "HOME_HT_WIN_PCT": h2h.get("home_ht_win_pct", 0),
        "AWAY_HT_WIN_PCT": h2h.get("away_ht_win_pct", 0),
        "HOME_FTS_PCT": h2h.get("home_fts_pct", 0),
        "AWAY_FTS_PCT": h2h.get("away_fts_pct", 0),
        "HOME_CS_PCT": h2h.get("home_cs_pct", 0),
        "AWAY_CS_PCT": h2h.get("away_cs_pct", 0),
        "HOME_PTS": h2h.get("home_pts", 0),
        "AWAY_PTS": h2h.get("away_pts", 0),
    }
    return row
