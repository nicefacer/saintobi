import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
try:
    import config
except ImportError:
    config = None

async def is_logged_in(page):
    """Check if already logged in on mobile site."""
    try:
        # Check for balance/user indicator on mobile
        bal = await page.querySelector('.m-header-right span[class*=\"balance\"]')
        if bal:
            txt = await page.evaluate('(el) => el.textContent', bal)
            if txt and 'NGN' in txt:
                print(f">>> ALREADY LOGGED IN! BALANCE: {txt.strip()} <<<")
                return True
        # Check for user icon (logged-in state on mobile)
        user = await page.querySelector('[class*=\"user\"][class*=\"logged\"]')
        if user:
            return True
        # Fallback: check for desktop j_balance
        jb = await page.waitForSelector('span[id="j_balance"]', timeout=3000)
        if jb:
            txt = await page.evaluate('(el) => el.textContent', jb)
            if txt and 'NGN' in txt:
                print(f">>> ALREADY LOGGED IN! BALANCE: {txt.strip()} <<<")
                return True
    except:
        pass
    return False

async def Login_to(page):
    if await is_logged_in(page):
        return True

    print("\n>>> NOT LOGGED IN! AUTO-LOGGING IN... <<<\n")

    conf_phone = getattr(config, 'SPORTYBET_PHONE', '') if config else ''
    conf_pass = getattr(config, 'SPORTYBET_PASSWORD', '') if config else ''

    # Fallback to hardcoded credentials if config not set
    if not conf_phone or conf_phone == 'YOUR_SPORTYBET_PHONE_HERE' or not conf_pass or conf_pass == 'YOUR_SPORTYBET_PASSWORD_HERE':
        conf_phone = '9021733682'
        conf_pass = 'Nobywe123'
        print("[Login] Using fallback credentials")

    if not conf_phone or not conf_pass:
        raise Exception("SportyBet credentials not configured")

    HOME_URL = "https://www.sportybet.com/ng/m/"

    for attempt in range(3):
        print(f"[Login] Attempt {attempt + 1}/3...")
        try:
            await asyncio.sleep(2)

            # Step 0: Navigate to homepage if login button not on current page
            login_btn = await page.querySelector('.m-btn-login')
            if not login_btn:
                login_btn = await page.querySelector('[data-op="nav-login"]')
            if not login_btn:
                print("  Login button not on this page, navigating to homepage...")
                try:
                    await page.goto(HOME_URL, timeout=45000, waitUntil='networkidle0')
                except:
                    print("  Homepage networkidle0 timed out, trying domcontentloaded...")
                    await page.goto(HOME_URL, timeout=30000, waitUntil='domcontentloaded')
                await asyncio.sleep(4)

            # Dismiss any Location Preference popup that may appear
            await page.evaluate("""
                () => {
                    const closeBtn = document.querySelector('[data-op="region-close"], .m-icon-close');
                    if (closeBtn) closeBtn.click();
                    const nigeria = document.querySelector('[data-op="region_country-item"].active');
                    if (nigeria) nigeria.click();
                }
            """)
            await asyncio.sleep(1)

            # Step 1: Click login trigger button
            login_btn = await page.querySelector('.m-btn-login')
            if not login_btn:
                login_btn = await page.querySelector('[data-op="nav-login"]')
            if login_btn:
                await login_btn.click()
                await asyncio.sleep(0.5)
                await login_btn.click()
            else:
                clicked = await page.evaluate("""
                    () => {
                        const el = document.querySelector('.m-btn-login') || document.querySelector('[data-op="nav-login"]');
                        if (el) { el.click(); return true; }
                        return false;
                    }
                """)
                if not clicked:
                    print("  Login trigger not found")
                    await asyncio.sleep(2)
                    continue

            print("  Clicked login trigger")

            # Step 2: Wait for login modal content to load (AJAX)
            await asyncio.sleep(2)
            try:
                await page.waitForSelector('#popupLogin', timeout=8000)
            except:
                pass

            # Step 3: Wait for phone input to appear (try multiple selectors)
            phone_input = None
            for _ in range(15):
                await asyncio.sleep(1)
                phone_input = await page.querySelector('input[type="tel"]')
                if not phone_input:
                    phone_input = await page.querySelector('[data-op="login-phone"] input')
                if not phone_input:
                    phone_input = await page.querySelector('input[placeholder*="Mobile"]')
                if not phone_input:
                    phone_input = await page.querySelector('input[placeholder*="Phone"]')
                if not phone_input:
                    phone_input = await page.querySelector('input[placeholder*="number"]')
                if phone_input:
                    break

            if not phone_input:
                print("  Phone field not found")
                await page.screenshot({'path': '/tmp/login_debug.png'})
                await asyncio.sleep(2)
                continue

            await phone_input.click()
            await asyncio.sleep(0.3)
            # Clear field
            await page.evaluate("(el) => { el.value = ''; }", phone_input)
            await asyncio.sleep(0.2)
            await phone_input.type(str(conf_phone), delay=50)
            print(f"  Phone entered ({str(conf_phone)[:5]}...)")
            await asyncio.sleep(0.5)

            # Step 4: Fill password
            pass_input = await page.querySelector('input[type="password"]')
            if not pass_input:
                pass_input = await page.querySelector('[data-op="login-pswd"] input')
            if not pass_input:
                pass_input = await page.querySelector('input[placeholder*="Password"]')
            if not pass_input:
                print("  Password field not found")
                await asyncio.sleep(2)
                continue

            await pass_input.click()
            await asyncio.sleep(0.3)
            await page.evaluate("(el) => { el.value = ''; }", pass_input)
            await asyncio.sleep(0.2)
            await pass_input.type(str(conf_pass), delay=50)
            print("  Password entered")
            await asyncio.sleep(0.5)

            # Step 5: Click submit — wait for button to be enabled
            await asyncio.sleep(1)
            submit_btn = await page.querySelector('[data-op="login-btn"]')
            if not submit_btn:
                submit_btn = await page.querySelector('button.login-btn')
            if not submit_btn:
                submit_btn = await page.querySelector('button:has-text("Login")')

            if submit_btn:
                # Check if disabled
                disabled = await page.evaluate("(el) => el.disabled || el.classList.contains('is-disabled')", submit_btn)
                if disabled:
                    print("  Login button disabled, waiting...")
                    await asyncio.sleep(2)
                await submit_btn.click()
                await asyncio.sleep(0.3)
                await submit_btn.click()
                print("  Submitted login")
            else:
                # JS fallback
                await page.evaluate("""
                    () => {
                        const btn = document.querySelector('[data-op="login-btn"]') || document.querySelector('button.login-btn');
                        if (btn) btn.click();
                    }
                """)
                print("  Submitted login (JS fallback)")

            # Step 6: Wait and verify
            await asyncio.sleep(6)

            if await is_logged_in(page):
                return True

            # Check if modal closed (login success indicator)
            modal = await page.querySelector('#popupLogin')
            if not modal:
                print("  Modal closed — login likely succeeded")
                await asyncio.sleep(2)
                if await is_logged_in(page):
                    return True
                # Check if we can navigate to sports
                return True

            print(f"[Login] Not confirmed on attempt {attempt + 1}")

        except Exception as e:
            print(f"[Login] Attempt {attempt + 1} error: {e}")

        await asyncio.sleep(3)

    raise Exception("Auto-login failed after 3 attempts")
