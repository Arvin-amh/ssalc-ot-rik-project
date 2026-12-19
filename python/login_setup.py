# login_setup.py
import asyncio
import os
import re
from pathlib import Path
from playwright.async_api import async_playwright
import dotenv

dotenv.load_dotenv()

STATE_PATH = Path("state.json")
LOGIN_URL  = "https://lmshome.aut.ac.ir/"
AFTER_URL = re.compile(r"^https://lmshome\.aut\.ac\.ir/panel/(home|dashboard)(?:[/?#]|$)")


def get_credentials():
    username = os.environ.get("LMS_USERNAME")
    password = os.environ.get("LMS_PASSWORD")
    if not username or not password:
        raise RuntimeError(
            "LMS_USERNAME and LMS_PASSWORD must be set in the .env file!"
        )
    return username, password


async def do_login_lms(headless: bool = False) -> None:
    """
    Performs a full CAS SSO login for the LMS (lmshome.aut.ac.ir) platform
    and saves the session to state.json.
    Can be called from other modules — not just from __main__.
    """
    username, password = get_credentials()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context()
        page    = await context.new_page()

        print("[LMS Login] Navigating to https://lmshome.aut.ac.ir/ ...")
        await page.goto(LOGIN_URL)

        login_link = page.get_by_role("link", name="ورود به سامانه", exact=True).filter(visible=True).first
        sso = page.get_by_text(
            re.compile(r"ورود با سامانه یکپارچه|ورود از طریق احراز هویت مرکزی")
        )
        await login_link.or_(sso).first.wait_for(timeout=20_000)
        if await login_link.is_visible():
            await login_link.click()
        print("[LMS Login] Clicking SSO button...")
        await sso.first.click()

        print("[LMS Login] Filling credentials...")
        await page.locator("#username").fill(username)
        await page.locator("#password").fill(password)
        await page.locator("#password").press("Enter")

        print("[LMS Login] Waiting for dashboard...")
        await page.wait_for_url(AFTER_URL, timeout=30_000)

        await context.storage_state(path=str(STATE_PATH))
        print(f"[LMS Login] ✅ Session saved to {STATE_PATH.resolve()}")

        await browser.close()


async def main():
    await do_login_lms(headless=False)


if __name__ == "__main__":
    asyncio.run(main())