"""Draw every icon and bot picture from mark.svg: python brand/render.py (needs CHROMIUM_PATH or Playwright's browser)."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
WEB = HERE.parent / "web"
MARK = (HERE / "mark.svg").read_text()
LAPIS = "#1e2f73"
FONTS = "".join(f"@font-face{{font-family:{name};src:url({(WEB / 'fonts' / file).as_uri()})}}"
                for name, file in (("Lalezar", "lalezar.woff2"), ("Vazirmatn", "vazirmatn.woff2")))


def icon(size: int, scale: float, background: str = LAPIS, mark: str = MARK) -> tuple[int, int, str]:
    return size, size, (f"<body style='background:{background};display:grid;place-items:center;height:100vh'>"
                        f"<div style='width:{scale:.0%};aspect-ratio:1;display:grid'>{mark}</div>")


def poster(width: int, height: int, title: str, line: str) -> tuple[int, int, str]:
    # The rings are the sound of the bell, centred on the mark.
    rings = "".join(f"<circle cx='{width * .27}' cy='{height / 2}' r='{height * r}'/>" for r in (.42, .58, .76, .96, 1.18))
    return width, height, (
        f"<body dir=rtl style='background:{LAPIS};color:#fff;height:100vh;position:relative'>"
        f"<svg style='position:absolute;inset:0' width={width} height={height} fill=none stroke=#fff stroke-opacity=.1 "
        f"stroke-width={height / 180}>{rings}</svg>"
        f"<div style='position:absolute;left:{width * .27 - height * .28}px;top:{height * .22}px;width:{height * .56}px'>{MARK}</div>"
        f"<div style='position:absolute;right:{width * .08}px;width:{width * .42}px;top:50%;transform:translateY(-52%)'>"
        f"<div style='font:{height * .3}px/1.15 Lalezar'>{title}</div>"
        f"<div style='font:500 {height * .085}px/1.7 Vazirmatn;color:#dfe5fa'>{line}</div></div>")


PICTURES = {
    WEB / "icons/icon-192.png": icon(192, .74),
    WEB / "icons/icon-512.png": icon(512, .74),
    WEB / "icons/maskable-512.png": icon(512, .56),
    WEB / "icons/apple-touch-icon.png": icon(180, .72),
    # Android tints this one, so only its shape counts.
    WEB / "icons/badge.png": icon(96, 1, "transparent", MARK.replace("#f2b134", "#fff")),
    HERE / "bot-photo.jpg": icon(640, .6),
    HERE / "bot-welcome.jpg": poster(1280, 640, "میرزا", "LMS Auto Joiner<br>سر ساعت، سر کلاس."),
}

if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None)
        for path, (width, height, body) in PICTURES.items():
            page = browser.new_page(viewport={"width": width, "height": height})
            source = HERE / ".render.html"  # A real file, so the local fonts may load.
            source.write_text(f"<!doctype html><meta charset=utf-8><style>{FONTS}*{{margin:0;box-sizing:border-box}}"
                              f"svg{{display:block;width:100%}}</style>{body}")
            page.goto(source.as_uri())
            page.evaluate("document.fonts.ready")
            jpeg = path.suffix == ".jpg"
            page.screenshot(path=path, type="jpeg" if jpeg else "png", omit_background=not jpeg,
                            **({"quality": 92} if jpeg else {}))
            source.unlink()
            page.close()
        browser.close()
