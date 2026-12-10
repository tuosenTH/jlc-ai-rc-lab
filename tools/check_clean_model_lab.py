"""Exercise the modelling page in a public-only checkout with no local snapshots."""

import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("port", type=int)
args = parser.parse_args()
base = f"http://127.0.0.1:{args.port}"
assert not (ROOT / "datasheet_lab").exists(), "Run this check in a clean public clone."

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/model-lab")
    expect(page.locator("#q")).to_have_value("C7428000")
    assert page.locator("#sample option").count() == 2
    expect(page.locator("#resultsDownload")).to_be_hidden()
    report = page.request.get(base + "/model-lab/results.csv")
    assert report.status == 404 and report.json()["error"]

    with page.expect_response("**/model-lab/source") as source:
        page.locator("#findSource").click()
    assert source.value.json()["code"] == "C7428000"
    with page.expect_response("**/model-lab/build") as build:
        page.locator("#build").click()
    result = build.value.json()
    assert result["status"] == "model_ready" and result["check"]["passed"], result
    assert abs(result["check"]["actual"] - 0.385) < 0.001
    expect(page.locator("#save")).to_be_enabled()
    assert not errors, errors
    print(f"C7428000: {result['check']['actual']:.6f} V; missing report returned HTTP 404.")
    browser.close()
