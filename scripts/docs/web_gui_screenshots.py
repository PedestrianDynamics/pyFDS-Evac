"""Retake the screenshots of docs/web-gui.md in headless Chromium.

Starts the GUI from this checkout with a temporary results folder, runs the
page's three examples (corridor, Haspel, blind spawn) and writes the seven
images to site/static/images/web-gui/. Needs the ``gui`` extra, Playwright's
Chromium (``uv run playwright install chromium``) and network access for the
GUI's fonts and Plotly. Takes about a minute::

    uv run --extra gui python scripts/docs/web_gui_screenshots.py [--out DIR]

The printed texts are the ones the page and its alt texts quote.
"""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "site" / "static" / "images" / "web-gui"
CORRIDOR_FDS = "assets/iso_table21_coupled/fds"
SERVER = (
    "import sys, uvicorn; sys.path.insert(0, '.');"
    "from pyfds_evac.webapp.app import app;"
    "uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[1]), log_level='warning')"
)
MARKER_JS = """([items]) => items.forEach(([n, sel, dx, dy]) => {
  const r = document.querySelector(sel).getBoundingClientRect();
  const d = document.createElement('div');
  d.className = 'shot-marker'; d.textContent = n;
  d.style.cssText = `position:absolute;z-index:9999;width:26px;height:26px;
    border-radius:50%;background:#14335c;color:#fff;font:600 14px/26px sans-serif;
    text-align:center;left:${r.left + scrollX + dx}px;
    top:${r.top + scrollY + dy}px`;
  document.body.appendChild(d);
})"""


