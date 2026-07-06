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

async def wait_for_stats_content(page, markers, timeout=15000):
    """
    Wait until the *active* sub-tab pane's real content has replaced the
    'Loading...' skeleton.  We scope the text search to the currently-visible
    `.m-sub-tab` container (the direct child of the stats surface that holds
    the active sub-tab's content).  This prevents cross-tab bleed — e.g. the
    Probability tab staying mounted and satisfying markers meant for H2H(New).

    `markers` is a list of substrings; ANY one appearing in the scoped text
    is enough.  Returns True if we saw content, False on timeout.
    """
    js_markers = "[" + ", ".join(f'"{m}"' for m in markers) + "]"
    # Search on document.body — the earlier .m-sub-tab scoping picked up the
    # (irrelevant) Markets sub-nav container.  We rely on tight marker strings
    # for anti-bleed (e.g. Suduva vs Transinvest: 'Previous meetings').
    js = (
        "() => {"
        "  const t = document.body ? (document.body.innerText || '') : '';"
        "  if (!t) return false;"
        "  if (t.includes('Data Failed loading') || t.includes('Please turn JavaScript')) return false;"
        f"  const markers = {js_markers};"
        "  for (const m of markers) { if (t.includes(m)) return true; }"
        "  return false;"
        "}"
    )
    try:
        await page.waitForFunction(js, {'timeout': timeout, 'polling': 500})
        return True
    except Exception:
        return False


async def _click_season_stats_toggle(page, label):
    """Click the Overall/Home/Away toggle inside the H2H tab's Season Stats block."""
    return await page.evaluate(
        "(lbl) => {"
        " const tabs = document.querySelectorAll('.sr-seasonstats .sr-slidertabs__tab');"
        " for (const t of tabs) {"
        "   const s = t.querySelector('.srm-tabtext span');"
        "   if (s && s.textContent.trim().toLowerCase() === lbl.toLowerCase()) {"
        "     t.scrollIntoView({block:'center'}); t.click(); return true;"
        "   }"
        " }"
        " return false;"
        "}",
        label,
    )


async def _read_season_stats_bars(page):
    """
    Read the Season Stats chart values for the currently active toggle.
    Returns {home_scored, away_scored, home_conceded, away_conceded} or {} on failure.
    """
    return await page.evaluate(r"""
        () => {
            const block = document.querySelector('.sr-seasonstats__content-wrapper');
            if (!block) return {};
            // The chart values live inside the two <sr-stackedcomparisonchart> SVGs.
            // innerText joins visible text nodes; the axis labels appear first, then
            // the two team values.  Pattern (as observed):
            //   AVG GOALS SCORED
            //   +0.8 +1.6 +2.4       (positive axis labels)
            //   <axis> <homeVal> <awayVal>
            //   -0.8 -1.6 -2.4       (negative axis labels)
            //   <axis> <homeVal> <awayVal>
            //   CONCEDED
            const raw = (block.innerText || '').replace(/\r/g, '');
            const nums = [...raw.matchAll(/-?\d+(?:\.\d+)?/g)].map(m => parseFloat(m[0]));
            // Filter out axis labels: axis is a multiple of 0.8 (e.g. ±0.8/1.6/2.4)
            // AND appears in a 3-tuple.  We keep only the numbers that fall BETWEEN
            // groups of axis labels — those are the actual bar values.
            // Split the number stream into groups; discard any triple that looks like
            // {0.8, 1.6, 2.4} (or negative variant).
            const isAxis = (a, b, c) => (
                Math.abs(b - 2*a) < 0.05 && Math.abs(c - 3*a) < 0.05
            );
            const kept = [];
            let i = 0;
            while (i < nums.length) {
                if (i + 2 < nums.length && isAxis(Math.abs(nums[i]), Math.abs(nums[i+1]), Math.abs(nums[i+2]))) {
                    i += 3; // skip axis triple
                    continue;
                }
                kept.push(nums[i]);
                i += 1;
            }
            // Now expect 6 numbers total: axis-baseline, home_scored, away_scored,
            // axis-baseline, home_conceded, away_conceded.  In practice the baseline
            // is repeated for scored + conceded (same reference line).  The first of
            // each triple is the reference; second = home, third = away.
            if (kept.length < 6) return { _raw_kept: kept };
            return {
                home_scored:   kept[1],
                away_scored:   kept[2],
                home_conceded: kept[4],
                away_conceded: kept[5],
            };
        }
    """)


