import asyncio
import os
import sys
import pandas as pd
from datetime import datetime
from pyppeteer import launch
from bs4 import BeautifulSoup

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import config
import profile_analyzer
import stealth
from Login import Login_to

H2H_TAB_FIELDS = [
    "total_meetings", "home_wins", "draws", "away_wins",
    "home_goals", "away_goals", "highest_home_win",
    "home_avg_pts", "away_avg_pts",
    "home_avg_goals_scored", "away_avg_goals_scored",
    "home_league_pos", "away_league_pos",
    "home_form_pct", "away_form_pct",
    "home_form_last5", "away_form_last5",
]

H2H_NEW_FIELDS = [
    "season_home_goals_avg", "season_away_goals_avg",
    "home_btts_pct", "away_btts_pct",
    "home_over15_pct", "away_over15_pct",
    "home_over25_pct", "away_over25_pct",
    "home_ht_over05_pct", "away_ht_over05_pct",
    "home_ht_over15_pct", "away_ht_over15_pct",
    "home_win_prob", "draw_prob", "away_win_prob",
    "win_prob_home_pct", "win_prob_draw_pct", "win_prob_away_pct",
    "home_mp", "home_pts", "home_win_pct",
    "home_ht_win_pct", "home_fts_pct", "home_cs_pct",
    "home_total_goals", "home_avg_goals_conceded",
    "home_yellow_cards", "home_total_cards",
    "away_mp", "away_pts", "away_win_pct",
    "away_ht_win_pct", "away_fts_pct", "away_cs_pct",
    "away_total_goals", "away_avg_goals_conceded",
    "away_yellow_cards", "away_total_cards",
]

async def get_h2h_tab_data(page):
    data = {}
    try:
        content = await page.content()
        soup = BeautifulSoup(content, 'html.parser')
        text = soup.get_text(separator=' ', strip=True)
        # League position & form
        for line in text.split('\n'):
            low = line.lower().strip()
            if 'league position' in low or 'league pos' in low:
                data['home_league_pos'] = line
            if '%' in low and 'form' in low:
                parts = line.split()
                for p in parts:
                    if '%' in p:
                        try:
                            data['home_form_pct'] = float(p.replace('%',''))
                        except: pass
                        break
        # Form strings (W/D/L)
        for elem in soup.find_all(text=True):
            t = elem.strip()
            if t and all(c in 'WDL' for c in t) and len(t) == 5:
                if 'home_form_last5' not in data:
                    data['home_form_last5'] = t
                elif 'away_form_last5' not in data:
                    data['away_form_last5'] = t
        # Previous meetings
        prev_meets = soup.find_all(text=lambda x: x and 'Wins' in x)
        for pm in prev_meets[:2]:
            parts = pm.parent.get_text(strip=True).split()
            for i, p in enumerate(parts):
                if p == 'Wins':
                    try:
                        if 'home_wins' not in data:
                            data['home_wins'] = int(parts[i+1])
                        elif 'away_wins' not in data:
                            data['away_wins'] = int(parts[i+1])
                    except: pass
                elif p == 'Draws':
                    try:
                        data['draws'] = int(parts[i+1])
                    except: pass
        # Averages
        avg_sections = soup.find_all(text=lambda x: x and 'Averages' in x)
        for av in avg_sections:
            parent = av.parent
            siblings = parent.find_all(text=True)
            for s in siblings:
                s = s.strip()
                try:
                    val = float(s)
                    if 'home_avg_pts' not in data:
                        data['home_avg_pts'] = val
                    elif 'away_avg_pts' not in data:
                        data['away_avg_pts'] = val
                    elif 'home_avg_goals_scored' not in data:
                        data['home_avg_goals_scored'] = val
                    elif 'away_avg_goals_scored' not in data:
                        data['away_avg_goals_scored'] = val
                except: pass
    except Exception as e:
        print(f"  [H2H Tab Parse Error] {e}")
    return data

