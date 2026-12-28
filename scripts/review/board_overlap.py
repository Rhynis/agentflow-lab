"""Count board boxes hidden by the toolbar or outside the stage after Fit (reviewer probe, PR #58 and #60).

For each viewport (1280x900, 600x800) it loads a running dashboard, picks the "all" window, presses
Fit and prints: boxes shown (cards), boxes above the toolbar bottom (under), boxes outside the stage
(off), the narrowest box in pixels (w) and the zoom label.

With --baseline (a second dashboard, e.g. one running main) it prints the same for both and whether
the box positions in the default 6 h window are identical. Prints numbers only, never message text.

Needs a running dashboard and `python -m playwright install chromium`.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Page

URL = "http://127.0.0.1:4317"
VIEWPORTS = ((1280, 900), (600, 800))
COUNT = """()=>{const bar=document.querySelector('.toolbar').getBoundingClientRect(), st=document.querySelector('#graph').getBoundingClientRect();
const d=[...document.querySelectorAll('#graph g.box')].filter(e=>e.getClientRects().length);
const r=d.map(e=>e.getBoundingClientRect());
return {cards:d.length, under:r.filter(b=>b.top<bar.bottom).length, off:r.filter(b=>b.right>st.right+1||b.bottom>st.bottom+1||b.left<st.left-1).length, w:Math.round(Math.min(...r.map(b=>b.width)))}}"""
POSITIONS = """()=>[...document.querySelectorAll('#graph g.box')].map(e=>e.getAttribute('transform')).join('|')"""


def measure(page: Page, url: str) -> tuple[str, dict[str, Any], str]:
    """Load the board; return its default layout, then the counts and zoom label after "all" and Fit."""
    page.goto(f"{url.rstrip('/')}/", wait_until="networkidle")
    page.wait_for_timeout(2500)
    positions = page.evaluate(POSITIONS)
    page.select_option("#window", "all")
    page.wait_for_timeout(3000)
    page.click("#fit")
    page.wait_for_timeout(600)
    return positions, page.evaluate(COUNT), page.inner_text("#zl")


def main(argv: list[str] | None = None) -> None:
    """Command-line entry point."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=URL, help=f"dashboard to measure (default: {URL})")
    ap.add_argument("--baseline", help="second dashboard to compare with")
    ap.add_argument("--shots", type=Path, help="save screenshots in this folder (they show session titles)")
    args = ap.parse_args(argv)
    from playwright.sync_api import sync_playwright

    targets = [("baseline", args.baseline), ("url", args.url)] if args.baseline else [("url", args.url)]
    layouts: dict[tuple[str, int], str] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, url in targets:
            for width, height in VIEWPORTS:
                page = browser.new_page(viewport={"width": width, "height": height})
                layouts[name, width], counts, zoom = measure(page, url)
                print(name, f"{width}x{height}", "all+fit", counts, zoom)
                if args.shots:
                    page.screenshot(path=args.shots / f"{name}-{width}.png")
                page.close()
        browser.close()
    if args.baseline:
        for width, _ in VIEWPORTS:
            same = layouts["baseline", width] == layouts["url", width]
            print("6h layout identical baseline vs url at", width, ":", same)


if __name__ == "__main__":
    main()