END_TIME_JS = """() => {
  const m = document.getElementById('run-panel').innerText.match(/([\\d.]+) s\\b/);
  return m[1];
}"""
PATHS_TOP_JS = """() => {
  const walk = document.createTreeWalker(
    document.getElementById('pyexport'), NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const at = walk.currentNode.data.indexOf('# PATHS:');
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(walk.currentNode, at);
    range.setEnd(walk.currentNode, at + 1);
    return range.getBoundingClientRect().top;
  }
}"""
PROGRESS_JS = """() => {
  const m = document.getElementById('run-panel').innerText.match(/(\\d+)%/);
  return m && Number(m[1]) >= 25;
}"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(results):
    port = free_port()
    env = {**os.environ, "PYFDS_EVAC_RESULTS_DIR": results}
    log = Path(results) / "server.log"
    with log.open("w") as stream:
        server = subprocess.Popen(
            [sys.executable, "-c", SERVER, str(port)],
            cwd=ROOT,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    url = f"http://127.0.0.1:{port}/"
    for _ in range(60):
        if server.poll() is not None:
            break
        try:
            urllib.request.urlopen(url, timeout=2)
            return server, url
        except OSError:
            time.sleep(0.5)
    stop_server(server)
    raise SystemExit(f"the GUI did not start:\n{log.read_text()[-2000:]}")


def stop_server(server):
    server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def shoot(page, path, clip):
    page.screenshot(path=path, clip=clip, full_page=True)
    print("wrote", path)


def box(page, selector):
    return page.locator(selector).first.bounding_box()


def to_top(page):
    page.evaluate("scrollTo({top: 0, behavior: 'instant'})")
    page.wait_for_timeout(500)


def around(page, first, last, pad=12):
    """Clip from the top of `first` to the bottom of `last`."""
    to_top(page)
    a, b = box(page, first), box(page, last)
    return {
        "x": a["x"] - pad,
        "y": a["y"] - pad,
        "width": a["width"] + 2 * pad,
        "height": b["y"] + b["height"] - a["y"] + 2 * pad,
    }


def tag_block(page, text, name):
    """Tag the results block that holds the element reading `text`."""
    page.evaluate(
        """([text, name]) => {
          let e = [...document.querySelectorAll('#run-panel *')]
            .find(e => !e.children.length && e.textContent.trim() === text);
          while (!e.parentElement.classList.contains('space-y-6')) e = e.parentElement;
          e.dataset.shot = name;
        }""",
        [text, name],
    )
    return f"[data-shot='{name}']"


def run(page, scenario, fds_dir=""):
    page.select_option("#scenario", scenario)
    page.fill("#fds_dir", fds_dir)
    page.click("#run-btn")


def wait_for_results(page):
    page.wait_for_selector("#traj-canvas", state="visible", timeout=240_000)
    page.wait_for_timeout(3000)


def tag_sections(page):
    page.evaluate(
        """() => document.querySelectorAll('#run-form summary')
          .forEach((e, i) => { e.dataset.section = i + 1; })"""
    )


def take_overview(page, out):
    page.select_option("#scenario", "iso_table21_coupled")
    markers = [
        [1, "#scenario", -52, 8],
        [2, "[data-section='2']", -48, 6],
        [3, "#run-btn", -48, 9],
        [4, "#run-panel", 12, 12],
    ]
    page.evaluate(MARKER_JS, [markers])
    panel = box(page, ".sidebar-panel")
    clip = {"x": 0, "y": panel["y"] - 24, "width": 1000}
    shoot(page, out / "overview.png", {**clip, "height": panel["height"] + 48})
    page.evaluate("document.querySelectorAll('.shot-marker').forEach(e => e.remove())")


def take_configure(page, out):
    page.fill("#fds_dir", CORRIDOR_FDS)
    page.click("[data-section='1']")
    page.wait_for_timeout(800)
    panel = box(page, ".sidebar-panel")
    clip = {"x": panel["x"] - 12, "y": panel["y"] - 12, "width": panel["width"] + 24}
    shoot(page, out / "configure.png", {**clip, "height": 800})
    page.click("[data-section='1']")
    page.wait_for_timeout(800)


def take_results(page, out):
    warning = tag_block(page, "Warning", "warning")
    shoot(page, out / "results_header.png", around(page, "#run-panel", warning))
    smoke = tag_block(page, "Smoke", "smoke")
    shoot(page, out / "smoke_chart.png", around(page, smoke, smoke))
    replay = tag_block(page, "Trajectories", "replay")
    page.evaluate(
        """t => { const s = document.getElementById('traj-slider');
          s.value = t; s.dispatchEvent(new Event('input', {bubbles: true})); }""",
        slider_value(page, 41.0),
    )
    page.locator("#traj-canvas").scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    canvas = box(page, "#traj-canvas")
    page.mouse.move(
        canvas["x"] + 0.48 * canvas["width"], canvas["y"] + 0.5 * canvas["height"]
    )
    for _ in range(12):
        page.mouse.wheel(0, -120)
        page.wait_for_timeout(50)
    page.mouse.move(5, 5)
    shoot(page, out / "replay.png", around(page, replay, replay))
    print(page.inner_text("#run-panel"))


def slider_value(page, seconds):
    """Slider position whose time label reads `seconds`."""
    top = float(page.get_attribute("#traj-slider", "max"))
    end = float(page.evaluate(END_TIME_JS))
    return round(top * seconds / end)


def take_running(page, out):
    run(page, "Haspel")
    page.wait_for_function(PROGRESS_JS, timeout=300_000)
    shoot(page, out / "running.png", around(page, "#run-panel", "#run-panel"))
    print(page.inner_text("#run-panel"))


def take_dialog(page, out):
    run(page, "blind_spawn_discovery")
    wait_for_results(page)
    page.click("text=Show Python for this run")
    page.wait_for_timeout(1500)
    clip = box(page, "#pyexport")
    # Stop above the PATHS block, which shows this computer's folders.
    clip["height"] = page.evaluate(PATHS_TOP_JS) - clip["y"] - 6
    page.screenshot(path=out / "run_code_dialog.png", clip=clip)
    print("wrote", out / "run_code_dialog.png")
    print(page.inner_text("#pyexport").split("# PATHS:")[0])


def with_page(browser, take):
    """Run `take` on a page of its own server, so run numbers start at 1."""
    with tempfile.TemporaryDirectory() as results:
        server, url = start_server(results)
        try:
            page = browser.new_page(
                viewport={"width": 1440, "height": 1080}, device_scale_factor=2
            )
            page.goto(url)
            page.wait_for_timeout(2000)
            take(page)
            page.close()
        finally:
            stop_server(server)


def take_page(page, out):
    tag_sections(page)
    take_overview(page, out)
    take_configure(page, out)
    run(page, "iso_table21_coupled", CORRIDOR_FDS)
    wait_for_results(page)
    take_results(page, out)
    take_running(page, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=OUT)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        with_page(browser, lambda page: take_page(page, out))
        with_page(browser, lambda page: take_dialog(page, out))
        browser.close()


if __name__ == "__main__":
    main()
