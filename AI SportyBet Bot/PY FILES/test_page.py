import asyncio
import os
import sys
sys.path.append(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
import stealth
from pyppeteer import launch
print("Imports OK")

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
    
    print("Launching browser...")
    browser = await launch(launch_args)
    p = await browser.newPage()
    await p.setUserAgent(stealth.random_ua())
    await stealth.apply_stealth(p)
    print("Browser launched")
    
    print("Navigating to sports page...")
    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0', timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(3)
    print(f"URL: {p.url}")
    
    from Login import Login_to
    print("Logging in...")
    await Login_to(p)
    print("Login done")
    
    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0', timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(3)
    print(f"Back at sports page: {p.url}")
    
    # Try getting match data
    match_count = await p.evaluate("document.querySelectorAll('[data-op=\"label-prematch\"]').length")
    print(f"Match count: {match_count}")
    
    await p.close()
    await browser.close()
    print("Done")

asyncio.run(main())