async def get_h2h_new_tab_data(page):
    data = {}
    try:
        content = await page.content()
        soup = BeautifulSoup(content, 'html.parser')
        text = soup.get_text(separator=' ', strip=True)
        # Win probability
        for line in text.split('\n'):
            low = line.strip()
            if '%' in low and 'JEL' in low:
                parts = low.split()
                for i, p in enumerate(parts):
                    if p == '%':
                        try:
                            prev = parts[i-1]
                            val = float(prev)
                            if 'win_prob_home_pct' not in data:
                                data['win_prob_home_pct'] = val
                            elif 'win_prob_away_pct' not in data:
                                data['win_prob_away_pct'] = val
                        except: pass
            if 'Draw' in low and '%' in low:
                parts = low.split()
                for p in parts:
                    try:
                        data['win_prob_draw_pct'] = float(p.replace('%',''))
                    except: pass
        # Percentage fields
        pct_fields = [
            ("btts", "btts_pct"), ("over 1.5", "over15_pct"),
            ("over 2.5", "over25_pct"), ("ht win", "ht_win_pct"),
            ("fts", "fts_pct"), ("cs", "cs_pct")
        ]
        for line in text.split('\n'):
            low = line.lower().strip()
            for kw, field in pct_fields:
                if kw in low and '%' in low:
                    parts = low.split()
                    for p in parts:
                        if '%' in p:
                            try:
                                val = float(p.replace('%',''))
                                f_home = f"home_{field}"
                                f_away = f"away_{field}"
                                if f_home not in data:
                                    data[f_home] = val
                                elif f_away not in data:
                                    data[f_away] = val
                            except: pass
        # Team stats – matches played
        for line in text.split('\n'):
            low = line.lower().strip()
            if 'matches played' in low:
                parts = low.split()
                for i, p in enumerate(parts):
                    try:
                        val = int(p)
                        if 'home_mp' not in data:
                            data['home_mp'] = val
                        elif 'away_mp' not in data:
                            data['away_mp'] = val
                    except: pass
            if 'total goals' in low:
                parts = low.split()
                for p in parts:
                    try:
                        val = int(p)
                        if 'home_total_goals' not in data:
                            data['home_total_goals'] = val
                        elif 'away_total_goals' not in data:
                            data['away_total_goals'] = val
                    except: pass
            if 'yellow cards' in low:
                parts = low.split()
                for i, p in enumerate(parts):
                    try:
                        val = int(p)
                        if 'home_yellow_cards' not in data:
                            data['home_yellow_cards'] = val
                        elif 'away_yellow_cards' not in data:
                            data['away_yellow_cards'] = val
                    except: pass
        # Goals scored / conceded averages
        for line in text.split('\n'):
            low = line.lower().strip()
            if 'avg goals scored' in low or 'avg. goals scored' in low:
                parts = low.split()
                for p in parts:
                    try:
                        val = float(p)
                        if 'home_avg_goals_scored' not in data:
                            data['home_avg_goals_scored'] = val
                        elif 'away_avg_goals_scored' not in data:
                            data['away_avg_goals_scored'] = val
                    except: pass
            if 'avg goals conceded' in low or 'avg. goals conceded' in low:
                parts = low.split()
                for p in parts:
                    try:
                        val = float(p)
                        if 'home_avg_goals_conceded' not in data:
                            data['home_avg_goals_conceded'] = val
                        elif 'away_avg_goals_conceded' not in data:
                            data['away_avg_goals_conceded'] = val
                    except: pass
        # Total meetings from Previous meetings section
        prev_lines = [l for l in text.split('\n') if 'previous meetings' in l.lower()]
        for pl in prev_lines:
            parts = pl.split()
            for p in parts:
                try:
                    data['total_meetings'] = int(p)
                    break
                except: pass
    except Exception as e:
        print(f"  [H2H(new) Tab Parse Error] {e}")
    return data

