"""
stealth.py – Anti-detection measures for Pyppeteer.

Patches common browser fingerprinting vectors to avoid bot detection.
Port of puppeteer-extra-plugin-stealth evasion techniques.
"""
import random
import asyncio

USER_AGENTS = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.3 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.83 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; Samsung Galaxy S24 Ultra) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.83 Mobile Safari/537.36",
]

VIEWPORTS = [
    {"width": 375, "height": 812, "isMobile": True, "hasTouch": True},
    {"width": 390, "height": 844, "isMobile": True, "hasTouch": True},
    {"width": 414, "height": 896, "isMobile": True, "hasTouch": True},
    {"width": 360, "height": 780, "isMobile": True, "hasTouch": True},
]

def random_ua():
    return random.choice(USER_AGENTS)

def random_viewport():
    return random.choice(VIEWPORTS)

def stealth_args():
    """Return additional Chromium launch args for stealth."""
    return [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-blink-features=AutomationControlled',
        '--disable-infobars',
        '--disable-background-timer-throttling',
        '--disable-backgrounding-occluded-windows',
        '--disable-renderer-backgrounding',
        '--disable-dev-shm-usage',
        '--disable-web-security',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-features=IsolateOrigins,site-per-process',
        '--disable-site-isolation-trials',
        '--disable-sync',
        '--disable-extensions',
        '--disable-component-update',
        # DNS/VPN fixes
        '--disable-features=UseDnsHttpsSvcb',
        '--dns-prefetch-disable',
        '--disable-ipc-flooding-protection',
    ]

STEALTH_JS = """
() => {
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined, configurable: true });
    if (!window.chrome) { window.chrome = {}; }
    window.chrome.runtime = {
        id: 'aapnijgdinlhnhlmodcfapnahmbfndeb',
        lastError: undefined,
        connect: () => ({ onDisconnect: { addListener: () => {} } }),
        sendMessage: () => {},
        onMessage: { addListener: () => {} },
        onConnect: { addListener: () => {} },
        onInstalled: { addListener: () => {} },
        getManifest: () => ({ name: 'Stealth', version: '1.0' })
    };
    window.chrome.loadTimes = () => ({});
    window.chrome.csi = () => ({});
    window.chrome.app = { isInstalled: false };
    if (navigator.permissions && navigator.permissions.query) {
        const __origQuery = navigator.permissions.query.bind(navigator.permissions);
        navigator.permissions.query = (params) => {
            if (params.name === 'notifications' || params.name === 'clipboard-read' || params.name === 'clipboard-write') {
                return Promise.resolve({ state: 'denied', onchange: null });
            }
            return __origQuery(params);
        };
    }
    Object.defineProperty(navigator, 'plugins', {
        get: () => {
            const p = [
                { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
                { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
                { name: 'Native Client', filename: 'internal-nacl-plugin', description: '' },
            ];
            p.item = (i) => p[i];
            p.namedItem = (n) => p.find(x => x.name === n) || null;
            p.refresh = () => {};
            return p;
        },
        configurable: true
    });
    Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'], configurable: true });
    Object.defineProperty(navigator, 'platform', { get: () => 'Win32', configurable: true });
    Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8, configurable: true });
}
"""

async def apply_stealth(page):
    """Apply stealth patches to a Pyppeteer page."""
    try:
        await page.evaluate(STEALTH_JS)
    except Exception as e:
        print(f"[Stealth] Warning: some patches failed: {e}")

async def stealth_sleep(min_sec=1.0, max_sec=3.0):
    """Sleep for a random duration between min_sec and max_sec seconds."""
    duration = random.uniform(min_sec, max_sec)
    await asyncio.sleep(duration)

async def human_scroll(page, direction='down', steps=3):
    """Scroll the page in human-like increments."""
    for _ in range(steps):
        amount = random.randint(150, 400)
        if direction == 'down':
            await page.evaluate(f'window.scrollBy(0, {amount})')
        else:
            await page.evaluate(f'window.scrollBy(0, -{amount})')
        await stealth_sleep(0.3, 1.2)

async def human_click(page, element):
    """Click an element with human-like mouse movement simulation."""
    await page.evaluate('(el) => { el.scrollIntoView({ behavior: "smooth", block: "center" }); }', element)
    await stealth_sleep(0.5, 1.5)
    await element.click()
    await stealth_sleep(0.3, 0.8)
