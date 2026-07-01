import asyncio
import os
import sys
sys.path.append(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\PY FILES')
import stealth
from pyppeteer import launch

async def main():
    chrome_path = None
    for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe']:
        if os.path.exists(p):
            chrome_path = p
            break

    viewport = stealth.random_viewport()
    launch_args = {
        'headless': False,
        'args': stealth.stealth_args() + [f'--window-size={viewport["width"]},{viewport["height"]}'],
        'defaultViewport': viewport,
    }
    if chrome_path:
        launch_args['executablePath'] = chrome_path

    b = await launch(launch_args)
    p = await b.newPage()
    await p.setUserAgent(stealth.random_ua())
    await stealth.apply_stealth(p)

    await p.goto('https://www.sportybet.com/ng/m/sport/football?sort=0', timeout=60000, waitUntil='domcontentloaded')
    await asyncio.sleep(8)

    print(f"URL: {p.url}")
    print(f"Title: {await p.evaluate('document.title')}")

    # Use simple single-expression evaluate calls (avoids Pyppeteer multi-line bug)
    all_text = await p.evaluate('document.body.innerText')
    # Check key sections
    lines = [l.strip() for l in all_text.split('\n') if l.strip()]

    # Log key sections
    for kw in ['login', 'sign', 'account', 'profile', 'register', 'phone', 'password', 'input']:
        for i, l in enumerate(lines):
            if kw in l.lower():
                print(f"  [{kw}] Line {i}: {l[:100]}")

    # Get all links with login-related href
    login_links = await p.evaluate('Array.from(document.querySelectorAll("a")).filter(a => a.textContent.toLowerCase().includes("login")).map(a => ({text: a.textContent.trim().substring(0,30), href: (a.href || "").substring(0,100)}))')
    print(f"Login links: {login_links}")

    # Get all buttons with login-related text
    login_btns = await p.evaluate('Array.from(document.querySelectorAll("button")).filter(b => b.textContent.toLowerCase().includes("in") || b.textContent.toLowerCase().includes("account")).map(b => ({text: b.textContent.trim().substring(0,30)}))')
    print(f"Login buttons: {login_btns}")

    # Try clicking a link that says "Login" or has a user icon
    clicked = await p.evaluate('(() => { const a = Array.from(document.querySelectorAll("a")).find(x => x.textContent.toLowerCase().includes("login")); if(a) { a.click(); return true; } return false; })()')
    print(f"Clicked login link: {clicked}")
    await asyncio.sleep(4)

    # After clicking, check for inputs again
    inputs_count = await p.evaluate('document.querySelectorAll("input").length')
    print(f"Inputs after click: {inputs_count}")
    if inputs_count > 0:
        inputs_info = await p.evaluate('Array.from(document.querySelectorAll("input")).map(i => i.name || i.id || i.type).join(", ")')
        print(f"Input names: {inputs_info}")

    await b.close()

asyncio.run(main())