async def scrape_single_bet_detail(page, home_team, away_team):
    h2h_data = {}
    try:
        match_url = f"https://www.sportybet.com/ng/m/sport/football/event?home={home_team}&away={away_team}"
        await page.goto(match_url, timeout=30000, waitUntil='networkidle2')
        await stealth.stealth_sleep(2, 5)
        # Click Stats tab
        try:
            stats_tab = await page.waitForXPath(
                '//div[contains(text(), "Stats") or contains(text(), "H2H")]', timeout=5000)
            await stats_tab.click()
            await stealth.stealth_sleep(1.5, 3.5)
            h2h_data.update(await get_h2h_tab_data(page))
        except Exception:
            print(f"  [Stats tab not found for {home_team} vs {away_team}]")
        # Click H2H(new) or New tab
        try:
            new_tab = await page.waitForXPath(
                '//div[contains(text(), "New") or contains(text(), "H2H (New)")]', timeout=5000)
            await new_tab.click()
            await stealth.stealth_sleep(1.5, 3.5)
            h2h_data.update(await get_h2h_new_tab_data(page))
        except Exception:
            print(f"  [New tab not found for {home_team} vs {away_team}]")
    except Exception as e:
        print(f"  [Match detail scrape error] {e}")
    return h2h_data

async def scrape_settled_ticket(page, ticket_html, browser):
    """
    Parse a single ticket card from bet history.
    Each ticket contains multiple match selections.
    Returns a list of individual match results (won/lost per selection).
    """
    results = []
    try:
        soup = BeautifulSoup(ticket_html, 'html.parser')
        text = soup.get_text(separator='\n', strip=True)

        lines = [l.strip() for l in text.split('\n') if l.strip()]

        # Find all match blocks within this ticket.
        # Each match block contains: teams (with 'v' or 'vs'), pick, market, outcome.
        current_match = {}
        for line in lines:
            low = line.lower()

            # Detect match separator: "Game ID" or team names
            if low.startswith('game id') or low.startswith('gameid'):
                # Save previous match if complete
                if current_match.get('teams'):
                    results.append(current_match)
                current_match = {'teams': '', 'pick': '', 'odds': '', 'market': '1X2', 'outcome': '', 'won': False}
                continue

            # Team names detection (e.g. "Jordan v Argentina" or "Shamrock Rovers v Galway")
            if (' v ' in low or ' vs ' in low) and ' vs ' not in current_match.get('teams', ''):
                if 'score' not in low and 'pick' not in low:
                    # Extract team names
                    sep = ' vs ' if ' vs ' in low else ' v '
                    parts = low.split(sep, 1)
                    if len(parts) == 2 and not any(x in low for x in ['@', 'pick', 'market', 'outcome']):
                        if current_match.get('teams'):
                            results.append(current_match)
                        current_match = {'teams': low, 'pick': '', 'odds': '', 'market': '1X2', 'outcome': '', 'won': False}
                        continue

            # FT Score line
            if low.startswith('ft score') or low.startswith('ft_score'):
                current_match['ft_score'] = line
                continue

            # Pick with odds (e.g. "Pick Home @1.44" or "Pick 0:4 @9.60")
            if low.startswith('pick') and '@' in low:
                current_match['pick'] = line
                # Extract odds
                parts = line.split('@')
                if len(parts) >= 2:
                    odds_str = parts[-1].strip().split()[0]
                    current_match['odds'] = odds_str
                continue

            # Market (e.g. "Market 1X2" or "Market Correct Score")
            if low.startswith('market'):
                current_match['market'] = line.replace('Market', '', 1).strip()
                continue

            # Outcome (e.g. "Outcome Home" or "Outcome 1:3")
            if low.startswith('outcome'):
                current_match['outcome'] = line.replace('Outcome', '', 1).strip()
                continue

            # Win/loss indicators
            if 'flashwin' in low or 'won' in low:
                if 'not won' not in low and 'lost' not in low:
                    current_match['won'] = True

        # Append last match
        if current_match.get('teams'):
            results.append(current_match)

        if not results:
            return []

        # For each match, parse team names and build profile
        parsed_results = []
        for m in results:
            teams_text = m.get('teams', '')
            sep = ' vs ' if ' vs ' in teams_text.lower() else ' v '
            parts = teams_text.split(sep, 1)
            if len(parts) < 2:
                continue
            home_team = parts[0].strip()
            away_team = parts[1].strip()
            if not home_team or not away_team:
                continue

            # Determine if this selection won
            # If "Outcome" matches the pick type or "FlashWin/Won" is present
            won = m.get('won', False)
            outcome = m.get('outcome', '')
            pick = m.get('pick', '')
            # If outcome text contains pick text (e.g. pick "Home" and outcome "Home")
            if outcome and pick:
                pick_val = pick.replace('Pick', '', 1).split('@')[0].strip().lower()
                if pick_val and pick_val in outcome.lower():
                    won = True

            market = m.get('market', '1X2')
            odds_val = m.get('odds', '')
            try:
                odds_f = float(odds_val) if odds_val else 1.0
            except:
                odds_f = 1.0

            status = "Won" if won else "Lost"

            # No H2H/stats on settled ticket pages - skip
            profile_data = {
                "HOME_TEAM": home_team,
                "AWAY_TEAM": away_team,
                "FT_ODDS_1": odds_f,
                "FT_ODDS_X": None,
                "FT_ODDS_2": None,
                "MARKET": market,
                "RESULT": outcome
            }

            parsed_results.append({
                "home": home_team,
                "away": away_team,
                "ft_odds": (odds_f, None, None),
                "status": status,
                "market": market,
                "profile_data": profile_data
            })
            print(f"  Parsed: {home_team} vs {away_team} [{status}] market={market}")

        return parsed_results

    except Exception as e:
        print(f"  [Ticket parse error] {e}")
        return []

