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
WINDOW_MIN_HOURS = getattr(config, 'MATCH_WINDOW_MIN_HOURS', 1)
WINDOW_MAX_HOURS = getattr(config, 'MATCH_WINDOW_MAX_HOURS', 24)
MIN_MATCHES_IN_REPORT = getattr(config, 'MIN_MATCHES_IN_REPORT', 4)
MAX_MATCHES_IN_REPORT = getattr(config, 'MAX_MATCHES_IN_REPORT', 8)
TARGET_COMBINED_ODDS = getattr(config, 'TARGET_COMBINED_ODDS', 200.0)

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
    lower = now + timedelta(hours=WINDOW_MIN_HOURS)
    upper = now + timedelta(hours=WINDOW_MAX_HOURS)

    # Collect matches from Today (base page)
    matches = await _collect_matches(page)

    # Validate ALL matches upfront so tables show correct VALID column
    for m in matches:
        f1, fx, f2 = m.get('ft_odds', (None, None, None))
        if f1 and fx and f2:
            val = profile_analyzer.validate_odds(f1, fx, f2)
            m['valid'] = val["valid"]
            m['valid_type'] = val.get("type", "") if val["valid"] else val.get("reason", "invalid")
        else:
            m['valid'] = False
            m['valid_type'] = "missing odds"

    print(f"[Prematch] Total matches collected: {len(matches)}")
    _print_matches_table(matches, "ALL matches found")

    # Filter to [now+1h, now+24h] window and compute combined odds (only count FT-valid matches)
    upcoming = []
    combined_odds = 1.0
    for m in matches:
        try:
            t = datetime.strptime(m['time'], '%H:%M').time()
            kickoff = datetime.combine(now.date(), t)
            if kickoff < now:
                kickoff += timedelta(days=1)
            if lower <= kickoff <= upper:
                m['kickoff_dt'] = kickoff
                upcoming.append(m)
                if m['valid']:
                    combined_odds *= m['ft_odds'][1]
        except Exception:
            pass

    _print_matches_table(
        upcoming,
        f"Matches in {WINDOW_MIN_HOURS}-{WINDOW_MAX_HOURS}h window (combined odds: {combined_odds:.1f})"
    )

    # If today's window doesn't reach the target, also fold in Tomorrow's early kickoffs
    if combined_odds < TARGET_COMBINED_ODDS:
        print(f"[Prematch] Today insufficient (combined odds: {combined_odds:.1f} "
              f"< {TARGET_COMBINED_ODDS:.0f}). Trying Tomorrow...")
        await _select_date(page, "Tomorrow")
        await stealth.stealth_sleep(2, 4)
        tomorrow_matches = await _collect_matches(page)
        for m in tomorrow_matches:
            f1, fx, f2 = m.get('ft_odds', (None, None, None))
            if f1 and fx and f2:
                val = profile_analyzer.validate_odds(f1, fx, f2)
                m['valid'] = val["valid"]
                m['valid_type'] = val.get("type", "") if val["valid"] else val.get("reason", "invalid")
            else:
                m['valid'] = False
                m['valid_type'] = "missing odds"
        for m in tomorrow_matches:
            try:
                t = datetime.strptime(m['time'], '%H:%M').time()
                kickoff = datetime.combine((now + timedelta(days=1)).date(), t)
                if lower <= kickoff <= upper:
                    m['kickoff_dt'] = kickoff
                    upcoming.append(m)
                    if m['valid']:
                        combined_odds *= m['ft_odds'][1]
            except Exception:
                pass
        _print_matches_table(upcoming, f"After Tomorrow (combined odds: {combined_odds:.1f})")

    print(f"[Prematch] Analyzing {len(upcoming)} matches (combined odds: {combined_odds:.1f})...")

    predictions = []
    # We iterate up to 25 candidates but stop once the report is full.
    for match in upcoming[:25]:
        if len(predictions) >= MAX_MATCHES_IN_REPORT:
            print(f"[Prematch] Report cap ({MAX_MATCHES_IN_REPORT}) reached, stopping scan.")
            break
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
                # DOM extraction + toggle clicks + Table tab now takes longer than 20s.
                # Give it a generous 90s budget; skip only if the widget truly hangs.
                h2h_stats = await asyncio.wait_for(
                    _scrape_all_stats_tabs(
                        page, match_slug, match_id,
                        home_team=match['home'], away_team=match['away']
                    ),
                    timeout=90,
                )
            except asyncio.TimeoutError:
                print(f"  [Stats] timed out — no stats captured, match will be skipped")
                h2h_stats = {}

            if (not ft_odds or ft_odds[0] is None) and (not ht_odds or ht_odds[0] is None):
                print(f"  No odds found, skipping")
                await _safe_go_back(page)
                continue

            match['ft_odds'] = ft_odds
            match['ht_odds'] = ht_odds
            match['h2h'] = h2h_stats
            match['url'] = match_url

            # Validate FT odds
            ft_valid = False
            if ft_odds and ft_odds[0] is not None:
                ft_val = profile_analyzer.validate_odds(ft_odds[0], ft_odds[1], ft_odds[2])
                ft_valid = ft_val["valid"]

            # Validate HT 1X2 odds (home/away 2.00-6.50 and draw in HT_X list)
            ht_valid = False
            if ht_odds and ht_odds[0] is not None:
                ht_val = profile_analyzer.validate_ht_odds(ht_odds[0], ht_odds[1], ht_odds[2])
                ht_valid = ht_val["valid"]

            if not ft_valid and not ht_valid:
                print(f"  Neither FT nor HT odds qualify")
                await _safe_go_back(page)
                continue

            # Track initial odds for movement analysis
            try:
                odds_pattern_analyzer.track_odds_movement(match_url, ft_odds, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            except:
                pass

            # ---- Fetch pre-match news across the 8 configured sites ----
            #   Runs in a background thread so it overlaps with the browser
            #   sitting idle after stats extraction.  Empty result on any
            #   failure — news is a signal booster, never a hard requirement.
            news_signals = {"home_team_delta": 0.0, "away_team_delta": 0.0, "notes": []}
            try:
                import match_news, concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as _ex:
                    fut = _ex.submit(match_news.fetch_match_news, match['home'], match['away'])
                    news_signals = fut.result(timeout=25)
                if news_signals.get("notes"):
                    print(f"  [News] {len(news_signals['notes'])} signal(s) "
                          f"(home Δ={news_signals['home_team_delta']}, "
                          f"away Δ={news_signals['away_team_delta']})")
                    for n in news_signals["notes"][:3]:
                        print(f"     - {n}")
            except Exception as e:
                print(f"  [News] fetch failed ({e}); proceeding with stats only")

            # ---- Analyze FT market ----
            if ft_valid:
                print(f"  [FT] H={ft_odds[0]} X={ft_odds[1]} A={ft_odds[2]}")
                try:
                    odds_analysis = odds_pattern_analyzer.analyze_odds_placement_logic(h2h_stats, ft_odds)
                    print(f"  Odds Logic: {odds_analysis['overall_odds_logic']}")
                    match['_FT_1X2_odds_logic'] = odds_analysis['overall_odds_logic']
                except Exception:
                    odds_analysis = None
                ft_decision, ft_msg = profile_analyzer.analyze_and_predict(
                    match['home'], match['away'], ft_odds, ht_odds, h2h_stats, odds_analysis,
                    market="FT_1X2", news_signals=news_signals,
                )
                _save_prediction_if_confident(predictions, match, ft_decision, ft_msg, "FT 1X2", ft_odds, h2h_stats)
            else:
                print(f"  [FT] Skipped (odds outside range)")

            # ---- Analyze HT market (independent of FT) ----
            if ht_valid:
                print(f"  [HT] H={ht_odds[0]} X={ht_odds[1]} A={ht_odds[2]}")
                try:
                    odds_analysis = odds_pattern_analyzer.analyze_odds_placement_logic(h2h_stats, ht_odds)
                    print(f"  Odds Logic: {odds_analysis['overall_odds_logic']}")
                    match['_HT_1X2_odds_logic'] = odds_analysis['overall_odds_logic']
                except Exception:
                    odds_analysis = None
                ht_decision, ht_msg = profile_analyzer.analyze_and_predict(
                    match['home'], match['away'], ft_odds, ht_odds, h2h_stats, odds_analysis,
                    market="HT_1X2", news_signals=news_signals,
                )
                _save_prediction_if_confident(predictions, match, ht_decision, ht_msg, "HT 1X2", ht_odds, h2h_stats)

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
        qualified = [m for m in upcoming if m.get('valid')]
        if qualified:
            blocks = []
            for m in qualified:
                kick_str = m.get('kickoff_dt').strftime('%a %d %b %H:%M') if m.get('kickoff_dt') else m.get('time', '?')
                for market in ["FT 1X2", "HT 1X2"]:
                    mk = market.replace(" ", "_")
                    pred = m.get(f'_{mk}_pred')
                    conf = m.get(f'_{mk}_conf')
                    reason = m.get(f'_{mk}_reason')
                    odds_val = m.get(f'_{mk}_odds')
                    mkt_odds = m.get(f'_{mk}_mkt_odds') or m.get('ft_odds', ())
                    odds_str = f"1={mkt_odds[0]} X={mkt_odds[1]} 2={mkt_odds[2]}" if mkt_odds and len(mkt_odds) >= 3 else ""
                    draw_odd = f"{mkt_odds[1]:.2f}" if mkt_odds and len(mkt_odds) > 1 and mkt_odds[1] else "-"
                    odds_logic = m.get(f'_{mk}_odds_logic', '')
                    h2h_stats = m.get(f'_{mk}_h2h') or m.get('h2h', {})
                    human_reason = _build_human_reason(pred or '?', odds_logic, h2h_stats, mkt_odds) if pred else (reason or 'No analysis')
                    lines = [
                        f"{m['home']} vs {m['away']}",
                        f"Market Odds: {odds_str}",
                        f"Date And Time: {kick_str}",
                        f"market in focus: {market}",
                    ]
                    if pred and conf is not None:
                        lines.append(f"prediction: {pred} @ {odds_val}")
                        lines.append(f"prediction confidence: {conf:.0%}")
                        lines.append(f"reason for  prediction: {human_reason}")
                    else:
                        res = m.get(f'_{mk}_result', 'No analysis')
                        lines.append(f"prediction: {res}")
                        lines.append(f"prediction confidence: -")
                        lines.append(f"reason for  prediction: -")
                    lines.append(f"estimated total score: {draw_odd}")
                    blocks.append("\n".join(lines))
            notification.send_notification(
                "📭 saint obi Report\n\n" + "\n\n".join(blocks)
            )

    return predictions

def _save_prediction_if_confident(predictions, match, decision, msg, market_label, mkt_odds=None, h2h_stats=None):
    """Save prediction if confidence is in range; print status either way."""
    mk = market_label.replace(" ", "_")
    if not decision:
        print(f"  [{market_label}] Skipped: {msg}")
        match[f'_{mk}_result'] = f"Skipped: {msg}"
        return
    conf = decision.get('confidence', 0)
    print(f"  [{market_label}] Decision: {decision['prediction']} @ {decision['odds']} (conf: {conf:.2%})")
    match[f'_{mk}_pred'] = decision['prediction']
    match[f'_{mk}_odds'] = decision['odds']
    match[f'_{mk}_conf'] = conf
    match[f'_{mk}_reason'] = decision.get('rationale', msg)
    match[f'_{mk}_h2h'] = h2h_stats
    match[f'_{mk}_mkt_odds'] = mkt_odds or match.get('ft_odds', ())
    if not (PREDICTION_CONFIDENCE_MIN <= conf <= PREDICTION_CONFIDENCE_MAX):
        print(f"  Confidence {conf:.0%} outside range [{PREDICTION_CONFIDENCE_MIN:.0%}, {PREDICTION_CONFIDENCE_MAX:.0%}]")
        return
    ft_odds = match.get('ft_odds', (None, None, None))
    ht_odds = match.get('ht_odds', (None, None, None))
    prediction = {
        "home": match['home'], "away": match['away'],
        "time": match['time'], "kickoff_dt": match['kickoff_dt'],
        "prediction": decision['prediction'], "market": market_label,
        "odds": decision['odds'], "confidence": conf,
        "rationale": decision.get('rationale', ''),
        "ft_odds": ft_odds, "ht_odds": ht_odds,
        "h2h": match.get('h2h', {}), "url": match.get('url', ''),
        "mkt_odds": match.get(f'_{mk}_mkt_odds', ft_odds),
        "h2h_stats": h2h_stats,
        "odds_logic": match.get(f'_{mk}_odds_logic', ''),
    }
    predictions.append(prediction)
    profile_analyzer.save_h2h_snapshot(
        match['home'], match['away'], match.get('h2h', {}),
        f"PRED-{len(predictions)}", match['time']
    )
    sd = {
        "home_team": match['home'], "away_team": match['away'],
        "ft_1": ft_odds[0], "ft_x": ft_odds[1], "ft_2": ft_odds[2],
        "ht_1": ht_odds[0] if ht_odds else None,
        "ht_x": ht_odds[1] if ht_odds else None,
        "ht_2": ht_odds[2] if ht_odds else None,
        "kickoff_time": match['time'],
        "booking_code": f"PRED-{len(predictions)}",
        "market": market_label, "prediction": decision['prediction'],
        "odds": decision['odds']
    }
    profile_analyzer.save_odds_snapshot(sd)
    print(f"  >>> HIGH CONFIDENCE {market_label} PREDICTION ({conf:.0%})")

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

def _print_matches_table(matches, label="Matches"):
    """Print clean table of matches with their odds."""
    if not matches:
        print(f"[Prematch] {label}: none")
        return
    qualified = [m for m in matches if m.get('valid')]
    print(f"[Prematch] --- {label} ({len(qualified)} qualified / {len(matches)} total) ---")
    if qualified:
        print(f"  {'HOME':<22} {'AWAY':<22} {'TIME':<6} {'1':<8} {'X':<8} {'2':<8} {'TYPE'}")
        print(f"  {'-'*22} {'-'*22} {'-'*6} {'-'*8} {'-'*8} {'-'*8} {'-'*15}")
        for m in qualified:
            f1, fx, f2 = m.get('ft_odds', (None, None, None))
            o1 = f"{f1:.2f}" if f1 else "-"
            ox = f"{fx:.2f}" if fx else "-"
            o2 = f"{f2:.2f}" if f2 else "-"
            vtype = m.get('valid_type', '?')[:15]
            print(f"  {m['home'][:22]:<22} {m['away'][:22]:<22} {m.get('time', '?'):<6} {o1:<8} {ox:<8} {o2:<8} {vtype}")
        print(f"  {'-'*22} {'-'*22} {'-'*6} {'-'*8} {'-'*8} {'-'*8} {'-'*15}")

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

async def _scrape_all_stats_tabs(page, match_slug, match_id, home_team="", away_team=""):
    """
    Click the Stats main tab, iterate its sub-tabs (H2H, H2H(New), Probability,
    Table — the four the bot analyses), and extract data via DOM queries.
    Missing fields are LEFT OUT of the returned dict.
    """
    from history_scraper import get_table_tab_data

    h2h_stats = {}
    match_dir = os.path.join(profile_analyzer.CSV_DIR, 'match_stats', f"{match_slug}_{match_id}")
    os.makedirs(match_dir, exist_ok=True)

    try:
        # Click main Stats tab
        stats_clicked = await page.evaluate("""
            () => {
                const lis = document.querySelectorAll('li.m-nav-item');
                for (const li of lis) {
                    if (li.textContent.trim() === 'Stats') { li.click(); return true; }
                }
                return false;
            }
        """)
        if not stats_clicked:
            print(f"  [Stats] Main tab not found")
            return h2h_stats

        # Wait for the stats surface to actually mount
        try:
            await page.waitForFunction(
                "() => document.querySelectorAll('li.m-type-item.m-snap-nav-item').length > 0",
                {'timeout': 10000, 'polling': 500}
            )
        except Exception:
            pass
        await stealth.stealth_sleep(1, 2)

        # Order matters: H2H(New) mounts the .sr-hth widget which some other tabs
        # share; Table is opened last so its own toggle clicks don't fight the
        # season-stats toggles from the H2H tab.
        sub_tab_names = ['H2H', 'H2H(New)', 'Probability', 'Table']

        for tab_name in sub_tab_names:
            try:
                clicked = await asyncio.wait_for(page.evaluate(f"""
                    () => {{
                        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
                        for (const li of items) {{
                            if (li.textContent.trim() === '{tab_name}') {{ li.click(); return true; }}
                        }}
                        return false;
                    }}
                """), timeout=3)
                if not clicked:
                    continue

                if tab_name == 'H2H':
                    h2h_stats.update(await get_h2h_tab_data(page))
                elif tab_name == 'H2H(New)':
                    h2h_stats.update(await get_h2h_new_tab_data(page))
                elif tab_name == 'Probability':
                    h2h_stats.update(await _parse_probability_tab(page))
                elif tab_name == 'Table':
                    h2h_stats.update(await get_table_tab_data(page, home_team, away_team))

                # Archive a plain-text snapshot of the tab for offline debugging
                content = await page.content()
                soup = BeautifulSoup(content, 'html.parser')
                lines = _extract_tab_text(soup)
                _save_tab_csv(match_dir, tab_name, lines)

            except Exception as e:
                print(f"  [Stats/{tab_name}] {e}")
                continue

    except Exception as e:
        print(f"  [Stats tab note] {e}")

    return h2h_stats


async def _parse_probability_tab(page):
    """
    Extract BOTH probability triples (Final Result + Halftime Result) from the
    Probability sub-tab via DOM queries against .sr-winprobability's two
    .sr-triplestackedchart children.

    Returns keys:
      win_prob_home_pct, win_prob_draw_pct, win_prob_away_pct  (Final Result — headline)
      final_prob_home_pct, final_prob_draw_pct, final_prob_away_pct  (aliases)
      ht_prob_home_pct, ht_prob_draw_pct, ht_prob_away_pct  (Halftime Result)
    Missing fields are OMITTED.
    """
    from history_scraper import wait_for_stats_content
    # Wait for the actual widget to mount
    try:
        await page.waitForSelector('.sr-winprobability', {'timeout': 20000})
    except Exception:
        return {}
    ok = await wait_for_stats_content(page, ['Win Probability', 'Final Result'], timeout=10000)
    if not ok:
        return {}

    return await page.evaluate(r"""
        () => {
            const out = {};
            const wp = document.querySelector('.sr-winprobability');
            if (!wp) return out;

            const numOf = (s) => {
                const m = String(s).match(/-?\d+(?:\.\d+)?/);
                return m ? parseFloat(m[0]) : null;
            };

            // Two triple-stacked charts inside .sr-winprobability__bars-charts:
            //   [0] = Final Result   [1] = Halftime Result
            const charts = wp.querySelectorAll('.sr-triplestackedchart');
            const readChart = (chart) => {
                if (!chart) return null;
                // Home value: .sr-triplestackedchart__stack-number.srt-home-1
                // Draw value: .sr-triplestackedchart__stack-middle-number
                // Away value: .sr-triplestackedchart__stack-number.srt-away-1
                const homeEl = chart.querySelector('.sr-triplestackedchart__stack-number.srt-home-1');
                const drawEl = chart.querySelector('.sr-triplestackedchart__stack-middle-number');
                const awayEl = chart.querySelector('.sr-triplestackedchart__stack-number.srt-away-1');
                return {
                    home: numOf(homeEl && homeEl.textContent),
                    draw: numOf(drawEl && drawEl.textContent),
                    away: numOf(awayEl && awayEl.textContent),
                };
            };

            const final = readChart(charts[0]);
            const half  = readChart(charts[1]);

            if (final) {
                if (final.home !== null) {
                    out.win_prob_home_pct = final.home;
                    out.home_win_prob     = final.home;
                    out.final_prob_home_pct = final.home;
                }
                if (final.draw !== null) {
                    out.win_prob_draw_pct = final.draw;
                    out.draw_prob         = final.draw;
                    out.final_prob_draw_pct = final.draw;
                }
                if (final.away !== null) {
                    out.win_prob_away_pct = final.away;
                    out.away_win_prob     = final.away;
                    out.final_prob_away_pct = final.away;
                }
            }
            if (half) {
                if (half.home !== null) out.ht_prob_home_pct = half.home;
                if (half.draw !== null) out.ht_prob_draw_pct = half.draw;
                if (half.away !== null) out.ht_prob_away_pct = half.away;
            }
            return out;
        }
    """)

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
    """
    Save high-confidence predictions to CSV for settlement tracking.
    Deduplicates against existing rows on (home, away, kickoff, market) — prevents the
    hourly --loop from writing the same prediction 5+ times before kickoff.
    Persists the H2H feature bag so settlement can log real features into decision_log.
    """
    df_old = None
    if os.path.exists(PREDICTIONS_PENDING_PATH):
        try:
            df_old = pd.read_csv(PREDICTIONS_PENDING_PATH)
        except Exception:
            df_old = None

    existing_keys = set()
    if df_old is not None and not df_old.empty:
        for _, r in df_old.iterrows():
            existing_keys.add((
                str(r.get('HOME_TEAM', '')).strip().lower(),
                str(r.get('AWAY_TEAM', '')).strip().lower(),
                str(r.get('KICKOFF_DATETIME', '')).strip(),
                str(r.get('MARKET', '')).strip(),
            ))

    rows = []
    for p in predictions:
        key = (
            str(p['home']).strip().lower(),
            str(p['away']).strip().lower(),
            p['kickoff_dt'].strftime("%Y-%m-%d %H:%M"),
            str(p['market']).strip(),
        )
        if key in existing_keys:
            continue
        existing_keys.add(key)

        h2h = p.get('h2h', {}) or {}
        ht_odds = p.get('ht_odds') or (None, None, None)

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
            "HT_1": ht_odds[0], "HT_X": ht_odds[1], "HT_2": ht_odds[2],
            "MATCH_URL": p['url'],
            # persisted stats — settlement uses these when writing decision_log
            "TOTAL_MEETINGS": h2h.get("total_meetings"),
            "HOME_WINS": h2h.get("home_wins"),
            "DRAWS": h2h.get("draws"),
            "AWAY_WINS": h2h.get("away_wins"),
            "HOME_LEAGUE_POS": h2h.get("home_league_pos"),
            "AWAY_LEAGUE_POS": h2h.get("away_league_pos"),
            "HOME_FORM_LAST5": h2h.get("home_form_last5"),
            "AWAY_FORM_LAST5": h2h.get("away_form_last5"),
            "HOME_WIN_PROB": h2h.get("win_prob_home_pct"),
            "DRAW_PROB": h2h.get("win_prob_draw_pct"),
            "AWAY_WIN_PROB": h2h.get("win_prob_away_pct"),
            "HOME_AVG_GOALS": h2h.get("home_avg_goals_scored"),
            "AWAY_AVG_GOALS": h2h.get("away_avg_goals_scored"),
            "HOME_BTTS_PCT": h2h.get("home_btts_pct"),
            "AWAY_BTTS_PCT": h2h.get("away_btts_pct"),
            "HOME_OVER25_PCT": h2h.get("home_over25_pct"),
            "AWAY_OVER25_PCT": h2h.get("away_over25_pct"),
            "STATUS": "Pending",
            "ACTUAL_RESULT": "",
            "WAS_CORRECT": "",
            "SETTLEMENT_DATE": ""
        })

    if not rows:
        print(f"[Prematch] All {len(predictions)} predictions were duplicates of existing pending rows — none added.")
        return

    df_new = pd.DataFrame(rows)
    if df_old is not None and not df_old.empty:
        df_combined = pd.concat([df_old, df_new], ignore_index=True)
        df_combined.to_csv(PREDICTIONS_PENDING_PATH, index=False)
    else:
        df_new.to_csv(PREDICTIONS_PENDING_PATH, index=False)
    print(f"[Prematch] Saved {len(rows)} new pending predictions to CSV "
          f"({len(predictions) - len(rows)} were duplicates and skipped)")

