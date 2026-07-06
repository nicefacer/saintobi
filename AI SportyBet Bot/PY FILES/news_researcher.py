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
            market = str(row.get('MARKET', 'FT 1X2'))
            match_url = str(row.get('MATCH_URL', '') or '')
            kickoff_dt = row.get('KICKOFF_DATETIME', '')

            print(f"[Settle] Checking {home} vs {away} [{market}]...")

            actual_result = None
            # Preferred: hit the specific match page we stored at prediction time.
            if match_url and match_url.startswith('http'):
                actual_result = await _extract_result_from_match_page(page, match_url, market)

            # Fallback: livescore lookup (best-effort — verifies both team names).
            if not actual_result:
                actual_result = await _extract_result_from_public_pages(page, home, away, kickoff_dt, market)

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

def _score_to_1x2(h, a):
    if h > a:
        return "1"
    if a > h:
        return "2"
    return "X"


async def _extract_result_from_match_page(page, match_url, market):
    """
    Load the SPECIFIC match page that we stored at prediction time and extract the
    final score. For "HT 1X2" markets we take the half-time score; otherwise
    full-time. Returns '1' / 'X' / '2' or None.
    """
    try:
        print(f"  [Settle] Loading match page: {match_url[:80]}...")
        try:
            await page.goto(match_url, timeout=45000, waitUntil='networkidle0')
        except Exception:
            await page.goto(match_url, timeout=30000, waitUntil='domcontentloaded')
        await stealth.stealth_sleep(2, 4)

        # Query the DOM for score elements. SportyBet marks scores on match pages
        # with specific data-op attributes; we try several selectors defensively.
        score_data = await page.evaluate(r"""
            () => {
                const out = { ft_h: null, ft_a: null, ht_h: null, ht_a: null,
                              status: '', text_score: '' };
                const grabInt = (el) => {
                    if (!el) return null;
                    const m = (el.textContent || '').match(/-?\d+/);
                    return m ? parseInt(m[0], 10) : null;
                };
                // Full-time score (common selectors)
                out.ft_h = grabInt(document.querySelector('[data-op="event-score-home"]'))
                        ?? grabInt(document.querySelector('.home-score'))
                        ?? grabInt(document.querySelector('.m-score-home'));
                out.ft_a = grabInt(document.querySelector('[data-op="event-score-away"]'))
                        ?? grabInt(document.querySelector('.away-score'))
                        ?? grabInt(document.querySelector('.m-score-away'));

                // Half-time score (in parentheses or a dedicated container)
                out.ht_h = grabInt(document.querySelector('[data-op="event-ht-home"]'))
                        ?? grabInt(document.querySelector('.ht-home'));
                out.ht_a = grabInt(document.querySelector('[data-op="event-ht-away"]'))
                        ?? grabInt(document.querySelector('.ht-away'));

                const statusEl = document.querySelector('[data-op="event-status"], .m-event-status');
                if (statusEl) out.status = (statusEl.textContent || '').trim();

                // Look for a "FT" or "Ended" marker near a plain "H-A" text score
                const body = (document.body.innerText || '').slice(0, 4000);
                const m = body.match(/(?:FT|Ended|Full[- ]?Time)[^\d]{0,30}(\d+)\s*[-–:]\s*(\d+)/i);
                if (m) out.text_score = `${m[1]}-${m[2]}`;
                if (!out.text_score) {
                    const m2 = body.match(/(?:HT|Half[- ]?Time)[^\d]{0,30}(\d+)\s*[-–:]\s*(\d+)/i);
                    if (m2) out.text_score = `HT:${m2[1]}-${m2[2]}`;
                }
                return out;
            }
        """)

        if not score_data:
            return None

        status = (score_data.get('status') or '').lower()
        is_ht_market = market.strip().upper().startswith('HT')

        # HT market → use HT score if present
        if is_ht_market:
            if score_data.get('ht_h') is not None and score_data.get('ht_a') is not None:
                return _score_to_1x2(score_data['ht_h'], score_data['ht_a'])
            ts = score_data.get('text_score') or ''
            m = re.match(r'HT:(\d+)-(\d+)', ts)
            if m:
                return _score_to_1x2(int(m.group(1)), int(m.group(2)))
            return None

        # FT market → only accept if the match has actually ended
        ft_h = score_data.get('ft_h')
        ft_a = score_data.get('ft_a')
        ended = any(k in status for k in ('ended', 'ft', 'full')) or 'FT' in (score_data.get('text_score') or '')
        if ft_h is not None and ft_a is not None and ended:
            return _score_to_1x2(ft_h, ft_a)

        ts = score_data.get('text_score') or ''
        m = re.match(r'(\d+)-(\d+)$', ts)
        if m:
            return _score_to_1x2(int(m.group(1)), int(m.group(2)))

        return None
    except Exception as e:
        print(f"  [Settle] Error loading match page: {e}")
        return None


