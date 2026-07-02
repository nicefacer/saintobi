import asyncio
import os
import sys
import re
import json
import pandas as pd
from datetime import datetime, timedelta
from bs4 import BeautifulSoup

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import config
import stealth
import profile_analyzer
import notification
import odds_pattern_analyzer
from Login import Login_to, is_logged_in
from history_scraper import get_h2h_tab_data, get_h2h_new_tab_data

PREMATCH_URL = "https://www.sportybet.com/ng/m/sport/football/today?source=home&sort=0"
PREDICTIONS_PENDING_PATH = os.path.join(profile_analyzer.CSV_DIR, 'predictions_pending.csv')
PREDICTION_CONFIDENCE_MIN = getattr(config, 'PREDICTION_CONFIDENCE_MIN', 0.40)
PREDICTION_CONFIDENCE_MAX = getattr(config, 'PREDICTION_CONFIDENCE_MAX', 0.95)

async def scrape_and_predict():
    print("\n[Prematch] Starting automated prediction run...")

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
    from pyppeteer import launch
    from config import HEADLESS
    launch_args = {
        'headless': HEADLESS,
        'args': stealth.stealth_args() + [f'--window-size={viewport["width"]},{viewport["height"]}'],
        'defaultViewport': viewport,
    }
    if chrome_path:
        launch_args['executablePath'] = chrome_path

    await stealth.stealth_sleep(2, 6)
    browser = await launch(launch_args)
    page = await browser.newPage()
    await page.setUserAgent(stealth.random_ua())
    await stealth.apply_stealth(page)

    try:
        predictions = await _run_prediction_cycle(page)
    finally:
        await browser.close()

    return predictions

