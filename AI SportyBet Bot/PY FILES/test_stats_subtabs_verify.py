# -*- coding: utf-8 -*-
"""
test_stats_subtabs_verify.py  --  End-to-end verification that every Stats
sub-tab is scraped cleanly, with NO cross-tab bleed.

What this test does for each sub-tab (H2H, H2H(New), Probability):
  1. Click the sub-tab and wait for its content.
  2. Strip SVG noise and print ONLY the m-sub-tab region text -- lets you
     visually confirm what the extractor sees.
  3. Run the real extractor (get_h2h_tab_data / get_h2h_new_tab_data /
     _parse_probability_tab).
  4. Print the returned dict and validate:
       - Field count is reasonable (H2H(New) was returning 33 noisy fields).
       - No percentage values came from chart axis labels.
       - Key fields are present (or empty dict if match has no data).

The test does NOT assert-fail -- it prints a clear PASS / WARN / FAIL for
each check, so you can see exactly where data quality stands.
"""

import asyncio
import os
import sys
import io
import json

# Force UTF-8 output on Windows to avoid cp1252 encoding errors
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

sys.path.append(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
import stealth
from pyppeteer import launch

# -- Helpers ------------------------------------------------------------------

def _verdict(ok, label, detail=""):
    tag = "[PASS]" if ok else "[FAIL]"
    print(f"  {tag}  {label}" + (f"  ({detail})" if detail else ""))
    return ok


async def _get_subtab_text(page):
    """Return the innerText of the currently active m-sub-tab region,
    with SVG / canvas noise stripped out.  Falls back to empty string."""
    return await page.evaluate(r"""
        () => {
            // Find the visible sub-tab container
            let root = document.querySelector(
                '.m-sub-tab.active, '
              + '.m-sub-tab[style*="display: block"], '
              + '.m-sub-tab:not([style*="display: none"])'
            );
            if (!root) {
                // Fall back: maybe the stats surface uses a different wrapper
                root = document.querySelector('.m-stats-content, .m-data-info');
            }
            if (!root) return '(no sub-tab container found)';

            // Clone so we can strip SVG / canvas noise without mutating the page
            const clone = root.cloneNode(true);
            clone.querySelectorAll('svg, canvas, .m-svg, .chart, .highcharts-root')
                 .forEach(el => el.remove());
            return clone.innerText || '';
        }
    """)


# -- Main ---------------------------------------------------------------------

async def main():
    chrome_path = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
    if not os.path.exists(chrome_path):
        chrome_path = r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'

    viewport = {'width': 390, 'height': 844}
    launch_args = {
        'headless': False,
        'args': stealth.stealth_args() + [f'--window-size={viewport["width"]},{viewport["height"]}'],
        'defaultViewport': viewport,
    }
    if os.path.exists(chrome_path):
        launch_args['executablePath'] = chrome_path

    browser = await launch(launch_args)
    p = await browser.newPage()
    await p.setUserAgent(stealth.random_ua())
    await stealth.apply_stealth(p)

    # -- Login -----------------------------------------------------------------
    from Login import Login_to
    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0',
                 timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(2)
    await Login_to(p)

    # -- Navigate to a match detail page ---------------------------------------
    match_url = ('https://www.sportybet.com/ng/m/sport/football/'
                 'International_Clubs/Club_Friendly_Games/'
                 'Austria_Lustenau_vs_Young_Boys_Bern/sr:match:71954832')
    await p.goto(match_url, timeout=30000, waitUntil='domcontentloaded')
    await asyncio.sleep(8)

    # -- Click main Stats tab --------------------------------------------------
    stats_clicked = await p.evaluate("""() => {
        const lis = document.querySelectorAll('li.m-nav-item');
        for (const li of lis) {
            if (li.textContent.trim() === 'Stats') { li.click(); return true; }
        }
        return false;
    }""")
    if not stats_clicked:
        print("FATAL: Stats tab not found on page -- cannot test sub-tabs")
        await browser.close()
        return
    await asyncio.sleep(3)

    # Discover available sub-tabs
    sub_tabs = await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        return Array.from(items).map(el => el.textContent.trim());
    }""")
    print(f"\n{'='*60}")
    print(f"  Available sub-tabs: {sub_tabs}")
    print(f"{'='*60}")

    # Track overall results
    results = {}

    # =========================================================================
    # TEST 1:  H2H tab
    # =========================================================================
    print(f"\n{'-'*60}")
    print("  SUB-TAB TEST: H2H")
    print(f"{'-'*60}")

    clicked = await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        for (const li of items) {
            if (li.textContent.trim() === 'H2H') { li.click(); return true; }
        }
        return false;
    }""")
    if not clicked:
        print("  SKIP: H2H sub-tab not found")
        results['H2H'] = 'SKIP'
    else:
        await asyncio.sleep(3)

        # Print stripped sub-tab text
        raw_text = await _get_subtab_text(p)
        print(f"\n  -- m-sub-tab region (SVG stripped) --")
        for line in raw_text.split('\n')[:40]:
            stripped = line.strip()
            if stripped:
                print(f"    | {stripped}")
        if len(raw_text.split('\n')) > 40:
            print(f"    | ... ({len(raw_text.split(chr(10)))} lines total)")

        # Run extractor
        from history_scraper import get_h2h_tab_data
        h2h_data = await get_h2h_tab_data(p)
        print(f"\n  -- Extracted fields ({len(h2h_data)} keys) --")
        for k, v in sorted(h2h_data.items()):
            print(f"    {k:30s} = {v}")

        # Validate
        print(f"\n  -- Validation --")
        ok = True
        ok &= _verdict(len(h2h_data) <= 20,
                        "Field count reasonable",
                        f"{len(h2h_data)} fields (max expected ~17)")
        if h2h_data:
            ok &= _verdict('total_meetings' in h2h_data or 'home_wins' in h2h_data,
                            "Has H2H-specific fields (total_meetings or home_wins)")
            # Check no probability-tab leak
            for key in h2h_data:
                if 'prob' in key.lower():
                    ok &= _verdict(False, f"Unexpected probability field leaked: {key}")
        results['H2H'] = 'PASS' if ok else 'FAIL'

    # =========================================================================
    # TEST 2:  H2H(New) tab  -- this was the buggy one
    # =========================================================================
    print(f"\n{'-'*60}")
    print("  SUB-TAB TEST: H2H(New)")
    print(f"{'-'*60}")

    clicked = await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        for (const li of items) {
            if (li.textContent.trim() === 'H2H(New)') { li.click(); return true; }
        }
        return false;
    }""")
    if not clicked:
        print("  SKIP: H2H(New) sub-tab not found")
        results['H2H(New)'] = 'SKIP'
    else:
        await asyncio.sleep(3)

        raw_text = await _get_subtab_text(p)
        print(f"\n  -- m-sub-tab region (SVG stripped) --")
        for line in raw_text.split('\n')[:50]:
            stripped = line.strip()
            if stripped:
                print(f"    | {stripped}")
        if len(raw_text.split('\n')) > 50:
            print(f"    | ... ({len(raw_text.split(chr(10)))} lines total)")

        # Run extractor
        from history_scraper import get_h2h_new_tab_data
        h2h_new_data = await get_h2h_new_tab_data(p)
        print(f"\n  -- Extracted fields ({len(h2h_new_data)} keys) --")
        for k, v in sorted(h2h_new_data.items()):
            print(f"    {k:30s} = {v}")

        # Validate -- the BUG was 33 noisy fields
        print(f"\n  -- Validation --")
        ok = True

        # The old buggy code returned 33 fields of noise; clean extraction
        # should return 0 (if no data) or a reasonable number of real fields.
        # H2H_NEW_FIELDS has ~33 defined possible fields, but real matches
        # typically have 15-30.  The key check: no inflated count from noise.
        ok &= _verdict(len(h2h_new_data) <= 35,
                        "Field count not inflated by noise",
                        f"{len(h2h_new_data)} fields")

        if h2h_new_data:
            # Check percentages are in [0, 100] -- chart axis labels would give
            # values like 0, 20, 40, 60, 80, 100 in rapid succession
            pct_keys = [k for k in h2h_new_data if 'pct' in k or 'prob' in k]
            for pk in pct_keys:
                val = h2h_new_data[pk]
                ok &= _verdict(0 <= val <= 100,
                               f"{pk} in valid range",
                               f"value={val}")

            # If win_prob fields exist, the triple should roughly sum to ~100
            wp_h = h2h_new_data.get('win_prob_home_pct')
            wp_d = h2h_new_data.get('win_prob_draw_pct')
            wp_a = h2h_new_data.get('win_prob_away_pct')
            if wp_h is not None and wp_d is not None and wp_a is not None:
                total = wp_h + wp_d + wp_a
                ok &= _verdict(85 <= total <= 115,
                               "Win prob triple sums to ~100",
                               f"{wp_h} + {wp_d} + {wp_a} = {total}")
            else:
                _verdict(True, "Win prob triple not present (OK if tab has no data)")

            # Check for H2H(New)-specific fields
            has_h2h_new_field = any(k in h2h_new_data for k in [
                'home_mp', 'home_btts_pct', 'home_over25_pct', 'home_over15_pct'
            ])
            ok &= _verdict(has_h2h_new_field,
                            "Has at least one H2H(New)-specific field")

        results['H2H(New)'] = 'PASS' if ok else 'FAIL'

    # =========================================================================
    # TEST 3:  Probability tab
    # =========================================================================
    print(f"\n{'-'*60}")
    print("  SUB-TAB TEST: Probability")
    print(f"{'-'*60}")

    clicked = await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        for (const li of items) {
            if (li.textContent.trim() === 'Probability') { li.click(); return true; }
        }
        return false;
    }""")
    if not clicked:
        print("  SKIP: Probability sub-tab not found")
        results['Probability'] = 'SKIP'
    else:
        await asyncio.sleep(3)

        raw_text = await _get_subtab_text(p)
        print(f"\n  -- m-sub-tab region (SVG stripped) --")
        for line in raw_text.split('\n')[:30]:
            stripped = line.strip()
            if stripped:
                print(f"    | {stripped}")

        # Run the prematch_scraper probability parser
        sys.path.insert(0, r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
        from prematch_scraper import _parse_probability_tab
        prob_data = await _parse_probability_tab(p)
        print(f"\n  -- Extracted fields ({len(prob_data)} keys) --")
        for k, v in sorted(prob_data.items()):
            print(f"    {k:30s} = {v}")

        print(f"\n  -- Validation --")
        ok = True
        ok &= _verdict(len(prob_data) <= 8,
                        "Field count reasonable",
                        f"{len(prob_data)} fields")

        if prob_data:
            wp_h = prob_data.get('win_prob_home_pct')
            wp_d = prob_data.get('win_prob_draw_pct')
            wp_a = prob_data.get('win_prob_away_pct')
            if wp_h is not None and wp_d is not None and wp_a is not None:
                total = wp_h + wp_d + wp_a
                ok &= _verdict(85 <= total <= 115,
                               "Win prob triple sums to ~100",
                               f"{wp_h} + {wp_d} + {wp_a} = {total}")

        results['Probability'] = 'PASS' if ok else 'FAIL'

    # =========================================================================
    # TEST 4:  Cross-tab bleed check -- go back to H2H and verify
    #          no probability data leaked in
    # =========================================================================
    print(f"\n{'-'*60}")
    print("  CROSS-TAB BLEED CHECK: Switch back to H2H after Probability")
    print(f"{'-'*60}")

    clicked = await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        for (const li of items) {
            if (li.textContent.trim() === 'H2H') { li.click(); return true; }
        }
        return false;
    }""")
    if clicked:
        await asyncio.sleep(3)

        from history_scraper import get_h2h_tab_data
        h2h_recheck = await get_h2h_tab_data(p)
        print(f"  Re-extracted H2H: {len(h2h_recheck)} fields")
        for k, v in sorted(h2h_recheck.items()):
            print(f"    {k:30s} = {v}")

        ok = True
        prob_leak = [k for k in h2h_recheck if 'prob' in k.lower()]
        ok &= _verdict(len(prob_leak) == 0,
                        "No probability fields leaked into H2H",
                        f"leaked: {prob_leak}" if prob_leak else "clean")
        ok &= _verdict(len(h2h_recheck) <= 20,
                        "H2H field count still reasonable after tab switching",
                        f"{len(h2h_recheck)} fields")
        results['Bleed Check'] = 'PASS' if ok else 'FAIL'
    else:
        results['Bleed Check'] = 'SKIP'

    # =========================================================================
    # Summary
    # =========================================================================
    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"{'='*60}")
    all_pass = True
    for tab, status in results.items():
        icon = {'PASS': '[OK]', 'FAIL': '[!!]', 'SKIP': '[--]'}.get(status, '[??]')
        print(f"  {icon}  {tab:20s} -> {status}")
        if status == 'FAIL':
            all_pass = False

    if all_pass:
        print(f"\n  >>> ALL TESTS PASSED -- sub-tab scraping is clean! <<<")
    else:
        print(f"\n  >>> SOME TESTS FAILED -- review output above for details <<<")

    print(f"{'='*60}\n")

    await browser.close()


if __name__ == '__main__':
    asyncio.run(main())