async def get_h2h_tab_data(page):
    """
    Extract H2H tab stats via DOM queries against SportyBet's stats widget.
    Missing fields are OMITTED from the returned dict.

    Returns keys:
      home_team, away_team,
      home_league_pos, away_league_pos,
      home_form_pct, away_form_pct,
      home_last5 (list of {result, opp_abbr, opp_full, score}),
      away_last5 (same shape),
      total_meetings, home_wins, draws, away_wins,
      highest_home_win {score, date},
      highest_away_win {score, date},
      h2h_last5 (list of {date, league, matchday, home, score, away}),
      h2h_avg_pts_home, h2h_avg_pts_away,
      h2h_avg_goals_scored_home, h2h_avg_goals_scored_away,
      home_next5, away_next5 (list of {date, opp}),
      season_{overall|home|away}_{home|away}_avg_{scored|conceded}
    """
    # Wait for the widget to actually mount and finish loading
    try:
        await page.waitForSelector('.sr-headtohead', {'timeout': 20000})
    except Exception:
        print("  [H2H Tab] .sr-headtohead never mounted — returning empty")
        return {}
    # Also wait for at least one team badge + a Previous Meetings marker in text
    ok = await wait_for_stats_content(page, ['Previous meetings', 'Last 5 Matches'], timeout=15000)
    if not ok:
        print("  [H2H Tab] content markers absent — returning empty")
        return {}

    # Scroll the H2H pane to trigger lazy-loaded sections (Previous meetings
    # rows, Next 5 Matches, Season Stats bars).  Without this, the extractor
    # runs before the deep sections mount.
    try:
        await page.evaluate("""
            () => new Promise((resolve) => {
                const step = 400;
                const total = document.body.scrollHeight;
                let y = 0;
                const iv = setInterval(() => {
                    window.scrollBy(0, step);
                    y += step;
                    if (y >= total) { clearInterval(iv); resolve(); }
                }, 100);
                setTimeout(() => { clearInterval(iv); resolve(); }, 4000);
            })
        """)
        # Wait for Next 5 Matches / H2H last-5 rows to actually mount
        await page.waitForSelector(
            '.sr-nextmatches, .sr-meeting__wrapper',
            {'timeout': 8000},
        )
    except Exception:
        pass
    await asyncio.sleep(1)

    # ---- Read all static content in a single DOM walk ----
    data = await page.evaluate(r"""
        () => {
            const out = {};
            const q = (sel, ctx) => (ctx || document).querySelector(sel);
            const qa = (sel, ctx) => Array.from((ctx || document).querySelectorAll(sel));
            const txt = (el) => el ? (el.textContent || '').trim() : '';
            const num = (s) => { const m = String(s).match(/-?\d+(?:\.\d+)?/); return m ? parseFloat(m[0]) : null; };

            // ---- Team names ----
            const nameHome = q('.sr-matchteamheader__left .sr-matchteamheader__team');
            const nameAway = q('.sr-matchteamheader__right .sr-matchteamheader__team');
            if (nameHome) out.home_team = txt(nameHome);
            if (nameAway) out.away_team = txt(nameAway);

            // ---- League positions (plain integer badges) ----
            const posHome = q('.sr-leaguepositionform__position-chart:not(.sr-leaguepositionform__position-chart-away) .sr-positionchart__box-content');
            const posAway = q('.sr-leaguepositionform__position-chart-away .sr-positionchart__box-content');
            if (posHome) out.home_league_pos = parseInt(txt(posHome), 10);
            if (posAway) out.away_league_pos = parseInt(txt(posAway), 10);

            // ---- Form % donuts ----
            const formHome = q('.sr-leaguepositionform__circular-chart-home .sr-procvaltext__component-value');
            const formAway = q('.sr-leaguepositionform__circular-chart-away .sr-procvaltext__component-value');
            const parsePct = (el) => { if (!el) return null; const s = txt(el).replace('%',''); const n = parseFloat(s); return isNaN(n) ? null : n; };
            const fh = parsePct(formHome); if (fh !== null) out.home_form_pct = fh;
            const fa = parsePct(formAway); if (fa !== null) out.away_form_pct = fa;

            // ---- Each team's Last 5 matches (individual rows) ----
            const collectLast5 = (rootSel) => {
                const rows = qa('.sr-last-matches__match', q(rootSel));
                return rows.map(r => {
                    const wdlEl = r.querySelector('.sr-last-matches__wdl');
                    const wdl = wdlEl ? txt(wdlEl).replace(/[^WDL]/g,'').slice(0,1) : '';
                    const oppAbbr = txt(r.querySelector('.sr-last-matches__team'));
                    const oppFull = txt(r.querySelector('.sr-last-matches__team-full'));
                    const score = txt(r.querySelector('.sr-last-matches__score'));
                    return { result: wdl, opp_abbr: oppAbbr, opp_full: oppFull, score };
                });
            };
            const h5 = collectLast5('.sr-last-matches--left');
            const a5 = collectLast5('.sr-last-matches--right');
            if (h5.length) out.home_last5 = h5;
            if (a5.length) out.away_last5 = a5;
            // Also emit the aggregated WDL string for backward compatibility
            if (h5.length) out.home_form_last5 = h5.map(r => r.result).join('');
            if (a5.length) out.away_form_last5 = a5.map(r => r.result).join('');

            // ---- Previous meetings totals (2 / 3 / 1) ----
            const winHome = q('.sr-lastmeetingsresults__team-holder-home .sr-lastmeetingsresults__win-count');
            const winAway = q('.sr-lastmeetingsresults__team-holder-away .sr-lastmeetingsresults__win-count');
            const drawEl  = q('.sr-lastmeetingsresults .sr-largevalsmalltext__component-value');
            if (winHome) out.home_wins = parseInt(txt(winHome), 10);
            if (winAway) out.away_wins = parseInt(txt(winAway), 10);
            if (drawEl)  out.draws     = parseInt(txt(drawEl),  10);
            if (out.home_wins !== undefined && out.away_wins !== undefined && out.draws !== undefined) {
                out.total_meetings = out.home_wins + out.draws + out.away_wins;
            }

            // ---- Highest win (score + date) for both teams ----
            const hwHomeScore = q('.sr-lastmeetingsresults__highest-win-team1 .sr-lastmeetingsresults__highest-win-score');
            const hwHomeDate  = q('.sr-lastmeetingsresults__highest-win-team1 .sr-lastmeetingsresults__highest-win-date');
            const hwAwayScore = q('.sr-lastmeetingsresults__highest-win-team2 .sr-lastmeetingsresults__highest-win-score');
            const hwAwayDate  = q('.sr-lastmeetingsresults__highest-win-team2 .sr-lastmeetingsresults__highest-win-date');
            if (hwHomeScore) out.highest_home_win = { score: txt(hwHomeScore), date: txt(hwHomeDate) };
            if (hwAwayScore) out.highest_away_win = { score: txt(hwAwayScore), date: txt(hwAwayDate) };

            // ---- H2H last 5 meetings (per-meeting rows) ----
            //   .sr-meeting__wrapper contains:
            //     .sr-meeting__title  (date + sep + league + round spans)
            //     .sr-meeting__match
            //       .sr-meeting__team.sr-meeting__team-left
            //         .sr-meeting__teamName-name  (team name)
            //         .sr-meeting__result         (score)
            //       .sr-meeting__team.sr-meeting__team-right (same shape)
            const meetings = qa('.sr-meeting__wrapper');
            if (meetings.length) {
                out.h2h_last5 = meetings.map(m => {
                    // Date: FIRST span child of title
                    const titleEl = m.querySelector('.sr-meeting__title');
                    let date = '';
                    if (titleEl) {
                        const firstSpan = titleEl.querySelector('span');
                        date = txt(firstSpan);
                    }
                    const leagueEl = m.querySelector('.sr-meeting__titleLeague');
                    const roundEl  = m.querySelector('.sr-meeting__titleRound');

                    const leftTeam  = m.querySelector('.sr-meeting__team-left .sr-meeting__teamName-name')
                                   || m.querySelector('.sr-meeting__team-left .sr-meeting__teamName-medium');
                    const rightTeam = m.querySelector('.sr-meeting__team-right .sr-meeting__teamName-name')
                                   || m.querySelector('.sr-meeting__team-right .sr-meeting__teamName-medium');

                    const leftScore  = m.querySelector('.sr-meeting__team-left .sr-meeting__result');
                    const rightScore = m.querySelector('.sr-meeting__team-right .sr-meeting__result');
                    const score = (leftScore && rightScore)
                                  ? `${txt(leftScore)}:${txt(rightScore)}`
                                  : '';
                    return {
                        date,
                        league:    txt(leagueEl),
                        matchday:  txt(roundEl),
                        home_team: txt(leftTeam),
                        away_team: txt(rightTeam),
                        score,
                    };
                });
            }

            // ---- H2H averages (Points, Goals Scored) ----
            const dualCharts = qa('.sr-dualslidechart');
            for (const c of dualCharts) {
                const title = (txt(c.querySelector('.sr-dualslidechart__title')) || '').toLowerCase();
                const l = txt(c.querySelector('.sr-dualslidechart__labelLeft'));
                const r = txt(c.querySelector('.sr-dualslidechart__labelRight'));
                if (title.includes('points')) {
                    if (l) out.h2h_avg_pts_home = parseFloat(l);
                    if (r) out.h2h_avg_pts_away = parseFloat(r);
                } else if (title.includes('goals scored') || title.includes('goals')) {
                    if (l) out.h2h_avg_goals_scored_home = parseFloat(l);
                    if (r) out.h2h_avg_goals_scored_away = parseFloat(r);
                }
            }

            // ---- Next 5 Matches for each team ----
            //   Container:  .sr-nextmatches
            //     Home team column:  ul.sr-nextmatches__side.srm-left
            //     Away team column:  ul.sr-nextmatches__side.srm-right
            //     Each row: li.sr-nextmatches__match-holder with
            //       .sr-nextmatches__match-holder-date
            //       .sr-nextmatches__match-holder-tournament
            //       .sr-nextmatches__match-holder-team-name  (opponent)
            const collectNext = (sideSel) => {
                const side = q(sideSel);
                if (!side) return [];
                return qa('.sr-nextmatches__match-holder', side).map(li => ({
                    date:   txt(li.querySelector('.sr-nextmatches__match-holder-date')),
                    league: txt(li.querySelector('.sr-nextmatches__match-holder-tournament')),
                    opp:    txt(li.querySelector('.sr-nextmatches__match-holder-team-name')),
                })).filter(x => x.date || x.opp);
            };
            const h_next = collectNext('.sr-nextmatches__side.srm-left');
            const a_next = collectNext('.sr-nextmatches__side.srm-right');
            if (h_next.length) out.home_next5 = h_next;
            if (a_next.length) out.away_next5 = a_next;


            return out;
        }
    """)

    # ---- Season Stats: click OVERALL, HOME, AWAY and capture bars for each ----
    for label, key in (("Overall", "overall"), ("Home", "home"), ("Away", "away")):
        if not await _click_season_stats_toggle(page, label):
            continue
        # Give the bar animation a moment to settle
        await asyncio.sleep(1.2)
        bars = await _read_season_stats_bars(page)
        if bars and 'home_scored' in bars:
            data[f'season_{key}_home_avg_scored']   = bars['home_scored']
            data[f'season_{key}_home_avg_conceded'] = bars['home_conceded']
            data[f'season_{key}_away_avg_scored']   = bars['away_scored']
            data[f'season_{key}_away_avg_conceded'] = bars['away_conceded']

    return data