async def _run_prediction_cycle(page):
    """Full prediction cycle: navigate, login, collect, analyze, report."""
    # Navigate to prematch page
    print(f"[Prematch] Navigating to prematch page...")
    try:
        await page.goto(PREMATCH_URL, timeout=60000, waitUntil='networkidle0')
        await stealth.stealth_sleep(3, 6)
    except Exception as e:
        print(f"[Prematch] Navigation failed: {e}")
        try:
            await page.goto("https://www.sportybet.com", timeout=30000, waitUntil='networkidle0')
            await stealth.stealth_sleep(2, 4)
            await page.goto(PREMATCH_URL, timeout=60000, waitUntil='networkidle0')
            await stealth.stealth_sleep(3, 6)
        except Exception as e2:
            print(f"[Prematch] Retry also failed: {e2}")
            return []

    # Auto-login if needed
    if not await is_logged_in(page):
        try:
            await Login_to(page)
            try:
                await page.goto(PREMATCH_URL, timeout=45000, waitUntil='networkidle0')
            except:
                print("[Prematch] networkidle0 timeout after login, trying domcontentloaded...")
                await page.goto(PREMATCH_URL, timeout=30000, waitUntil='domcontentloaded')
            await stealth.stealth_sleep(5, 8)
        except Exception as e:
            print(f"[Prematch] Login failed: {e}")
            return []

    now = datetime.now()
    cutoff = now + timedelta(hours=5)

    # Collect matches from Today (base page)
    matches = await _collect_matches(page)

    # Always check all time-batch pages (1-24) to find every match available
    print(f"[Prematch] Checking time batches (1-24) to find more matches...")
    batch_matches = await _collect_from_time_batches(page)
    existing_urls = {m['url'] for m in matches}
    for m in batch_matches:
        if m['url'] not in existing_urls:
            matches.append(m)
    print(f"[Prematch] Total matches collected: {len(matches)}")
    _print_matches_table(matches, "ALL matches found")

    # Filter to 5h window and compute combined odds (only count FT-valid matches)
    upcoming = []
    combined_odds = 1.0
    for m in matches:
        try:
            t = datetime.strptime(m['time'], '%H:%M').time()
            kickoff = datetime.combine(now.date(), t)
            if kickoff < now:
                kickoff += timedelta(days=1)
            if now <= kickoff <= cutoff:
                m['kickoff_dt'] = kickoff
                f1, fx, f2 = m.get('ft_odds', (None, None, None))
                if f1 and fx and f2:
                    val = profile_analyzer.validate_odds(f1, fx, f2)
                    m['valid'] = val["valid"]
                    m['valid_type'] = val.get("type", "") if val["valid"] else val.get("reason", "invalid")
                    if val["valid"]:
                        combined_odds *= fx
                else:
                    m['valid'] = False
                    m['valid_type'] = "missing odds"
                upcoming.append(m)
        except:
            pass

    _print_matches_table(upcoming, f"Matches in 5h window (combined odds: {combined_odds:.1f})")

    # Check combined odds threshold (target: 200+)
    if combined_odds < 200:
        print(f"[Prematch] Today insufficient (combined odds: {combined_odds:.1f} < 200). Trying Tomorrow...")
        await _select_date(page, "Tomorrow")
        await stealth.stealth_sleep(2, 4)
        tomorrow_matches = await _collect_matches(page)
        for m in tomorrow_matches:
            try:
                t = datetime.strptime(m['time'], '%H:%M').time()
                kickoff = datetime.combine((now + timedelta(days=1)).date(), t)
                if now <= kickoff <= cutoff:
                    m['kickoff_dt'] = kickoff
                    f1, fx, f2 = m.get('ft_odds', (None, None, None))
                    if f1 and fx and f2:
                        val = profile_analyzer.validate_odds(f1, fx, f2)
                        m['valid'] = val["valid"]
                        m['valid_type'] = val.get("type", "") if val["valid"] else val.get("reason", "invalid")
                        if val["valid"]:
                            combined_odds *= fx
                    else:
                        m['valid'] = False
                        m['valid_type'] = "missing odds"
                    upcoming.append(m)
            except:
                pass
        _print_matches_table(upcoming, f"After Tomorrow (combined odds: {combined_odds:.1f})")

    if not upcoming or combined_odds < 200:
        body = f"No high-confidence predictions this cycle"
        if upcoming:
            body += f" (combined odds {combined_odds:.1f} < 200)"
        print(f"\n[Prematch] {body}")
        # Send match evidence to Telegram
        lines = [body, ""]
        for m in upcoming:
            f1, fx, f2 = m.get('ft_odds', (None, None, None))
            odds_str = f"1={f1 or '-'} X={fx or '-'} 2={f2 or '-'}" if any([f1, fx, f2]) else "no odds"
            tag = "✅ VALID" if m.get('valid') else "❌ SKIP"
            lines.append(
                f"{tag} *{m['home']} vs {m['away']}* @ {m.get('time', '?')}\n"
                f"  {odds_str}\n"
                f"  {m.get('valid_type', '?')}"
            )
        notification.send_notification(
            f"📭 *saint obi Prediction Report*\n" + "\n".join(lines)
        )
        return []

    print(f"[Prematch] Analyzing {len(upcoming)} matches (combined odds: {combined_odds:.1f})...")

    predictions = []
    for match in upcoming[:15]:
        print(f"\n[Prematch] {match['home']} vs {match['away']} @ {match['time']}")

        try:
            # Navigate to match detail page via its URL
            match_url = match.get('url', '')
            if not match_url:
                print(f"  No match URL, skipping")
                continue
            try:
                await asyncio.wait_for(
                    page.goto(match_url, timeout=25000, waitUntil='networkidle0'),
                    timeout=30
                )
            except:
                try:
                    await asyncio.wait_for(
                        page.goto(match_url, timeout=20000, waitUntil='domcontentloaded'),
                        timeout=25
                    )
                except:
                    print(f"  Match page navigation failed, skipping")
                    await _safe_go_back(page)
                    continue
            await stealth.stealth_sleep(2, 5)

            # Wait for odds to render
            try:
                await page.waitForSelector('[data-op="1x2-home"]', timeout=10000)
            except:
                pass

            await asyncio.sleep(1)

            # Scrape odds FIRST (Markets tab is active by default)
            ft_odds, ht_odds = await _scrape_market_odds(page)

            # Then scrape Stats tab (may switch tab view, hiding odds elements)
            match_slug = f"{match['home']}_vs_{match['away']}".replace(' ', '_')
            match_id = match_url.split('/sr:match:')[-1].split('/')[0] if '/sr:match:' in match_url else '0'
            try:
                h2h_stats = await asyncio.wait_for(
                    _scrape_all_stats_tabs(page, match_slug, match_id), timeout=20
                )
            except asyncio.TimeoutError:
                print(f"  [Stats] timed out, using defaults")
                h2h_stats = {}

            if not ft_odds or ft_odds[0] is None:
                print(f"  No odds found, skipping")
                await _safe_go_back(page)
                continue

            match['ft_odds'] = ft_odds
            match['ht_odds'] = ht_odds
            match['h2h'] = h2h_stats
            match['url'] = match_url

            # Track initial odds for movement analysis
            try:
                odds_pattern_analyzer.track_odds_movement(match_url, ft_odds, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            except Exception as e:
                print(f"  Error tracking odds movement: {e}")

            # Analyze SportyBet's odds placement logic
            try:
                odds_analysis = odds_pattern_analyzer.analyze_odds_placement_logic(h2h_stats, ft_odds)
                print(f"  Odds Logic: {odds_analysis['overall_odds_logic']}")
                print(f"    Home: {odds_analysis['home_odds_reason']}")
                print(f"    Away: {odds_analysis['away_odds_reason']}")
            except Exception as e:
                print(f"  Error analyzing odds placement: {e}")
                odds_analysis = None

            decision, msg = profile_analyzer.analyze_and_predict(
                match['home'], match['away'], ft_odds, ht_odds, h2h_stats, odds_analysis
            )

            # If no decision from standard analysis, try odds pattern matching
            if not decision:
                similar_patterns = odds_pattern_analyzer.find_similar_odds_patterns(ft_odds, h2h_stats)
                if similar_patterns:
                    # Analyze similar patterns to make prediction
                    home_wins = sum(1 for p in similar_patterns if p['actual_result'] == '1')
                    draws = sum(1 for p in similar_patterns if p['actual_result'] == 'X')
                    away_wins = sum(1 for p in similar_patterns if p['actual_result'] == '2')
                    total = len(similar_patterns)

                    if total >= 2:
                        best_outcome = '1' if home_wins >= draws and home_wins >= away_wins else ('X' if draws >= away_wins else '2')
                        confidence = max(home_wins, draws, away_wins) / total

                        if confidence >= 0.60:  # 60% confidence threshold for pattern-based
                            pred_odds = ft_1 if best_outcome == '1' else (ft_x if best_outcome == 'X' else ft_2)
                            decision = {
                                "prediction": best_outcome,
                                "market": "1X2",
                                "odds": pred_odds,
                                "confidence": confidence,
                                "rationale": f"Pattern-based: {best_outcome} ({confidence*100:.0f}%) from {total} similar matches"
                            }
                            print(f"  Pattern-based prediction: {best_outcome} ({confidence*100:.0f}%)")

            if decision:
                conf = decision.get('confidence', 0)
                print(f"  Decision: {decision['prediction']} on {decision['market']} @ {decision['odds']} (conf: {conf:.2%})")

                if PREDICTION_CONFIDENCE_MIN <= conf <= PREDICTION_CONFIDENCE_MAX:
                    prediction = {
                        "home": match['home'],
                        "away": match['away'],
                        "time": match['time'],
                        "kickoff_dt": match['kickoff_dt'],
                        "prediction": decision['prediction'],
                        "market": decision['market'],
                        "odds": decision['odds'],
                        "confidence": conf,
                        "rationale": decision.get('rationale', ''),
                        "ft_odds": ft_odds,
                        "ht_odds": ht_odds,
                        "h2h": h2h_stats,
                        "url": match_url
                    }
                    predictions.append(prediction)

                    # Save H2H snapshot
                    profile_analyzer.save_h2h_snapshot(
                        match['home'], match['away'], h2h_stats, f"PRED-{len(predictions)}", match['time']
                    )
                    # Save odds snapshot
                    sd = {
                        "home_team": match['home'], "away_team": match['away'],
                        "ft_1": ft_odds[0], "ft_x": ft_odds[1], "ft_2": ft_odds[2],
                        "ht_1": ht_odds[0] if ht_odds else None,
                        "ht_x": ht_odds[1] if ht_odds else None,
                        "ht_2": ht_odds[2] if ht_odds else None,
                        "kickoff_time": match['time'],
                        "booking_code": f"PRED-{len(predictions)}",
                        "market": decision['market'],
                        "prediction": decision['prediction'],
                        "odds": decision['odds']
                    }
                    profile_analyzer.save_odds_snapshot(sd)
                    print(f"  >>> HIGH CONFIDENCE PREDICTION ({conf:.0%})")
                else:
                    print(f"  Confidence {conf:.0%} outside range [{PREDICTION_CONFIDENCE_MIN:.0%}, {PREDICTION_CONFIDENCE_MAX:.0%}]")
            else:
                print(f"  Skipped: {msg}")

            await _safe_go_back(page)

        except Exception as e:
            print(f"  Error analyzing match: {e}")
            await _safe_go_back(page)

    # Save pending predictions and send Telegram
    if predictions:
        _save_pending_predictions(predictions)
        _send_predictions_telegram(predictions)
        print(f"\n[Prematch] {len(predictions)} high-confidence predictions sent to Telegram")
    else:
        msg = "No high-confidence predictions this cycle"
        print(f"\n[Prematch] {msg}")
        notification.send_notification(f"📭 *saint obi Prediction Report*\n{msg}")

    return predictions

async def _collect_matches(page):
    """Parse all match rows via JS evaluation. Constructs match URLs from IDs and team names."""
    matches = await page.evaluate("""
        () => {
            const rows = document.querySelectorAll('[data-op="label-prematch"]');
            const results = [];
            const slugify = (s) => s.replace(/\\s+/g, '_').replace(/[^\\w\\d_/-]/g, '').replace(/_+/g, '_');
            for (const row of rows) {
                const timeEl = row.querySelector('.m-time');
                const timeVal = timeEl ? timeEl.textContent.trim() : '';
                const teamEls = row.querySelectorAll('.team');
                const homeTeam = teamEls.length > 0 ? teamEls[0].textContent.trim() : '';
                const awayTeam = teamEls.length > 1 ? teamEls[1].textContent.trim() : '';
                const leagueEl = row.querySelector('.m-league-name');
                const league = leagueEl ? leagueEl.textContent.trim() : '';
                const oddsEls = row.querySelectorAll('[data-op="label-odds-amount"]');
                const odds = [];
                for (const oe of oddsEls) {
                    const v = parseFloat(oe.textContent.trim());
                    if (!isNaN(v) && v >= 1.01 && v <= 100) odds.push(v);
                }
                // Get real eventId from Vue props
                let eventId = '';
                try {
                    if (row.__vue__ && row.__vue__.$props && row.__vue__.$props.event) {
                        eventId = row.__vue__.$props.event.eventId || '';
                        if (eventId.startsWith('sr:match:')) eventId = eventId.replace('sr:match:', '');
                    }
                } catch(e) {}
                if (!homeTeam || !awayTeam || !eventId) continue;
                // Build league slug: replace ' - ' with '/', spaces with underscores
                let leagueSlug = '';
                if (league) {
                    leagueSlug = slugify(league.replace(/\\s*-\\s*/g, '/'));
                    leagueSlug = leagueSlug.replace(/\\/+/g, '/').replace(/\\/_/g, '/').replace(/_\\//g, '/');
                }
                const url = 'https://www.sportybet.com/ng/m/sport/football/'
                    + (leagueSlug ? leagueSlug + '/' : '')
                    + slugify(homeTeam) + '_vs_' + slugify(awayTeam) + '/sr:match:' + eventId;
                results.push({
                    home: homeTeam,
                    away: awayTeam,
                    time: timeVal,
                    ft_1: odds.length > 0 ? odds[0] : null,
                    ft_x: odds.length > 1 ? odds[1] : null,
                    ft_2: odds.length > 2 ? odds[2] : null,
                    url: url
                });
            }
            return results;
        }
    """)

    result = []
    for m in matches:
        result.append({
            'home': m['home'],
            'away': m['away'],
            'time': m['time'],
            'ft_odds': (m['ft_1'], m['ft_x'], m['ft_2']),
            'url': m['url']
        })

    print(f"[Prematch] Collected {len(result)} matches from page")
    return result

async def _collect_from_time_batches(page, max_hour=24):
    """Try time=1..24 URL parameter to collect matches from every hour slot."""
    all_batch = []
    existing_urls = set()
    empty_streak = 0
    for time_val in range(1, max_hour + 1):
        if empty_streak >= 3:
            print(f"[Prematch]   time={time_val}-{max_hour}: skipped (3 consecutive empty batches)")
            break
        time_url = f"https://www.sportybet.com/ng/m/sport/football/today?source=home&time={time_val}&sort=0"
        try:
            await asyncio.wait_for(
                page.goto(time_url, timeout=20000, waitUntil='domcontentloaded'),
                timeout=25
            )
            await stealth.stealth_sleep(2, 3)
            batch = await _collect_matches(page)
            new_count = 0
            for m in batch:
                if m['url'] not in existing_urls:
                    existing_urls.add(m['url'])
                    all_batch.append(m)
                    new_count += 1
            print(f"[Prematch]   time={time_val}: +{new_count} new matches")
            if new_count == 0:
                empty_streak += 1
            else:
                empty_streak = 0
        except Exception as e:
            print(f"[Prematch]   time={time_val}: error - {e}")
            continue
    # Navigate back to base URL
    try:
        await page.goto(PREMATCH_URL, timeout=20000, waitUntil='domcontentloaded')
        await stealth.stealth_sleep(2, 3)
    except:
        pass
    return all_batch

def _print_matches_table(matches, label="Matches"):
    """Print a compact table of matches with their odds and validity."""
    if not matches:
        print(f"[Prematch] {label}: none")
        return
    print(f"[Prematch] --- {label} ---")
    print(f"  {'VALID':<7} {'HOME':<20} {'AWAY':<20} {'TIME':<6} {'1':<8} {'X':<8} {'2':<8} {'URL'}")
    print(f"  {'-'*7} {'-'*20} {'-'*20} {'-'*6} {'-'*8} {'-'*8} {'-'*8} {'-'*20}")
    for m in matches:
        f1, fx, f2 = m.get('ft_odds', (None, None, None))
        o1 = f"{f1:.2f}" if f1 else "-"
        ox = f"{fx:.2f}" if fx else "-"
        o2 = f"{f2:.2f}" if f2 else "-"
        valid = m.get('valid', False)
        valid_tag = "OK" if valid else "NO"
        url = m.get('url', '')
        url_short = url.split('/sr:match:')[0].rsplit('/', 1)[-1][:25] if '/sr:match:' in url else url[:25]
        print(f"  {valid_tag:<7} {m['home'][:20]:<20} {m['away'][:20]:<20} {m.get('time', '?'):<6} {o1:<8} {ox:<8} {o2:<8} {url_short}")
    print(f"  {'-'*7} {'-'*20} {'-'*20} {'-'*6} {'-'*8} {'-'*8} {'-'*8} {'-'*20}")

async def _select_date(page, label):
    """Select a date from the date pulldown menu."""
    try:
        await page.evaluate(f"""
            () => {{
                const all = document.querySelectorAll('*');
                for (const el of all) {{
                    if (el.children.length === 0 && el.textContent.trim() === '{label}') {{
                        el.click();
                        return;
                    }}
                }}
            }}
        """)
        await stealth.stealth_sleep(1, 3)
    except:
        pass

def _extract_tab_text(soup):
    """Extract structured key-value pairs from tab content."""
    text = soup.get_text(separator='\n', strip=True)
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    return lines

def _save_tab_csv(match_dir, tab_name, lines):
    """Save extracted tab data lines as a CSV file."""
    if not lines:
        return
    path = os.path.join(match_dir, f"{tab_name}.csv")
    try:
        df = pd.DataFrame({"data": lines})
        df.to_csv(path, index=False)
    except:
        pass

async def _scrape_all_stats_tabs(page, match_slug, match_id):
    """Click Stats main tab, then iterate all sub-tabs, extract and save data."""
    h2h_stats = {
        "total_meetings": 0, "home_wins": 0, "draws": 0, "away_wins": 0,
        "home_goals": 0, "away_goals": 0, "highest_home_win": "",
        "home_league_pos": "", "away_league_pos": "",
        "home_form_pct": 0, "away_form_pct": 0,
        "home_form_last5": "", "away_form_last5": "",
        "home_avg_pts": 0, "away_avg_pts": 0,
        "home_avg_goals_scored": 0, "away_avg_goals_scored": 0,
        "home_avg_goals_conceded": 0, "away_avg_goals_conceded": 0,
        "season_home_goals_avg": 0, "season_away_goals_avg": 0,
        "home_btts_pct": 50, "away_btts_pct": 50,
        "home_over25_pct": 50, "away_over25_pct": 50,
        "home_ht_win_pct": 30, "away_ht_win_pct": 20,
        "home_fts_pct": 20, "away_fts_pct": 30,
        "home_cs_pct": 30, "away_cs_pct": 20,
        "home_win_prob": 45, "draw_prob": 28, "away_win_prob": 27,
        "win_prob_home_pct": 45, "win_prob_draw_pct": 28, "win_prob_away_pct": 27,
        "home_mp": 0, "home_pts": 0, "home_win_pct": 0,
        "home_total_goals": 0, "away_mp": 0, "away_pts": 0, "away_win_pct": 0,
        "away_total_goals": 0,
        "home_yellow_cards": 0, "home_total_cards": 0,
        "away_yellow_cards": 0, "away_total_cards": 0,
        "home_over15_pct": 50, "away_over15_pct": 50,
        "home_ht_over05_pct": 50, "away_ht_over05_pct": 50,
        "home_ht_over15_pct": 50, "away_ht_over15_pct": 50,
    }

    match_dir = os.path.join(profile_analyzer.CSV_DIR, 'match_stats', f"{match_slug}_{match_id}")
    os.makedirs(match_dir, exist_ok=True)

    try:
        # Click main Stats tab
        stats_clicked = await page.evaluate("""
            () => {
                const lis = document.querySelectorAll('li.m-nav-item');
                for (const li of lis) {
                    if (li.textContent.trim() === 'Stats') {
                        li.click();
                        return true;
                    }
                }
                return false;
            }
        """)
        if not stats_clicked:
            print(f"  [Stats] Main tab not found")
            return h2h_stats

        await stealth.stealth_sleep(2, 4)

        sub_tab_names = ['H2H', 'H2H(New)', 'Comparison', 'Probability']

        for tab_name in sub_tab_names:
            try:
                clicked = await asyncio.wait_for(page.evaluate(f"""
                    () => {{
                        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
                        for (const li of items) {{
                            if (li.textContent.trim() === '{tab_name}') {{
                                li.click();
                                return true;
                            }}
                        }}
                        return false;
                    }}
                """), timeout=3)
                if not clicked:
                    continue

                await asyncio.sleep(1.5)

                # Get the page content and extract data
                content = await page.content()
                soup = BeautifulSoup(content, 'html.parser')
                lines = _extract_tab_text(soup)
                _save_tab_csv(match_dir, tab_name, lines)

                # Parse relevant stats from H2H tab into h2h_stats dict
                if tab_name == 'H2H':
                    h2h_stats.update(await get_h2h_tab_data(page))
                elif tab_name == 'H2H(New)':
                    h2h_stats.update(await get_h2h_new_tab_data(page))
                elif tab_name == 'Probability':
                    prob_data = await _parse_probability_tab(soup)
                    h2h_stats.update(prob_data)

            except Exception as e:
                print(f"  [Stats/{tab_name}] {e}")
                continue

    except Exception as e:
        print(f"  [Stats tab note] {e}")

    return h2h_stats

async def _parse_probability_tab(soup):
    """Extract win probability data from Probability sub-tab."""
    data = {}
    text = soup.get_text(separator=' ', strip=True)
    # Look for percentage patterns like "45%" "28%" "27%" near "win" or "probability"
    import re
    pcts = re.findall(r'(\d+)%', text)
    if len(pcts) >= 3:
        try:
            data['home_win_prob'] = float(pcts[0])
            data['draw_prob'] = float(pcts[1])
            data['away_win_prob'] = float(pcts[2])
            data['win_prob_home_pct'] = float(pcts[0])
            data['win_prob_draw_pct'] = float(pcts[1])
            data['win_prob_away_pct'] = float(pcts[2])
        except:
            pass
    return data

async def _scrape_market_odds(page):
    """Scrape FT 1X2 and Halftime odds from the match page (Markets tab active by default)."""
    ft_odds = (None, None, None)
    ht_odds = (None, None, None)
    try:
        # FT 1X2 odds are directly visible on the match page
        ft_raw = await page.evaluate("""
            () => {
                const homeEl = document.querySelector('[data-op="1x2-home"]');
                const drawEl = document.querySelector('[data-op="1x2-draw"]');
                const awayEl = document.querySelector('[data-op="1x2-away"]');
                const extract = (el) => {
                    if (!el) return null;
                    const parts = el.textContent.trim().split(/\\s+/);
                    return parseFloat(parts[parts.length - 1]);
                };
                return { h: extract(homeEl), d: extract(drawEl), a: extract(awayEl) };
            }
        """)
        if ft_raw and ft_raw.get('h') is not None:
            ft_odds = (ft_raw['h'], ft_raw['d'], ft_raw['a'])

        # Halftime: click "Half" sub-tab
        try:
            half_tab = await page.evaluate("""
                () => {
                    const lis = document.querySelectorAll('li.m-sport-group-item');
                    for (const li of lis) {
                        if (li.textContent.trim() === 'Half') {
                            li.click();
                            return true;
                        }
                    }
                    return false;
                }
            """)
            await stealth.stealth_sleep(1, 2)
            ht_raw = await page.evaluate("""
                () => {
                    const homeEl = document.querySelector('[data-op="1x2-home"]');
                    const drawEl = document.querySelector('[data-op="1x2-draw"]');
                    const awayEl = document.querySelector('[data-op="1x2-away"]');
                    const extract = (el) => {
                        if (!el) return null;
                        const parts = el.textContent.trim().split(/\\s+/);
                        return parseFloat(parts[parts.length - 1]);
                    };
                    return { h: extract(homeEl), d: extract(drawEl), a: extract(awayEl) };
                }
            """)
            if ht_raw and ht_raw.get('h') is not None:
                ht_odds = (ht_raw['h'], ht_raw['d'], ht_raw['a'])
        except:
            pass
    except Exception as e:
        print(f"  [Markets note] {e}")
    return ft_odds, ht_odds

async def _safe_go_back(page):
    """Navigate back to prematch list."""
    try:
        await asyncio.wait_for(
            page.goto(PREMATCH_URL, timeout=15000, waitUntil='domcontentloaded'),
            timeout=18
        )
        await stealth.stealth_sleep(1, 3)
    except:
        pass

def _save_pending_predictions(predictions):
    """Save high-confidence predictions to CSV for settlement tracking."""
    rows = []
    for p in predictions:
        rows.append({
            "TIMESTAMP": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "HOME_TEAM": p['home'],
            "AWAY_TEAM": p['away'],
            "KICKOFF_TIME": p['time'],
            "KICKOFF_DATETIME": p['kickoff_dt'].strftime("%Y-%m-%d %H:%M"),
            "MARKET": p['market'],
            "PREDICTION": p['prediction'],
            "ODDS": p['odds'],
            "CONFIDENCE": p['confidence'],
            "FT_1": p['ft_odds'][0],
            "FT_X": p['ft_odds'][1],
            "FT_2": p['ft_odds'][2],
            "MATCH_URL": p['url'],
            "STATUS": "Pending",
            "ACTUAL_RESULT": "",
            "WAS_CORRECT": "",
            "SETTLEMENT_DATE": ""
        })
    df_new = pd.DataFrame(rows)
    if os.path.exists(PREDICTIONS_PENDING_PATH):
        try:
            df_old = pd.read_csv(PREDICTIONS_PENDING_PATH)
            df_combined = pd.concat([df_old, df_new], ignore_index=True)
            df_combined.to_csv(PREDICTIONS_PENDING_PATH, index=False)
        except:
            df_new.to_csv(PREDICTIONS_PENDING_PATH, index=False)
    else:
        df_new.to_csv(PREDICTIONS_PENDING_PATH, index=False)
    print(f"[Prematch] Saved {len(predictions)} pending predictions to CSV")

def _send_predictions_telegram(predictions):
    """Send all predictions in a single Telegram message."""
    lines = []
    for i, p in enumerate(predictions, 1):
        kick_str = p['kickoff_dt'].strftime('%a %d %b %H:%M')
        lines.append(
            f"{i}. *{p['home']} vs {p['away']}*\n"
            f"   🎯 {p['prediction']} on {p['market']} @ {p['odds']} | {p['confidence']:.0%} conf\n"
            f"   🕐 {kick_str}\n"
            f"   {p['rationale']}"
        )

    message = (
        f"🔵 *saint obi Predictions ({len(predictions)})* 🔵\n\n"
        + "\n".join(lines) +
        f"\n\nAdvance: only adult, realtime current market."
    )
    notification.send_notification(message)
    print(f"  Sent Telegram batch: {len(predictions)} predictions")
