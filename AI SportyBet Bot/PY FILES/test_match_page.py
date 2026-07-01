import asyncio, os, sys
sys.path.append(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
import stealth
from pyppeteer import launch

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

    from Login import Login_to
    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0', timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(2)
    await Login_to(p)
    print("Logged in")

    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0', timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(3)

    # Use the URL that _collect_matches would build
    match_url = 'https://www.sportybet.com/ng/m/sport/football/International_Clubs/Club_Friendly_Games/Austria_Lustenau_vs_Young_Boys_Bern/sr:match:71954832'
    print(f"Navigating to: {match_url}")
    await p.goto(match_url, timeout=30000, waitUntil='domcontentloaded')
    await asyncio.sleep(5)
    print(f"After nav URL: {p.url}")

    # Dump full page structure
    info = await p.evaluate("""() => {
        function getAllText(el, depth=0) {
            if (depth > 3) return '';
            let result = '';
            for (const child of el.children) {
                const tag = child.tagName.toLowerCase();
                if (['script','style','noscript'].includes(tag)) continue;
                const text = child.textContent.trim();
                if (text && child.children.length === 0) {
                    result += tag + ':' + text.substring(0, 60) + ' | ';
                } else {
                    result += getAllText(child, depth+1);
                }
            }
            return result;
        }
        
        // Check for error page
        const errorPage = document.querySelector('.error-page-container');
        if (errorPage) return {error: true, text: document.body.textContent.substring(0, 500)};
        
        // Find the odds market area
        const marketTabs = document.querySelectorAll('.m-nav-item, [class*="tab"], [class*="market"]');
        const groups = document.querySelectorAll('.m-sport-group, [class*="group"]');
        
        return {
            title: document.title || '',
            tabs: Array.from(marketTabs).slice(0,10).map(t => t.textContent.trim().substring(0,40)),
            bodyPreview: document.body.innerHTML.substring(0, 3000),
            allText: getAllText(document.body).substring(0, 1000)
        };
    }""")
    print(f"\n=== Page Info ===")
    for k, v in info.items():
        if isinstance(v, str) and len(v) > 200:
            print(f"  {k}: (truncated)")
            print(f"    {v[:200]}...")
        else:
            print(f"  {k}: {v}")

    # Check for odds elements specifically
    odds_check = await p.evaluate("""() => {
        const checks = [
            '[data-op="1x2-home"]',
            '[data-op="1x2-draw"]',
            '[data-op="1x2-away"]',
            '[data-op^="1x2"]',
            '[class*="1x2"]',
            '[class*="odds"]',
            '[class*="odd"]',
            '.m-sport-option',
            '.m-sport-group-item'
        ];
        const results = {};
        for (const sel of checks) {
            const els = document.querySelectorAll(sel);
            results[sel] = els.length;
            if (els.length > 0) {
                results[sel + '_text'] = Array.from(els).slice(0,5).map(e => e.textContent.trim());
            }
        }
        return results;
    }""")
    print(f"\n=== Odds Selector Check ===")
    for k, v in odds_check.items():
        print(f"  {k}: {v}")

    await p.screenshot({'path': 'match_page.png'})
    print("Screenshot saved")
    
    await browser.close()

asyncio.run(main())