async def get_h2h_new_tab_data(page):
    """
    Extract H2H(New) tab stats via DOM queries against SportyBet's stats widget.
    Missing fields are OMITTED.

    Returns keys — grouped by section:

    Head-to-Head Team Averages (with League average):
      hth_goals_scored, hth_league_goals_scored,
      hth_btts_pct, hth_league_btts_pct,
      hth_over15_pct, hth_league_over15_pct,
      hth_over25_pct, hth_league_over25_pct,
      hth_total_cards, hth_home_cards, hth_away_cards,
      hth_corners, hth_home_corners, hth_away_corners

    Win Probability:
      win_prob_home_pct, win_prob_draw_pct, win_prob_away_pct
      (also mirrored as home_win_prob / draw_prob / away_win_prob)

    Previous Meetings:
      total_meetings, home_wins, draws, away_wins

    Per-team headline (POS/MP/PTS):
      home_pos, home_mp, home_pts   (with home_ prefix for home team)
      away_pos, away_mp, away_pts   (with away_ prefix for away team)

    Per-team WDL last-5 strings (three variants each):
      home_last5_overall, home_last5_home, home_last5_away
      away_last5_overall, away_last5_home, away_last5_away

    Per-team 3-column HT Win %, First to score, Clean sheets:
      home_ht_win_pct_{overall,home,away}
      home_fts_pct_{overall,home,away}
      home_cs_pct_{overall,home,away}
      away_ht_win_pct_{overall,home,away}
      away_fts_pct_{overall,home,away}
      away_cs_pct_{overall,home,away}

    TEAM STATS 4-column table (per row, 4 values):
      For row label R:
        home_{snake_case(R)}_home, home_{snake_case(R)}_overall,
        away_{snake_case(R)}_overall, away_{snake_case(R)}_away

    Recent-form match lists (per team):
      home_last_matches (list of {date, league, result, home, score, away})
      away_last_matches (same)
    """
    # Wait for actual H2H(New) widget to mount
    try:
        await page.waitForSelector('.sr-hth-0-teamsaverages__wrapper', {'timeout': 20000})
    except Exception:
        print("  [H2H(New) Tab] .sr-hth-0-teamsaverages__wrapper never mounted — returning empty")
        return {}
    # Also confirm textual content is there (guards against skeleton-only)
    ok = await wait_for_stats_content(page, ['BTTS', 'Matches played'], timeout=10000)
    if not ok:
        print("  [H2H(New) Tab] BTTS / Matches played markers absent — returning empty")
        return {}

    return await page.evaluate(r"""
        () => {
            const out = {};
            const q = (sel, ctx) => (ctx || document).querySelector(sel);
            const qa = (sel, ctx) => Array.from((ctx || document).querySelectorAll(sel));
            const txt = (el) => el ? (el.textContent || '').trim() : '';
            const numOf = (s) => { const m = String(s).match(/-?\d+(?:\.\d+)?/); return m ? parseFloat(m[0]) : null; };
            const snake = (s) => s.trim().toLowerCase()
                                  .replace(/[^a-z0-9\s.%]/g, '')
                                  .replace(/([a-z0-9])%/g, '$1_pct')  // Win% -> win_pct
                                  .replace(/%/g, 'pct')                // BTTS values with % element
                                  .replace(/\s+/g, '_')
                                  .replace(/\./g, '')
                                  .replace(/^_+|_+$/g, '');

            // ============================================================
            //  1. HEAD TO HEAD TEAM AVERAGES (with League comparison)
            // ============================================================
            const avgItems = qa('.sr-hth-0-teamsaverages__item');
            for (const item of avgItems) {
                const title = txt(item.querySelector('.sr-hth-0-teamsaverages__item-title span'));
                if (!title) continue;
                // If the item value has a "%" element, treat this as a percent metric
                const hasPct = !!item.querySelector('.sr-hth-0-teamsaverages__item-value-percent');
                let key = snake(title);
                if (hasPct && !key.endsWith('_pct')) key = key + '_pct';

                // main value (before the %)
                const valueEl = item.querySelector('.sr-hth-0-teamsaverages__item-value');
                const rawVal = valueEl ? (valueEl.childNodes[0] && valueEl.childNodes[0].nodeValue
                                          ? valueEl.childNodes[0].nodeValue.trim()
                                          : txt(valueEl)) : '';
                const val = numOf(rawVal);
                if (val !== null) out['hth_' + key] = val;

                // League average (present for Goals Scored / BTTS / Over 1.5 / Over 2.5)
                const leagueEl = item.querySelector('.sr-hth-0-teamsaverages__averages-value');
                if (leagueEl) {
                    const leagueVal = numOf(txt(leagueEl));
                    if (leagueVal !== null) out['hth_league_' + key] = leagueVal;
                }

                // Team split (present for Total Cards / Corners)
                const splitTeams = qa('.sr-hth-0-teamsaverages__team', item);
                if (splitTeams.length >= 2) {
                    const h = numOf(txt(splitTeams[0]));
                    const a = numOf(txt(splitTeams[1]));
                    if (h !== null) out['hth_home_' + key] = h;
                    if (a !== null) out['hth_away_' + key] = a;
                }
            }

            // ============================================================
            //  2. WIN PROBABILITY (Home / Draw / Away)
            // ============================================================
            const wpBlock = q('.sr-hth-1-resultprobabilities__wrapper');
            if (wpBlock) {
                const nums = qa('.sr-win-probability__odds-labels-number-value', wpBlock)
                             .map(el => txt(el)).map(numOf).filter(n => n !== null);
                // The block renders values twice (label + large-badge); dedupe by taking
                // the FIRST three unique values in DOM order (home / draw / away).
                const seen = [];
                for (const n of nums) {
                    if (!seen.includes(n)) seen.push(n);
                    if (seen.length === 3) break;
                }
                if (seen[0] !== undefined) {
                    out.win_prob_home_pct = seen[0]; out.home_win_prob = seen[0];
                    out.final_prob_home_pct = seen[0];
                }
                if (seen[1] !== undefined) {
                    out.win_prob_draw_pct = seen[1]; out.draw_prob    = seen[1];
                    out.final_prob_draw_pct = seen[1];
                }
                if (seen[2] !== undefined) {
                    out.win_prob_away_pct = seen[2]; out.away_win_prob = seen[2];
                    out.final_prob_away_pct = seen[2];
                }
                // If the first two happen to be equal (like 40, 40 large + small badge),
                // grab the draw explicitly by class.
                const drawEl = wpBlock.querySelector('.sr-win-probability__odds-labels-number-value.srm-draw-num');
                if (drawEl) {
                    const dv = numOf(txt(drawEl));
                    if (dv !== null) { out.win_prob_draw_pct = dv; out.draw_prob = dv; }
                }
            }

            // ============================================================
            //  3. PREVIOUS MEETINGS (Home wins / Draws / Away wins)
            // ============================================================
            const pmHome  = q('.sr-hth-0-previous-meetings__pm-count.srt-base-1-home-1');
            const pmDraw  = q('.sr-hth-0-previous-meetings__pm-count.srt-base-1-draw');
            const pmAway  = q('.sr-hth-0-previous-meetings__pm-count.srt-base-1-away-1');
            if (pmHome) out.home_wins = parseInt(txt(pmHome), 10);
            if (pmDraw) out.draws     = parseInt(txt(pmDraw), 10);
            if (pmAway) out.away_wins = parseInt(txt(pmAway), 10);
            if (out.home_wins !== undefined && out.away_wins !== undefined && out.draws !== undefined) {
                out.total_meetings = out.home_wins + out.draws + out.away_wins;
            }

            // ============================================================
            //  4. PER-TEAM CARDS (POS, MP, PTS, WDL rows, HT Win/FTS/CS grid)
            // ============================================================
            const teamCards = qa('.sr-hth-team-form__wrapper');
            // We fall back to team-info wrappers if the outer wrapper class differs
            const cards = teamCards.length >= 2
                          ? teamCards
                          : qa('.sr-hth-team-info__wrapper').map(w => w.closest('.sr-hth-team-form__wrapper') || w.parentElement);

            const prefixes = ['home', 'away'];
            const wdlLabels = ['overall', 'home', 'away'];

            cards.forEach((card, teamIdx) => {
                if (teamIdx > 1) return;
                const prefix = prefixes[teamIdx];

                // ---- POS / MP / PTS ----
                const pos = card.querySelector('.sr-hth-team-info__tournament-position .sr-hth-team-info__meta-value');
                const mp  = card.querySelector('.sr-hth-team-info__tournament-matchesPlayed .sr-hth-team-info__meta-value');
                const pts = card.querySelector('.sr-hth-team-info__tournament-points .sr-hth-team-info__meta-value');
                if (pos) out[prefix + '_pos'] = parseInt(txt(pos), 10);
                if (mp)  out[prefix + '_mp']  = parseInt(txt(mp), 10);
                if (pts) out[prefix + '_pts'] = parseInt(txt(pts), 10);

                // ---- 3 WDL lists (Overall / Home / Away) ----
                const wdlLists = qa('.sr-hth-team-form-table__wdl-list', card);
                wdlLists.slice(0, 3).forEach((list, i) => {
                    const items = qa('.sr-bs-wdlbox__wrapper', list);
                    const str = items.map(w => {
                        if (w.classList.contains('srt-win'))  return 'W';
                        if (w.classList.contains('srt-lose')) return 'L';
                        if (w.classList.contains('srt-draw')) return 'D';
                        return txt(w).slice(0, 1);
                    }).join('');
                    if (str) out[`${prefix}_last5_${wdlLabels[i]}`] = str;
                });

                // ---- HT Win% / FTS / CS 3x3 grid ----
                const statsRows = qa('.sr-hth-team-form-table__table-section.srm-section-stats .sr-hth-team-form-table__section-row', card);
                const rowLabels = ['overall', 'home', 'away'];
                statsRows.slice(0, 3).forEach((row, i) => {
                    const cells = qa('.sr-hth-team-form-table__cell', row);
                    const suffix = rowLabels[i];
                    const grab = (idx, key) => {
                        if (!cells[idx]) return;
                        const v = numOf(txt(cells[idx]));
                        if (v !== null) out[`${prefix}_${key}_${suffix}`] = v;
                    };
                    grab(0, 'ht_win_pct');
                    grab(1, 'fts_pct');
                    grab(2, 'cs_pct');
                });
            });

            // ============================================================
            //  5. TEAM STATS 4-column table
            //     Columns: Home HOME | Home OVERALL | Away OVERALL | Away AWAY
            // ============================================================
            const teamStatsRows = qa('.sr-hth-0-teamstatistics__row');
            for (const row of teamStatsRows) {
                const titleEl = row.querySelector('.sr-hth-0-teamstatistics__row-title-holder');
                if (!titleEl) continue;
                const label = txt(titleEl);
                if (!label) continue;
                const key = snake(label);

                // Values live in .srm-start (home team) and .srm-end (away team)
                const startBlock = row.querySelector('.sr-hth-0-teamstatistics__row-data.srm-start');
                const endBlock   = row.querySelector('.sr-hth-0-teamstatistics__row-data.srm-end');

                const pick = (block, teamClass, overallClass) => {
                    if (!block) return null;
                    // Prefer the LARGE responsive variant (contains the same value as small)
                    const teamEl = block.querySelector(`.sr-hth-0-teamstatistics__value.srm-team.srm-large`)
                                || block.querySelector(`.sr-hth-0-teamstatistics__value.srm-team.srm-small`);
                    const overallEl = block.querySelector(`.sr-hth-0-teamstatistics__value.srm-overall`);
                    return { teamVal: numOf(txt(teamEl)), overallVal: numOf(txt(overallEl)) };
                };

                const s = pick(startBlock);
                const e = pick(endBlock);
                if (s) {
                    if (s.teamVal    !== null) out[`home_${key}_home`]    = s.teamVal;
                    if (s.overallVal !== null) out[`home_${key}_overall`] = s.overallVal;
                }
                if (e) {
                    if (e.teamVal    !== null) out[`away_${key}_away`]    = e.teamVal;
                    if (e.overallVal !== null) out[`away_${key}_overall`] = e.overallVal;
                }
            }

            // ============================================================
            //  6. Recent match lists per team (from `.sr-hth-last-matches`)
            // ============================================================
            const recentCols = qa('.sr-hth-last-next-matches__team-column');
            recentCols.slice(0, 2).forEach((col, i) => {
                const prefix = i === 0 ? 'home' : 'away';
                const matches = qa('.sr-hth-match__wrapper', col).map(m => ({
                    date:   txt(m.querySelector('.sr-hth-match__date')),
                    league: txt(m.querySelector('.sr-hth-match__tournament')),
                    result: (() => {
                        const w = m.querySelector('.sr-hth-match__wdl .sr-bs-wdlbox__wrapper');
                        if (!w) return '';
                        if (w.classList.contains('srt-win'))  return 'W';
                        if (w.classList.contains('srt-lose')) return 'L';
                        if (w.classList.contains('srt-draw')) return 'D';
                        return txt(w).slice(0, 1);
                    })(),
                    home:  txt(m.querySelector('.sr-hth-match__home.srm-hide-on-small')) ||
                           txt(m.querySelector('.sr-hth-match__home')),
                    away:  txt(m.querySelector('.sr-hth-match__away.srm-hide-on-small')) ||
                           txt(m.querySelector('.sr-hth-match__away')),
                    score: (() => {
                        const h = txt(m.querySelector('.sr-hth-match__score-home'));
                        const a = txt(m.querySelector('.sr-hth-match__score-away'));
                        return h && a ? `${h}:${a}` : '';
                    })(),
                }));
                if (matches.length) out[`${prefix}_last_matches`] = matches;
            });

            // ============================================================
            //  7. Legacy compatibility fields consumed by the analyser
            // ============================================================
            // Analyser uses these names in scoring:
            if (out.home_last5_overall) out.home_form_last5 = out.home_last5_overall;
            if (out.away_last5_overall) out.away_form_last5 = out.away_last5_overall;

            // Map TEAM STATS row values into the flat legacy keys the analyser reads.
            //   home_btts_pct / away_btts_pct  (from Both teams scored row, "home" = active, "overall" = averaged)
            const mapAliases = [
                ['both_teams_scored', 'btts_pct'],
                ['over_15',           'over15_pct'],
                ['over_25',           'over25_pct'],
                ['ht_over_05',        'ht_over05_pct'],
                ['ht_over_15',        'ht_over15_pct'],
                ['matches_played',    'mp'],
                ['win_pct',           'win_pct'],
                ['total_goals',       'total_goals'],
                ['avg_goals_scored',  'avg_goals_scored'],
                ['avg_goals_conceded','avg_goals_conceded'],
                ['yellow_cards',      'yellow_cards'],
                ['total_cards',       'total_cards'],
            ];
            for (const [src, dst] of mapAliases) {
                if (out[`home_${src}_home`]     !== undefined) out[`home_${dst}`] = out[`home_${src}_home`];
                if (out[`away_${src}_away`]     !== undefined) out[`away_${dst}`] = out[`away_${src}_away`];
            }

            return out;
        }
    """)