def _build_human_reason(prediction_label, odds_logic, h2h, mkt_odds):
    h = h2h or {}
    meetings = h.get('total_meetings', 0)
    home_wins = h.get('home_wins', 0)
    away_wins = h.get('away_wins', 0)
    draws = h.get('draws', 0)
    h_form = h.get('home_form_last5', '')
    a_form = h.get('away_form_last5', '')
    h_pos = h.get('home_league_pos', '')
    a_pos = h.get('away_league_pos', '')
    home_win_pct = (home_wins / meetings * 100) if meetings > 0 else 0
    away_win_pct = (away_wins / meetings * 100) if meetings > 0 else 0
    draw_pct = (draws / meetings * 100) if meetings > 0 else 0

    parts = []
    if odds_logic:
        parts.append(f"Odds suggest {odds_logic}")

    if meetings > 0:
        if home_win_pct > 50:
            parts.append(f"home has won {home_win_pct:.0f}% of {meetings} meetings")
        elif away_win_pct > 50:
            parts.append(f"away has won {away_win_pct:.0f}% of {meetings} meetings")
        elif draw_pct > 40:
            parts.append(f"{draw_pct:.0f}% of {meetings} meetings ended draw")

    if h_form:
        parts.append(f"home form: {h_form}")
    if a_form:
        parts.append(f"away form: {a_form}")
    if h_pos:
        parts.append(f"home pos: {h_pos}")
    if a_pos:
        parts.append(f"away pos: {a_pos}")

    pred_map = {"1": "home", "X": "draw", "2": "away"}
    pred_name = pred_map.get(prediction_label, prediction_label)
    parts.append(f"i go for {pred_name}")

    return ", ".join(parts) if parts else f"prediction based on analysis"

