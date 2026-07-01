import asyncio, os, sys
sys.path.append(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
import stealth, history_scraper
from pyppeteer import launch
from bs4 import BeautifulSoup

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

    # Use the match that worked before
    match_url = 'https://www.sportybet.com/ng/m/sport/football/International_Clubs/Club_Friendly_Games/Austria_Lustenau_vs_Young_Boys_Bern/sr:match:71954832'
    await p.goto(match_url, timeout=30000, waitUntil='domcontentloaded')
    
    # Wait for content to load
    await asyncio.sleep(8)
    print(f"URL: {p.url}")
    
    # Check loading state
    state = await p.evaluate("""() => {
        const fail = document.querySelector('.loading-page-fail');
        const spin = document.querySelector('.m-page-loading-wrap');
        return {
            failDisplay: fail ? getComputedStyle(fail).display : 'no-element',
            spinnerDisplay: spin ? getComputedStyle(spin).display : 'no-element',
            bodyText: document.body.innerText.substring(0, 500)
        };
    }""")
    print(f"State: {state}")

    # Get all tabs
    tabs = await p.evaluate("""() => {
        const items = document.querySelectorAll('.m-nav-item');
        return Array.from(items).map(el => ({
            text: el.textContent.trim().substring(0, 60),
            html: el.innerHTML.substring(0, 200),
            visible: getComputedStyle(el).display !== 'none'
        }));
    }""")
    print(f"\n=== m-nav-item tabs: {len(tabs)} ===")
    for t in tabs:
        print(f"  text='{t['text']}' visible={t['visible']}")

    # Now try clicking Stats tab
    clicked = await p.evaluate("""() => {
        const items = document.querySelectorAll('.m-nav-item');
        for (const el of items) {
            if (el.textContent.trim().includes('Stats')) {
                el.click();
                return 'found via includes: ' + el.textContent.trim();
            }
        }
        // try case insensitive
        for (const el of items) {
            if (el.textContent.trim().toLowerCase().includes('stats')) {
                el.click();
                return 'found via tolower: ' + el.textContent.trim();
            }
        }
        // try containing element
        for (const el of items) {
            const spans = el.querySelectorAll('span');
            for (const sp of spans) {
                if (sp.textContent.trim() === 'Stats') {
                    sp.click();
                    return 'found via span: ' + el.textContent.trim();
                }
            }
        }
        return 'NOT FOUND';
    }""")
    print(f"\nStats click: {clicked}")
    await asyncio.sleep(3)

    # Get full page content after clicking Stats
    content = await p.content()
    soup = BeautifulSoup(content, 'html.parser')
    text = soup.get_text(separator=' ', strip=True)
    print(f"\n=== Full page text (Stats tab) ===")
    print(text[:2000])

    # Check for specific H2H patterns
    for line in text.split('\n'):
        low = line.lower().strip()
        if any(kw in low for kw in ['previous meetings', 'h2h', 'head to head', 'wins', 'draws', 'league position', 'form', 'average']):
            print(f"  FOUND: {line[:200]}")

    await browser.close()

asyncio.run(main())
