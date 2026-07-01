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

    match_url = 'https://www.sportybet.com/ng/m/sport/football/International_Clubs/Club_Friendly_Games/Austria_Lustenau_vs_Young_Boys_Bern/sr:match:71954832'
    await p.goto(match_url, timeout=30000, waitUntil='domcontentloaded')
    await asyncio.sleep(6)

    # Click Stats
    await p.evaluate("""() => {
        const items = document.querySelectorAll('.m-nav-item');
        for (const el of items) { if (el.textContent.trim() === 'Stats') { el.click(); return; } }
    }""")
    await asyncio.sleep(3)

    # Click the first actual sub-tab to trigger content load
    await p.evaluate("""() => {
        const items = document.querySelectorAll('li.m-type-item.m-snap-nav-item');
        for (const el of items) {
            if (el.textContent.trim() === 'H2H') { el.click(); return; }
        }
    }""")
    await asyncio.sleep(3)

    # Take a broader look at the DOM around the stats area
    # Find all major content sections
    info = await p.evaluate("""() => {
        // The ul.m-snap-nav is somewhere - find its ancestry to understand the content container
        const ul = document.querySelector('ul.m-snap-nav');
        if (!ul) return 'no ul';
        
        // Go up to find the main stats container
        let parent = ul.parentElement;
        const path = [];
        while (parent && parent !== document.body) {
            path.push({
                tag: parent.tagName,
                cls: parent.className.substring(0, 80),
                childrenCount: parent.children.length,
                hasText: parent.textContent.trim().length > 0,
                child0tag: parent.children[0] ? parent.children[0].tagName : '-',
                child0cls: parent.children[0] ? parent.children[0].className.substring(0,60) : '-',
                child1tag: parent.children[1] ? parent.children[1].tagName : '-',
                child1cls: parent.children[1] ? parent.children[1].className.substring(0,60) : '-'
            });
            parent = parent.parentElement;
        }
        return path;
    }""")
    print(f"\n=== UL ancestry path ===")
    for i, p in enumerate(info):
        print(f"  level {i}: <{p['tag']} class='{p['cls']}' children={p['childrenCount']}>")
        print(f"    [0]: <{p['child0tag']} class='{p['child0cls']}>")
        print(f"    [1]: <{p['child1tag']} class='{p['child1cls']}>")

    await browser.close()

asyncio.run(main())