async def _extract_result_from_public_pages(page, home_team, away_team, kickoff_dt, market):
    """
    Fallback: search public livescore pages. Requires BOTH team names to appear,
    and picks a score adjacent to them (not the first \d+-\d+ found on the page).
    """
    home_norm = home_team.lower().replace(' ', '').replace('-', '')
    away_norm = away_team.lower().replace(' ', '').replace('-', '')

    livescore_urls = [
        "https://livescore.sportybet.com/en/sport/1",
        "https://www.sportybet.com/ng/liveResult/",
    ]

    for url in livescore_urls:
        try:
            print(f"  [Settle] Fallback search on {url}...")
            await page.goto(url, timeout=30000, waitUntil='networkidle0')
            await stealth.stealth_sleep(2, 4)

            html = await page.content()
            text_raw = BeautifulSoup(html, 'html.parser').get_text(separator=' ', strip=True)
            text_low = text_raw.lower()

            # Require BOTH team names to be present
            if home_norm not in text_low.replace(' ', '').replace('-', '') \
               or away_norm not in text_low.replace(' ', '').replace('-', ''):
                continue

            # Find a score adjacent to the home team name
            pattern = re.compile(
                re.escape(home_team) + r'[^\d]{0,40}(\d{1,2})\s*[-–:]\s*(\d{1,2})',
                re.IGNORECASE,
            )
            m = pattern.search(text_raw)
            if not m:
                pattern_r = re.compile(
                    r'(\d{1,2})\s*[-–:]\s*(\d{1,2})[^\d]{0,40}' + re.escape(away_team),
                    re.IGNORECASE,
                )
                m = pattern_r.search(text_raw)
            if not m:
                continue

            h, a = int(m.group(1)), int(m.group(2))
            if not (0 <= h <= 20 and 0 <= a <= 20):
                continue
            result = _score_to_1x2(h, a)
            print(f"  [Settle] Fallback found {h}-{a} → {result}")
            return result
        except Exception as e:
            print(f"  [Settle] Error accessing {url}: {e}")
            continue

    print(f"  [Settle] Result not found on public pages")
    return None

def _num(row, key, default=0):
    v = row.get(key)
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return default
    try:
        return float(v)
    except (ValueError, TypeError):
        return default


def _build_settlement_log(row, actual_result, is_correct):
    """
    Build a decision log entry from a settled prediction.
    Pulls the real feature values persisted on the pending row (see
    _save_pending_predictions) so the learning engine sees ground truth
    aligned with real features — not zeros.
    """
    total_meetings = _num(row, 'TOTAL_MEETINGS', 0)
    home_wins = _num(row, 'HOME_WINS', 0)
    away_wins = _num(row, 'AWAY_WINS', 0)
    draws = _num(row, 'DRAWS', 0)

    home_form = str(row.get('HOME_FORM_LAST5', '') or '')
    away_form = str(row.get('AWAY_FORM_LAST5', '') or '')

    return {
        "TIMESTAMP": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "HOME_TEAM": row.get('HOME_TEAM', ''),
        "AWAY_TEAM": row.get('AWAY_TEAM', ''),
        "ODDS_TYPE": "standard",
        "FT_1": row.get('FT_1'), "FT_X": row.get('FT_X'), "FT_2": row.get('FT_2'),
        "HT_1": row.get('HT_1'), "HT_X": row.get('HT_X'), "HT_2": row.get('HT_2'),
        "BOOKED": 1,
        "PREDICTED_MARKET": row.get('MARKET', 'FT_1X2'),
        "PREDICTED": row.get('PREDICTION', ''),
        "CONFIDENCE": row.get('CONFIDENCE', 0),
        "SKIP_REASON": "",
        # Stable booking code so learning_engine can group re-runs correctly
        "BOOKING_CODE": f"P-{row.get('HOME_TEAM','')}-{row.get('AWAY_TEAM','')}-{row.get('KICKOFF_DATETIME','')}-{row.get('MARKET','')}",
        "ACTUAL_RESULT": actual_result,
        "WAS_CORRECT": is_correct,
        "HOME_WIN_PCT_H2H": (home_wins / total_meetings) if total_meetings > 0 else 0,
        "AWAY_WIN_PCT_H2H": (away_wins / total_meetings) if total_meetings > 0 else 0,
        "DRAW_PCT_H2H":     (draws / total_meetings) if total_meetings > 0 else 0,
        "TOTAL_MEETINGS":   total_meetings,
        "WP_HOME": _num(row, 'HOME_WIN_PROB'),
        "WP_DRAW": _num(row, 'DRAW_PROB'),
        "WP_AWAY": _num(row, 'AWAY_WIN_PROB'),
        "HOME_FORM_WINS":   home_form.count('W'),
        "AWAY_FORM_WINS":   away_form.count('W'),
        "HOME_FORM_LOSSES": home_form.count('L'),
        "AWAY_FORM_LOSSES": away_form.count('L'),
        "HOME_BTTS_PCT":    _num(row, 'HOME_BTTS_PCT'),
        "AWAY_BTTS_PCT":    _num(row, 'AWAY_BTTS_PCT'),
        "HOME_OVER25_PCT":  _num(row, 'HOME_OVER25_PCT'),
        "AWAY_OVER25_PCT":  _num(row, 'AWAY_OVER25_PCT'),
        "HOME_AVG_GOALS":   _num(row, 'HOME_AVG_GOALS'),
        "AWAY_AVG_GOALS":   _num(row, 'AWAY_AVG_GOALS'),
        "HOME_AVG_CONCEDED": 0, "AWAY_AVG_CONCEDED": 0,
        "HOME_HT_WIN_PCT": 0, "AWAY_HT_WIN_PCT": 0,
        "HOME_FTS_PCT": 0, "AWAY_FTS_PCT": 0,
        "HOME_CS_PCT": 0, "AWAY_CS_PCT": 0,
        "HOME_PTS": 0, "AWAY_PTS": 0,
    }
