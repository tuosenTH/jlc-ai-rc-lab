"""Run the synthetic load-switch demo, compare presets and replay a temporary export."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright, expect
from check_static_coverage import local_server, download


def verify(page, base, tmp):
    errors, requests = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda r: requests.append(r.url))
    page.goto(base + '/board')
    summary = page.locator('#summary')
    expect(summary).to_contain_text('49.98 mA', timeout=15000)
    expect(page.locator('#extract')).to_be_hidden()
    for width in (320, 390, 820, 1440):
        page.set_viewport_size(dict(width=width, height=960))
        assert page.locator('body').evaluate('e=>e.scrollWidth<=innerWidth+1'), width
    page.locator('#batch').click()
    cases = page.locator('#matrix button')
    expect(cases).to_have_count(3, timeout=15000)
    cases.last.click()
    expect(summary).to_contain_text('149.68 mA')
    record = download(page, page.locator('#save'), tmp / 'saved.json')
    cases.first.click()
    expect(summary).to_contain_text('OUT0 V')
    page.locator('#record').set_input_files(str(record))
    expect(summary).to_contain_text('149.68 mA')
    again = download(page, page.locator('#save'), tmp / 'again.json')
    assert json.loads(record.read_text('utf8')) == json.loads(again.read_text('utf8'))
    assert all(url.startswith(base + '/') and not url.endswith('/study_list') for url in requests)
    assert not errors, errors
    print('PASS: offline demo, viewport, batch, export and replay')


if __name__ == '__main__':
    with local_server() as base, sync_playwright() as driver, TemporaryDirectory() as tmp:
        browser = driver.chromium.launch(headless=True)
        try:
            verify(browser.new_page(), base, Path(tmp))
        finally:
            browser.close()
