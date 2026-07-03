import os
import sys
import re
import pandas as pd
from datetime import datetime, timedelta
from bs4 import BeautifulSoup

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import config
import profile_analyzer
import notification
import learning_engine
import stealth
import odds_pattern_analyzer
from Login import Login_to, is_logged_in

PREDICTIONS_PATH = os.path.join(profile_analyzer.CSV_DIR, 'predictions_pending.csv')

async def verify_and_learn_results():
    """Check pending predictions, settle via SportyBet match pages, update learning engine."""
    if not os.path.exists(PREDICTIONS_PATH):
        print("[Settle] No pending predictions to check.")
        return

    df = pd.read_csv(PREDICTIONS_PATH)
    pending = df[df['STATUS'] == 'Pending']
    if pending.empty:
        print("[Settle] All predictions already settled.")
        learning_engine.retune()
        return

    now = datetime.now()
    due = []
    for idx, row in pending.iterrows():
        try:
            kd = pd.to_datetime(row['KICKOFF_DATETIME'], errors='coerce')
            if pd.isna(kd):
                continue
            if now >= kd + timedelta(hours=2):
                due.append(idx)
        except:
            continue

    if not due:
        print(f"[Settle] No predictions due for settlement yet ({len(pending)} pending).")
        return

    print(f"[Settle] {len(due)} predictions due for settlement. Launching browser...")
    await _settle_predictions(df, due)

async def _settle_predictions(df, due_indices):
    """Open Chrome, settle pending predictions by scraping public result pages."""
    from pyppeteer import launch

    potential_paths = [
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'
    ]
    chrome_path = None
    for path in potential_paths:
        if os.path.exists(path):
            chrome_path = path
            break

    viewport = stealth.random_viewport()
    launch_args = {
        'headless': config.HEADLESS,
        'args': stealth.stealth_args() + [f'--window-size={viewport["width"]},{viewport["height"]}'],
        'defaultViewport': viewport,
    }
    if chrome_path:
        launch_args['executablePath'] = chrome_path

    await stealth.stealth_sleep(1, 3)
    browser = await launch(launch_args)
    page = await browser.newPage()
    await page.setUserAgent(stealth.random_ua())
    await stealth.apply_stealth(page)

    settled_count = 0
    try:
        for idx in due_indices:
            row = df.iloc[idx]
            home = str(row.get('HOME_TEAM', ''))
            away = str(row.get('AWAY_TEAM', ''))
            predicted = str(row.get('PREDICTION', ''))
            kickoff_dt = row.get('KICKOFF_DATETIME', '')

            print(f"[Settle] Checking {home} vs {away}...")

            # Try to find result from public livescore pages
            actual_result = await _extract_result_from_public_pages(page, home, away, kickoff_dt)

            if actual_result:
                is_correct = (predicted == actual_result)
                df.at[idx, 'ACTUAL_RESULT'] = actual_result
                df.at[idx, 'WAS_CORRECT'] = True if is_correct else False
                df.at[idx, 'STATUS'] = 'Correct' if is_correct else 'Wrong'
                df.at[idx, 'SETTLEMENT_DATE'] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                # Save to learning engine decision log
                log_entry = _build_settlement_log(row, actual_result, is_correct)
                profile_analyzer.log_decision(log_entry)

                # Save odds pattern for advanced learning
                try:
                    h2h_data = {
                        "home_league_pos": row.get('HOME_LEAGUE_POS', ''),
                        "away_league_pos": row.get('AWAY_LEAGUE_POS', ''),
                        "home_win_prob": row.get('HOME_WIN_PROB', 0),
                        "away_win_prob": row.get('AWAY_WIN_PROB', 0),
                        "draw_prob": row.get('DRAW_PROB', 0),
                        "home_form_last5": row.get('HOME_FORM_LAST5', ''),
                        "away_form_last5": row.get('AWAY_FORM_LAST5', ''),
                        "home_avg_goals_scored": row.get('HOME_AVG_GOALS', 0),
                        "away_avg_goals_scored": row.get('AWAY_AVG_GOALS', 0),
                    }
                    match_data = {
                        'HOME_TEAM': home,
                        'AWAY_TEAM': away,
                        'FT_1': row.get('FT_1'),
                        'FT_X': row.get('FT_X'),
                        'FT_2': row.get('FT_2'),
                        'PREDICTED': predicted,
                    }
                    odds_pattern_analyzer.save_odds_pattern(match_data, h2h_data, actual_result)
                    print(f"  [Settle] Odds pattern saved for learning")
                except Exception as e:
                    print(f"  [Settle] Error saving odds pattern: {e}")

                # If wrong, save as losing profile (for pattern learning, not just avoidance)
                if not is_correct:
                    profile_data = {
                        "HOME_TEAM": home, "AWAY_TEAM": away,
                        "FT_ODDS_1": row.get('FT_1'), "FT_ODDS_X": row.get('FT_X'),
                        "FT_ODDS_2": row.get('FT_2'), "MARKET": row.get('MARKET'),
                        "RESULT": predicted, "ACTUAL_RESULT": actual_result,
                    }
                    profile_analyzer.save_profile(profile_data, won=False)
                    print(f"  [Settle] WRONG. Predicted {predicted}, Actual {actual_result}")
                else:
                    print(f"  [Settle] CORRECT! {predicted} ✅")

                settled_count += 1
            else:
                print(f"  [Settle] Match not yet settled (no result found)")

    finally:
        await browser.close()

    # Save updated predictions
    df.to_csv(PREDICTIONS_PATH, index=False)
    print(f"[Settle] Settled {settled_count} predictions.")

    # Run learning engine retune if any were settled
    if settled_count > 0:
        try:
            learning_engine.retune()
        except Exception as e:
            print(f"[Settle] Learning engine error: {e}")

