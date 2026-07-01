"""
odds_pattern_analyzer.py - Advanced SportyBet odds pattern analysis.

This module analyzes:
1. How SportyBet places odds based on team statistics
2. Team league position + odds combinations
3. Odds movements and their impact on outcomes
4. Why particular odds lead to specific results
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

ODDS_PATTERN_PATH = os.path.join(profile_analyzer.CSV_DIR, 'odds_patterns.csv')
ODDS_MOVEMENT_PATH = os.path.join(profile_analyzer.CSV_DIR, 'odds_movements.csv')
TEAM_ODDS_PROFILE_PATH = os.path.join(profile_analyzer.CSV_DIR, 'team_odds_profiles.csv')

def analyze_odds_placement_logic(h2h_stats, ft_odds):
    """
    Analyze why SportyBet placed these specific odds based on team stats.
    Returns a dict explaining the odds placement logic.
    """
    ft_1, ft_x, ft_2 = ft_odds
    
    # Extract key stats
    home_pos = h2h_stats.get("home_league_pos", "")
    away_pos = h2h_stats.get("away_league_pos", "")
    home_win_pct = h2h_stats.get("home_win_prob", 0)
    away_win_pct = h2h_stats.get("away_win_prob", 0)
    draw_pct = h2h_stats.get("draw_prob", 0)
    home_form_wins = h2h_stats.get("home_form_last5", "").count("W")
    away_form_wins = h2h_stats.get("away_form_last5", "").count("W")
    home_avg_goals = h2h_stats.get("home_avg_goals_scored", 0)
    away_avg_goals = h2h_stats.get("away_avg_goals_scored", 0)
    
    analysis = {
        "ft_1": ft_1,
        "ft_x": ft_x,
        "ft_2": ft_2,
        "home_league_pos": home_pos,
        "away_league_pos": away_pos,
        "home_win_prob_pct": home_win_pct,
        "away_win_prob_pct": away_win_pct,
        "draw_prob_pct": draw_pct,
        "home_form_wins": home_form_wins,
        "away_form_wins": away_form_wins,
        "home_avg_goals": home_avg_goals,
        "away_avg_goals": away_avg_goals,
        
        # Odds placement analysis
        "home_odds_reason": "",
        "draw_odds_reason": "",
        "away_odds_reason": "",
        "overall_odds_logic": ""
    }
    
    # Analyze home odds (FT_1)
    if ft_1 < 1.50:
        analysis["home_odds_reason"] = "Very short odds - strong favorite (home team dominant)"
    elif ft_1 < 2.00:
        if home_win_pct > 50:
            analysis["home_odds_reason"] = "Short odds - high win probability from H2H"
        elif home_form_wins >= 4:
            analysis["home_odds_reason"] = "Short odds - excellent recent form"
        elif home_pos and away_pos:
            try:
                h_pos = int(home_pos) if home_pos.isdigit() else 99
                a_pos = int(away_pos) if away_pos.isdigit() else 99
                if h_pos < a_pos - 5:
                    analysis["home_odds_reason"] = "Short odds - significant league position advantage"
            except:
                pass
    elif ft_1 < 3.00:
        analysis["home_odds_reason"] = "Moderate odds - competitive match"
    else:
        analysis["home_odds_reason"] = "Long odds - underdog position"
    
    # Analyze draw odds (FT_X)
    if ft_x < 3.50:
        analysis["draw_odds_reason"] = "Low draw odds - teams evenly matched or defensive"
    elif ft_x < 4.50:
        if draw_pct > 30:
            analysis["draw_odds_reason"] = "Moderate draw odds - significant draw probability"
        else:
            analysis["draw_odds_reason"] = "Standard draw odds"
    else:
        analysis["draw_odds_reason"] = "High draw odds - unlikely to draw"
    
    # Analyze away odds (FT_2)
    if ft_2 < 1.50:
        analysis["away_odds_reason"] = "Very short odds - strong away favorite"
    elif ft_2 < 2.00:
        if away_win_pct > 50:
            analysis["away_odds_reason"] = "Short odds - high away win probability"
        elif away_form_wins >= 4:
            analysis["away_odds_reason"] = "Short odds - excellent away form"
    elif ft_2 < 3.00:
        analysis["away_odds_reason"] = "Moderate odds - competitive away"
    else:
        analysis["away_odds_reason"] = "Long odds - away underdog"
    
    # Overall odds logic
    if ft_1 < ft_2:
        analysis["overall_odds_logic"] = "Home favored by odds"
    elif ft_2 < ft_1:
        analysis["overall_odds_logic"] = "Away favored by odds"
    else:
        analysis["overall_odds_logic"] = "Odds suggest balanced match"
    
    return analysis

def save_odds_pattern(match_data, h2h_stats, actual_result):
    """
    Save odds pattern with team stats and outcome for pattern learning.
    This helps understand which stat+odds combinations lead to which results.
    """
    ft_odds = (match_data.get('FT_1'), match_data.get('FT_X'), match_data.get('FT_2'))
    
    # Analyze odds placement logic
    analysis = analyze_odds_placement_logic(h2h_stats, ft_odds)
    
    pattern = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "home_team": match_data.get('HOME_TEAM'),
        "away_team": match_data.get('AWAY_TEAM'),
        "ft_1": ft_odds[0],
        "ft_x": ft_odds[1],
        "ft_2": ft_odds[2],
        "home_league_pos": analysis["home_league_pos"],
        "away_league_pos": analysis["away_league_pos"],
        "home_win_prob_pct": analysis["home_win_prob_pct"],
        "away_win_prob_pct": analysis["away_win_prob_pct"],
        "draw_prob_pct": analysis["draw_prob_pct"],
        "home_form_wins": analysis["home_form_wins"],
        "away_form_wins": analysis["away_form_wins"],
        "home_avg_goals": analysis["home_avg_goals"],
        "away_avg_goals": analysis["away_avg_goals"],
        "home_odds_reason": analysis["home_odds_reason"],
        "draw_odds_reason": analysis["draw_odds_reason"],
        "away_odds_reason": analysis["away_odds_reason"],
        "overall_odds_logic": analysis["overall_odds_logic"],
        "predicted": match_data.get('PREDICTED'),
        "actual_result": actual_result,
        "was_correct": match_data.get('PREDICTED') == actual_result,
        
        # Create odds signature for pattern matching
        "odds_signature": f"{float(ft_odds[0]):.2f}/{float(ft_odds[1]):.2f}/{float(ft_odds[2]):.2f}",
        
        # Position-based signature
        "position_signature": _create_position_signature(
            analysis["home_league_pos"], 
            analysis["away_league_pos"],
            ft_odds
        )
    }
    
    df_new = pd.DataFrame([pattern])
    if os.path.exists(ODDS_PATTERN_PATH):
        try:
            df_old = pd.read_csv(ODDS_PATTERN_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(ODDS_PATTERN_PATH, index=False)
        except Exception as e:
            print(f"[OddsPattern] Error saving pattern: {e}")
            df_new.to_csv(ODDS_PATTERN_PATH, index=False)
    else:
        df_new.to_csv(ODDS_PATTERN_PATH, index=False)

def _create_position_signature(home_pos, away_pos, ft_odds):
    """Create a signature based on league positions and odds."""
    try:
        h_pos = int(home_pos) if home_pos and home_pos.isdigit() else 99
        a_pos = int(away_pos) if away_pos and away_pos.isdigit() else 99
    except:
        h_pos, a_pos = 99, 99
    
    ft_1 = float(ft_odds[0])
    
    # Categorize position difference
    pos_diff = h_pos - a_pos
    if pos_diff <= -5:
        pos_category = "home_strong"
    elif pos_diff <= -2:
        pos_category = "home_advantage"
    elif pos_diff >= 5:
        pos_category = "away_strong"
    elif pos_diff >= 2:
        pos_category = "away_advantage"
    else:
        pos_category = "balanced"
    
    # Categorize home odds
    if ft_1 < 1.50:
        odds_category = "very_short"
    elif ft_1 < 2.00:
        odds_category = "short"
    elif ft_1 < 3.00:
        odds_category = "moderate"
    else:
        odds_category = "long"
    
    return f"{pos_category}_{odds_category}"

def get_odds_pattern_statistics():
    """
    Analyze saved odds patterns to find insights.
    Returns statistics about which odds+position combinations lead to which results.
    """
    if not os.path.exists(ODDS_PATTERN_PATH):
        return {}
    
    try:
        df = pd.read_csv(ODDS_PATTERN_PATH)
    except:
        return {}
    
    stats = {
        "total_patterns": len(df),
        "by_odds_signature": {},
        "by_position_signature": {},
        "by_odds_reason": {}
    }
    
    # Analyze by odds signature
    for sig, group in df.groupby('odds_signature'):
        total = len(group)
        correct = len(group[group['was_correct'] == True])
        home_wins = len(group[group['actual_result'] == '1'])
        draws = len(group[group['actual_result'] == 'X'])
        away_wins = len(group[group['actual_result'] == '2'])
        
        stats["by_odds_signature"][sig] = {
            "total": total,
            "correct": correct,
            "accuracy": correct / total if total > 0 else 0,
            "home_win_rate": home_wins / total if total > 0 else 0,
            "draw_rate": draws / total if total > 0 else 0,
            "away_win_rate": away_wins / total if total > 0 else 0
        }
    
    # Analyze by position signature
    for sig, group in df.groupby('position_signature'):
        total = len(group)
        correct = len(group[group['was_correct'] == True])
        home_wins = len(group[group['actual_result'] == '1'])
        draws = len(group[group['actual_result'] == 'X'])
        away_wins = len(group[group['actual_result'] == '2'])
        
        stats["by_position_signature"][sig] = {
            "total": total,
            "correct": correct,
            "accuracy": correct / total if total > 0 else 0,
            "home_win_rate": home_wins / total if total > 0 else 0,
            "draw_rate": draws / total if total > 0 else 0,
            "away_win_rate": away_wins / total if total > 0 else 0
        }
    
    # Analyze by odds reason
    for reason, group in df.groupby('home_odds_reason'):
        total = len(group)
        correct = len(group[group['was_correct'] == True])
        stats["by_odds_reason"][reason] = {
            "total": total,
            "correct": correct,
            "accuracy": correct / total if total > 0 else 0
        }
    
    return stats

def find_similar_odds_patterns(ft_odds, h2h_stats, limit=5):
    """
    Find historical matches with similar odds and team stats.
    Returns patterns that can inform current prediction.
    """
    if not os.path.exists(ODDS_PATTERN_PATH):
        return []
    
    try:
        df = pd.read_csv(ODDS_PATTERN_PATH)
    except:
        return []
    
    ft_1, ft_x, ft_2 = ft_odds
    current_sig = f"{float(ft_1):.2f}/{float(ft_x):.2f}/{float(ft_2):.2f}"
    
    # Get current position signature
    home_pos = h2h_stats.get("home_league_pos", "")
    away_pos = h2h_stats.get("away_league_pos", "")
    current_pos_sig = _create_position_signature(home_pos, away_pos, ft_odds)
    
    # Find similar patterns
    similar = []
    
    # Exact odds signature match
    exact_match = df[df['odds_signature'] == current_sig]
    if not exact_match.empty:
        for _, row in exact_match.iterrows():
            similar.append({
                "match_type": "exact_odds",
                "similarity": 1.0,
                "home_team": row['home_team'],
                "away_team": row['away_team'],
                "actual_result": row['actual_result'],
                "was_correct": row['was_correct'],
                "home_odds_reason": row['home_odds_reason']
            })
    
    # Position signature match
    pos_match = df[df['position_signature'] == current_pos_sig]
    if not pos_match.empty:
        for _, row in pos_match.iterrows():
            similar.append({
                "match_type": "position_based",
                "similarity": 0.8,
                "home_team": row['home_team'],
                "away_team": row['away_team'],
                "actual_result": row['actual_result'],
                "was_correct": row['was_correct'],
                "home_odds_reason": row['home_odds_reason']
            })
    
    # Sort by similarity and limit
    similar.sort(key=lambda x: x['similarity'], reverse=True)
    return similar[:limit]

def track_odds_movement(match_url, ft_odds_initial, timestamp):
    """
    Track odds movements over time for a match.
    This helps understand if odds changes correlate with outcomes.
    """
    movement = {
        "timestamp": timestamp,
        "match_url": match_url,
        "ft_1_initial": ft_odds_initial[0],
        "ft_x_initial": ft_odds_initial[1],
        "ft_2_initial": ft_odds_initial[2],
        "ft_1_current": None,
        "ft_x_current": None,
        "ft_2_current": None,
        "ft_1_change": None,
        "ft_x_change": None,
        "ft_2_change": None,
        "movement_type": ""
    }
    
    df_new = pd.DataFrame([movement])
    if os.path.exists(ODDS_MOVEMENT_PATH):
        try:
            df_old = pd.read_csv(ODDS_MOVEMENT_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(ODDS_MOVEMENT_PATH, index=False)
        except Exception as e:
            print(f"[OddsMovement] Error tracking movement: {e}")
            df_new.to_csv(ODDS_MOVEMENT_PATH, index=False)
    else:
        df_new.to_csv(ODDS_MOVEMENT_PATH, index=False)

def analyze_odds_movement_impact():
    """
    Analyze how odds movements affect match outcomes.
    Returns insights about whether odds drops/increases predict results.
    """
    if not os.path.exists(ODDS_MOVEMENT_PATH) or not os.path.exists(ODDS_PATTERN_PATH):
        return {}
    
    try:
        movements_df = pd.read_csv(ODDS_MOVEMENT_PATH)
        patterns_df = pd.read_csv(ODDS_PATTERN_PATH)
    except:
        return {}
    
    # This would need to be implemented when we have actual movement data
    # For now, return placeholder
    return {
        "note": "Odds movement analysis requires tracking odds over time",
        "tracked_movements": len(movements_df)
    }