def _send_predictions_telegram(predictions):
    """Send all predictions in a single Telegram message."""
    blocks = []
    for p in predictions:
        kick_str = p['kickoff_dt'].strftime('%a %d %b %H:%M') if p.get('kickoff_dt') else p.get('time', '?')
        mkt = p.get('mkt_odds') or p.get('ft_odds', ())
        odds_str = f"1={mkt[0]} X={mkt[1]} 2={mkt[2]}" if mkt and len(mkt) >= 3 else ""
        draw_odd = f"{mkt[1]:.2f}" if mkt and len(mkt) > 1 and mkt[1] else "-"
        reason = _build_human_reason(
            p['prediction'], p.get('odds_logic', ''),
            p.get('h2h_stats') or p.get('h2h', {}), p.get('mkt_odds', [])
        )
        blocks.append("\n".join([
            f"{p['home']} vs {p['away']}",
            f"Market Odds: {odds_str}",
            f"Date And Time: {kick_str}",
            f"market in focus: {p['market']}",
            f"prediction: {p['prediction']} @ {p['odds']}",
            f"prediction confidence: {p['confidence']:.0%}",
            f"reason for  prediction: {reason}",
            f"estimated total score: {draw_odd}",
        ]))
    notification.send_notification(
        "📭 saint obi Report\n\n" + "\n\n".join(blocks)
    )
    print(f"  Sent Telegram batch: {len(predictions)} predictions")
