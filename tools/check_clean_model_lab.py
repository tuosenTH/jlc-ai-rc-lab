"""Exercise the modelling page with the public library, or the minimal fallback."""

import argparse
import csv
import io
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("port", type=int)
args = parser.parse_args()
base = f"http://127.0.0.1:{args.port}"
has_library = (ROOT / "datasheet_lab" / "sources.json").is_file()

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + "/model-lab")
    expect(page.locator("#q")).to_have_value("C7428000")
    expect(page.locator("#sample option[value]:not([value=''])")).to_have_count(170 if has_library else 1)
    report = page.request.get(base + "/model-lab/results.csv")
    if has_library:
        expect(page.locator("#resultsDownload")).to_be_visible()
        assert report.ok and len(list(csv.DictReader(io.StringIO(
            report.body().decode("utf-8-sig"))))) == 170
    else:
        expect(page.locator("#resultsDownload")).to_be_hidden()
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
    if (ROOT / 'model-library/catalog-audit/status-9054.csv').is_file():
        page.locator('#q').fill('C844901')
        with page.expect_response('**/model-lab/build') as archived:
            page.locator('#build').click()
        model=archived.value.json()
        assert model['check']['points']==1 and model['spec']['archived'] and 'candidate' not in model
        expect(page.locator('#saveDeck')).to_be_enabled()
        expect(page.locator('#persist')).to_be_disabled()
        print('C844901: archived deck completed; download available.')
    assert not errors, errors
    print(f"C7428000: {result['check']['actual']:.6f} V; report HTTP {report.status}; full library: {has_library}.")
    browser.close()