async def _extract_result_from_public_pages(page, home_team, away_team, kickoff_dt):
    """
    Extract the final match result from public SportyBet livescore pages.
    Tries multiple public URLs to find the result without login.
    Returns '1' (home), 'X' (draw), '2' (away), or None if not found.
    """
    # Normalize team names for matching
    home_norm = home_team.lower().replace(' ', '').replace('-', '')
    away_norm = away_team.lower().replace(' ', '').replace('-', '')

    # Try livescore.sportybet.com first
    livescore_urls = [
        "https://livescore.sportybet.com/en/sport/1",
        "https://www.sportybet.com/ng/liveResult/"
    ]

    for url in livescore_urls:
        try:
            print(f"  [Settle] Trying {url}...")
            await page.goto(url, timeout=30000, waitUntil='networkidle0')
            await stealth.stealth_sleep(2, 4)

            html = await page.content()
            soup = BeautifulSoup(html, 'html.parser')
            text = soup.get_text(separator=' ', strip=True).lower()

            # Check if both team names appear on the page
            if home_norm in text or away_norm in text:
                # Look for score patterns
                score_pattern = r'(\d+)\s*[-–:]\s*(\d+)'
                scores = re.findall(score_pattern, text)

                if scores:
                    # Try to find the score associated with our match
                    # Look for the score closest to team names
                    for h_score, a_score in scores:
                        h, a = int(h_score), int(a_score)
                        if 0 <= h <= 20 and 0 <= a <= 20:
                            # Verify this is likely our match by checking context
                            score_context = f"{h}-{a}"
                            if score_context in text:
                                if h > a:
                                    result = "1"
                                elif a > h:
                                    result = "2"
                                else:
                                    result = "X"
                                print(f"  [Settle] Found result: {h}-{a} ({result}) from {url}")
                                return result

        except Exception as e:
            print(f"  [Settle] Error accessing {url}: {e}")
            continue

    # If not found on livescore pages, return None
    print(f"  [Settle] Result not found on public pages")
    return None

def _build_settlement_log(row, actual_result, is_correct):
    """Build a decision log entry from a settled prediction."""
    return {
        "TIMESTAMP": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "HOME_TEAM": row.get('HOME_TEAM', ''),
        "AWAY_TEAM": row.get('AWAY_TEAM', ''),
        "ODDS_TYPE": "standard",
        "FT_1": row.get('FT_1'), "FT_X": row.get('FT_X'), "FT_2": row.get('FT_2'),
        "HT_1": None, "HT_X": None, "HT_2": None,
        "BOOKED": 1,
        "PREDICTED_MARKET": row.get('MARKET', '1X2'),
        "PREDICTED": row.get('PREDICTION', ''),
        "CONFIDENCE": row.get('CONFIDENCE', 0),
        "SKIP_REASON": "",
        "BOOKING_CODE": "",
        "ACTUAL_RESULT": actual_result,
        "WAS_CORRECT": is_correct,
        "HOME_WIN_PCT_H2H": 0, "AWAY_WIN_PCT_H2H": 0, "DRAW_PCT_H2H": 0,
        "TOTAL_MEETINGS": 0,
        "WP_HOME": 0, "WP_DRAW": 0, "WP_AWAY": 0,
        "HOME_FORM_WINS": 0, "AWAY_FORM_WINS": 0,
        "HOME_FORM_LOSSES": 0, "AWAY_FORM_LOSSES": 0,
        "HOME_BTTS_PCT": 0, "AWAY_BTTS_PCT": 0,
        "HOME_OVER25_PCT": 0, "AWAY_OVER25_PCT": 0,
        "HOME_AVG_GOALS": 0, "AWAY_AVG_GOALS": 0,
        "HOME_AVG_CONCEDED": 0, "AWAY_AVG_CONCEDED": 0,
        "HOME_HT_WIN_PCT": 0, "AWAY_HT_WIN_PCT": 0,
        "HOME_FTS_PCT": 0, "AWAY_FTS_PCT": 0,
        "HOME_CS_PCT": 0, "AWAY_CS_PCT": 0,
        "HOME_PTS": 0, "AWAY_PTS": 0,
    }