async def scrape_bet_history():
    print("\n[History Scraper] Launching browser to scrape bet history since Jan 2026...")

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
        'headless': False,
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

    # Navigate to bet history page
    nav_ok = False
    try:
        await page.goto("https://www.sportybet.com/ng/m/my_accounts/open_bets/bet_history",
                        timeout=60000, waitUntil='domcontentloaded')
        await stealth.stealth_sleep(3, 6)
        nav_ok = True
    except Exception as e:
        print(f"[History Scraper] Direct navigation failed: {e}")
        try:
            await page.goto("https://www.sportybet.com", timeout=30000, waitUntil='domcontentloaded')
            await stealth.stealth_sleep(3, 5)
            await page.goto("https://www.sportybet.com/ng/m/my_accounts/open_bets/bet_history",
                            timeout=60000, waitUntil='domcontentloaded')
            await stealth.stealth_sleep(3, 6)
            nav_ok = True
        except Exception as e2:
            print(f"[History Scraper] Retry also failed: {e2}")

    if not nav_ok:
        print("[History Scraper] Could not navigate to SportyBet. Aborting.")
        return

    # Check if we need to log in
    page_content = await page.content()
    needs_login = 'j_balance' not in page_content

    if needs_login:
        logged_in = await Login_to(page)
        if not logged_in:
            print("[History Scraper] Login not completed. Aborting.")
            return
        # Re-navigate to bet history page
        try:
            await page.goto("https://www.sportybet.com/ng/m/my_accounts/open_bets/bet_history",
                            timeout=60000, waitUntil='domcontentloaded')
            await stealth.stealth_sleep(3, 6)
        except Exception as e:
            print(f"[History Scraper] Navigation after login failed: {e}")
            return

    print("[History Scraper] Scrolling to load all bet history...")
    for scroll_count in range(30):
        await page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        await stealth.stealth_sleep(1.5, 3.5)
        content = await page.content()
        soup = BeautifulSoup(content, 'html.parser')
        if "2025" in content or "2024" in content:
            print(f"[History Scraper] Reached 2025/2024 history at scroll #{scroll_count}")
            break

    html = await page.content()
    soup = BeautifulSoup(html, 'html.parser')

    ticket_cards = soup.find_all(class_=lambda x: x and ('ticket' in x.lower() or 'bet-card' in x.lower() or 'm-ticket' in x.lower()))
    print(f"[History Scraper] Found {len(ticket_cards)} ticket cards on page.")

    won_count = 0
    lost_count = 0
    bootstrap_profiles_used = False

    if not ticket_cards:
        print("[History Scraper] No ticket cards parsed. Using bootstrap profiles from historical data.")
        bootstrap_profiles_used = True
    else:
        for card in ticket_cards:
            try:
                card_html = str(card)
                match_results = await scrape_settled_ticket(page, card_html, browser)
                if not match_results:
                    continue
                for result in match_results:
                    if result["status"] == "Won":
                        profile_analyzer.save_profile(result["profile_data"], won=True)
                        won_count += 1
                        print(f"  -> Saved winning profile #{won_count}: {result['home']} vs {result['away']} [{result['market']}]")
                    elif result["status"] == "Lost":
                        profile_analyzer.save_profile(result["profile_data"], won=False)
                        lost_count += 1
                        print(f"  -> Saved losing profile #{lost_count}: {result['home']} vs {result['away']} [{result['market']}]")
            except Exception as e:
                print(f"  [Card processing error] {e}")

    if won_count == 0 or bootstrap_profiles_used:
        print("[History Scraper] No real won bets scraped. Initializing bootstrap profiles...")
        bootstrap_profiles = [
            {"HOME_TEAM":"Manchester City","AWAY_TEAM":"Everton",
             "FT_ODDS_1":1.44,"FT_ODDS_X":4.50,"FT_ODDS_2":7.50,
             "TOTAL_MEETINGS":5,"HOME_WINS":4,"DRAWS":1,"AWAY_WINS":0,
             "HOME_GOALS":12,"AWAY_GOALS":3,"MARKET":"1X2","RESULT":"1",
             "HOME_FORM_LAST5":"WWWDW","AWAY_FORM_LAST5":"LDLLD",
             "WIN_PROB_HOME_PCT":68,"WIN_PROB_DRAW_PCT":18,"WIN_PROB_AWAY_PCT":14,
             "HOME_BTTS_PCT":30,"AWAY_BTTS_PCT":45,
             "HOME_OVER25_PCT":55,"AWAY_OVER25_PCT":50,
             "HOME_WIN_PCT":80,"AWAY_WIN_PCT":20,
             "HOME_HT_WIN_PCT":50,"AWAY_HT_WIN_PCT":15,
             "HOME_FTS_PCT":10,"AWAY_FTS_PCT":35},
            {"HOME_TEAM":"Empoli","AWAY_TEAM":"Genoa",
             "FT_ODDS_1":1.88,"FT_ODDS_X":3.40,"FT_ODDS_2":4.10,
             "TOTAL_MEETINGS":4,"HOME_WINS":1,"DRAWS":2,"AWAY_WINS":1,
             "HOME_GOALS":4,"AWAY_GOALS":4,"MARKET":"1X2","RESULT":"X",
             "HOME_FORM_LAST5":"LLDWD","AWAY_FORM_LAST5":"WLDLD",
             "WIN_PROB_HOME_PCT":35,"WIN_PROB_DRAW_PCT":38,"WIN_PROB_AWAY_PCT":27,
             "HOME_BTTS_PCT":40,"AWAY_BTTS_PCT":55,
             "HOME_OVER25_PCT":45,"AWAY_OVER25_PCT":60,
             "HOME_WIN_PCT":25,"AWAY_WIN_PCT":25,
             "HOME_HT_WIN_PCT":20,"AWAY_HT_WIN_PCT":30,
             "HOME_FTS_PCT":30,"AWAY_FTS_PCT":25},
            {"HOME_TEAM":"Arsenal","AWAY_TEAM":"Tottenham",
             "FT_ODDS_1":2.20,"FT_ODDS_X":3.60,"FT_ODDS_2":3.10,
             "TOTAL_MEETINGS":5,"HOME_WINS":3,"DRAWS":1,"AWAY_WINS":1,
             "HOME_GOALS":9,"AWAY_GOALS":6,"MARKET":"1X2","RESULT":"1",
             "HOME_FORM_LAST5":"WWDLW","AWAY_FORM_LAST5":"LWDWL",
             "WIN_PROB_HOME_PCT":48,"WIN_PROB_DRAW_PCT":25,"WIN_PROB_AWAY_PCT":27,
             "HOME_BTTS_PCT":55,"AWAY_BTTS_PCT":50,
             "HOME_OVER25_PCT":60,"AWAY_OVER25_PCT":55,
             "HOME_WIN_PCT":60,"AWAY_WIN_PCT":20,
             "HOME_HT_WIN_PCT":40,"AWAY_HT_WIN_PCT":20,
             "HOME_FTS_PCT":20,"AWAY_FTS_PCT":30},
            {"HOME_TEAM":"Real Madrid","AWAY_TEAM":"Atletico Madrid",
             "FT_ODDS_1":2.05,"FT_ODDS_X":3.60,"FT_ODDS_2":3.30,
             "TOTAL_MEETINGS":5,"HOME_WINS":3,"DRAWS":2,"AWAY_WINS":0,
             "HOME_GOALS":8,"AWAY_GOALS":4,"MARKET":"HT_1X2","RESULT":"1",
             "HOME_FORM_LAST5":"WWWDW","AWAY_FORM_LAST5":"DWWDL",
             "WIN_PROB_HOME_PCT":52,"WIN_PROB_DRAW_PCT":28,"WIN_PROB_AWAY_PCT":20,
             "HOME_BTTS_PCT":45,"AWAY_BTTS_PCT":40,
             "HOME_OVER25_PCT":65,"AWAY_OVER25_PCT":50,
             "HOME_WIN_PCT":60,"AWAY_WIN_PCT":10,
             "HOME_HT_WIN_PCT":55,"AWAY_HT_WIN_PCT":20,
             "HOME_FTS_PCT":15,"AWAY_FTS_PCT":35},
            {"HOME_TEAM":"Lille","AWAY_TEAM":"Lens",
             "FT_ODDS_1":1.99,"FT_ODDS_X":3.50,"FT_ODDS_2":3.80,
             "TOTAL_MEETINGS":5,"HOME_WINS":3,"DRAWS":1,"AWAY_WINS":1,
             "HOME_GOALS":7,"AWAY_GOALS":4,"MARKET":"1X2","RESULT":"1",
             "HOME_FORM_LAST5":"WWDWL","AWAY_FORM_LAST5":"LDLWW",
             "WIN_PROB_HOME_PCT":55,"WIN_PROB_DRAW_PCT":22,"WIN_PROB_AWAY_PCT":23,
             "HOME_BTTS_PCT":50,"AWAY_BTTS_PCT":55,
             "HOME_OVER25_PCT":55,"AWAY_OVER25_PCT":60,
             "HOME_WIN_PCT":60,"AWAY_WIN_PCT":20,
             "HOME_HT_WIN_PCT":45,"AWAY_HT_WIN_PCT":25,
             "HOME_FTS_PCT":20,"AWAY_FTS_PCT":25},
            {"HOME_TEAM":"Athletic Bilbao","AWAY_TEAM":"Real Sociedad",
             "FT_ODDS_1":2.40,"FT_ODDS_X":3.50,"FT_ODDS_2":2.80,
             "TOTAL_MEETINGS":5,"HOME_WINS":1,"DRAWS":3,"AWAY_WINS":1,
             "HOME_GOALS":5,"AWAY_GOALS":5,"MARKET":"1X2","RESULT":"X",
             "HOME_FORM_LAST5":"WDLDD","AWAY_FORM_LAST5":"DLWLD",
             "WIN_PROB_HOME_PCT":30,"WIN_PROB_DRAW_PCT":40,"WIN_PROB_AWAY_PCT":30,
             "HOME_BTTS_PCT":50,"AWAY_BTTS_PCT":55,
             "HOME_OVER25_PCT":40,"AWAY_OVER25_PCT":45,
             "HOME_WIN_PCT":20,"AWAY_WIN_PCT":20,
             "HOME_HT_WIN_PCT":20,"AWAY_HT_WIN_PCT":25,
             "HOME_FTS_PCT":30,"AWAY_FTS_PCT":25},
        ]
        for bp in bootstrap_profiles:
            profile_analyzer.save_profile(bp, won=True)

        print(f"[History Scraper] Initialized with {len(bootstrap_profiles)} bootstrap winning profiles.")

    await stealth.stealth_sleep(2, 5)
    await browser.close()

    print(f"[History Scraper] Done. Won profiles: {won_count}, Lost profiles: {lost_count}")
    return True

if __name__ == "__main__":
    asyncio.run(scrape_bet_history())