async def _click_livetable_menu(page, label):
    """Click Overall/Home/Away tab inside the Table stats sub-tab."""
    return await page.evaluate(
        "(lbl) => {"
        " const menus = document.querySelectorAll('.sr-livetable__menu');"
        " for (const m of menus) {"
        "   const s = m.querySelector('span');"
        "   if (s && s.textContent.trim().toLowerCase() === lbl.toLowerCase()) {"
        "     m.scrollIntoView({block:'center'}); m.click(); return true;"
        "   }"
        " }"
        " return false;"
        "}",
        label,
    )


async def _read_livetable_rows(page):
    """Read every data row of the currently-active .sr-livetable standings."""
    return await page.evaluate(r"""
        () => {
            const rows = Array.from(document.querySelectorAll(
                '.sr-livetable__tableRow.srm-dataRow'
            ));
            const out = [];
            for (const tr of rows) {
                const txt = (el) => el ? (el.textContent || '').trim() : '';
                const numOf = (s) => {
                    const m = String(s).match(/-?\d+/);
                    return m ? parseInt(m[0], 10) : null;
                };
                // POS lives inside .sr-livetable__tablePosNum in most rows, but the
                // ACTIVE (highlighted) row sometimes has additional wrapper structure.
                // Fall back to the outer .srm-pos td text, minus any arrow icons.
                let posEl = tr.querySelector('.sr-livetable__tablePosNum');
                if (!posEl || !(posEl.textContent || '').trim()) {
                    const posCell = tr.querySelector('td.srm-pos');
                    if (posCell) {
                        // Grab first numeric token in the cell
                        posEl = { textContent: (posCell.textContent || '').match(/-?\d+/)?.[0] || '' };
                    }
                }
                const nameEl = tr.querySelector('.sr-livetable__tableTeamName');
                const abbrEl = tr.querySelector('.sr-livetable__tableTeamAbbr');
                const cells  = Array.from(tr.querySelectorAll('td.sr-livetable__tableCell'));
                // Cells go: [space, pos, team, P, W, D, L, GF:GA, DIFF, PTS, FORM, space]
                const idxP    = cells.findIndex(c => c.getAttribute('title') === 'Matches played');
                const idxW    = cells.findIndex(c => c.getAttribute('title') === 'win');
                const idxD    = cells.findIndex(c => c.getAttribute('title') === 'Draw');
                const idxL    = cells.findIndex(c => c.getAttribute('title') === 'loss');
                const idxDiff = cells.findIndex(c => c.getAttribute('title') === 'Goal difference');
                const idxPts  = cells.findIndex(c => c.getAttribute('title') === 'Points');
                // GF:GA is the cell right before DIFF ('28:22' as its own text)
                let gfGaText  = '';
                if (idxDiff > 0) gfGaText = txt(cells[idxDiff - 1]);
                let gf = null, ga = null;
                const gm = gfGaText.match(/(\d+)\s*:\s*(\d+)/);
                if (gm) { gf = parseInt(gm[1], 10); ga = parseInt(gm[2], 10); }
                // FORM: 5 badges with srt-win/srt-draw/srt-lose
                const formBadges = Array.from(tr.querySelectorAll('.sr-livetable__tableCellForm'));
                const form = formBadges.map(b => {
                    if (b.classList.contains('srt-win'))  return 'W';
                    if (b.classList.contains('srt-lose')) return 'L';
                    if (b.classList.contains('srt-draw')) return 'D';
                    return (b.textContent || '').trim().slice(0, 1);
                }).join('');
                out.push({
                    team_id:      tr.getAttribute('data-sr-team-id') || '',
                    unique_id:    tr.getAttribute('data-sr-unique-team-id') || '',
                    pos:          numOf(txt(posEl)),
                    team:         txt(nameEl),
                    team_abbr:    txt(abbrEl),
                    p:            idxP    >= 0 ? numOf(txt(cells[idxP]))    : null,
                    w:            idxW    >= 0 ? numOf(txt(cells[idxW]))    : null,
                    d:            idxD    >= 0 ? numOf(txt(cells[idxD]))    : null,
                    l:            idxL    >= 0 ? numOf(txt(cells[idxL]))    : null,
                    gf, ga,
                    diff:         idxDiff >= 0 ? numOf(txt(cells[idxDiff])) : null,
                    pts:          idxPts  >= 0 ? numOf(txt(cells[idxPts]))  : null,
                    form,
                });
            }
            return out;
        }
    """)


def _match_team_row(rows, team_name):
    """Find the standings row whose team name / abbr matches (case-insensitive fuzzy)."""
    if not team_name or not rows:
        return None
    tn = team_name.strip().lower()
    # exact match first
    for r in rows:
        if r.get("team", "").strip().lower() == tn:
            return r
    # then substring (handles "FK Suduva Marijampole" vs "Suduva Marijampole")
    for r in rows:
        rname = r.get("team", "").strip().lower()
        if rname and (rname in tn or tn in rname):
            return r
    # then abbreviation (e.g. "SUD")
    tn_abbr = "".join(w[0] for w in tn.split() if w)[:3].upper()
    for r in rows:
        if r.get("team_abbr", "").upper() == tn_abbr:
            return r
    return None


async def get_table_tab_data(page, home_team, away_team):
    """
    Extract the standings row for BOTH teams from the Table sub-tab, in all
    three modes (Overall / Home / Away).  Missing rows are OMITTED.

    Returns flat keys:
      home_table_{overall|home|away}_{pos,p,w,d,l,gf,ga,diff,pts,form}
      away_table_{overall|home|away}_{pos,p,w,d,l,gf,ga,diff,pts,form}
    """
    # Wait for the standings widget
    try:
        await page.waitForSelector('.sr-livetable__tableRow.srm-dataRow', {'timeout': 15000})
    except Exception:
        print("  [Table Tab] .sr-livetable did not mount — returning empty")
        return {}

    out = {}
    for label, mode in (("Overall", "overall"), ("Home", "home"), ("Away", "away")):
        clicked = await _click_livetable_menu(page, label)
        if not clicked:
            print(f"  [Table Tab] {label} toggle not found — skipping")
            continue
        # Let the table re-render
        await asyncio.sleep(1.2)
        rows = await _read_livetable_rows(page)
        if not rows:
            continue

        for tprefix, team_name in (("home", home_team), ("away", away_team)):
            row = _match_team_row(rows, team_name)
            if not row:
                continue
            for k in ("pos", "p", "w", "d", "l", "gf", "ga", "diff", "pts", "form"):
                v = row.get(k)
                if v is not None and v != "":
                    out[f"{tprefix}_table_{mode}_{k}"] = v
    return out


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
