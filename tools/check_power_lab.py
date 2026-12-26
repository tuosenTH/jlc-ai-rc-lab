"""Offline browser acceptance. Starts a temporary loopback server and Edge profile."""

import argparse
import csv
import json
from check_static_coverage import (
    local_server,
    sync_playwright,
    expect,
    download,
    Path,
    ROOT,
)


def check(out):
    out.mkdir(exist_ok=True, parents=True)
    errors = []
    with local_server() as root, sync_playwright() as api:
        browser = api.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(
            viewport=dict(width=1440, height=940), accept_downloads=True
        )
        context.route(
            "**/*",
            lambda route: route.continue_()
            if route.request.url.startswith(root + "/")
            else route.abort(),
        )

        def start():
            p = context.new_page()
            p.set_default_timeout(25000)
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.goto(root + "/power")
            expect(p.locator("#badge")).to_have_text("通过")
            return p

        try:
            p = start()

            def save(name):
                p.screenshot(path=out / (name + ".png"), full_page=True)

            def recalc(status):
                p.click("#run")
                expect(p.locator("#save")).to_be_enabled()
                expect(p.locator("#badge")).to_contain_text(status)

            save("default")
            for view in ["start", "event", "all"]:
                p.click("[data-view=" + view + "]")
                p.locator("#graph").hover()
                expect(p.locator("#cursor")).to_contain_text("Tj1")
            p.select_option("#plot", "ip")
            expect(p.locator("#cursor")).to_contain_text("I1")
            p.select_option("#plot", "vt")
            p.click('[data-load="800"]')
            expect(p.locator("#save")).to_be_disabled()
            recalc("越界")
            expect(p.locator("#rails")).to_contain_text("限流")
            p.fill("#vin", "3.4")
            p.click('[data-load="440"]')
            recalc("越界")
            expect(p.locator("#rails")).to_contain_text("掉压")
            p.click("#thermal summary")
            p.fill("#capacity", "")
            recalc("仅稳态")
            expect(p.locator("#notice")).to_contain_text("热容")
            p.fill("#capacity", "0.2")
            p.fill("#theta", "")
            recalc("待核实")
            expect(p.locator("#notice")).to_contain_text("缺热阻")
            p.click("#thermal summary")
            p.click("#reset")
            expect(p.locator("#badge")).to_have_text("通过")
            p.click("#scan")
            expect(p.locator("#matrix tbody tr")).to_have_count(6, timeout=30000)
            expect(p.locator("#count")).to_contain_text("78 点")
            save("grid")
            grid = download(p, p.locator("#gridCSV"), out / "scan.csv")
            assert len(list(csv.reader(grid.read_text("utf-8-sig").splitlines()))) == 79
            for css, verdict in [("pass", "通过"), ("fail", "越界")]:
                with p.expect_response("**/power/run"):
                    p.locator("#matrix tbody tr").last.locator("." + css).click()
                expect(p.locator("#save")).to_be_enabled()
                expect(p.locator("#badge")).to_have_text(verdict)
                save(css)
            expect(p.locator("#notice")).to_contain_text("结温到限")
            expect(p.locator("#rails")).to_contain_text("100.04 °C")
            expect(p.locator("#notice")).to_contain_text("100.0393 °C")
            path = download(p, p.locator("#save"), out / "power.json")
            data = json.loads(path.read_text("utf8"))
            assert data["params"]["vin"] == 5 and data["params"]["ambient"] == 55
            assert abs(data["params"]["load"] - 0.48125) < 1e-10
            assert data["scan"]["unresolved"] == 0
            wave = download(p, p.locator("#csv"), out / "wave.csv")
            rows = list(csv.reader(wave.read_text("utf-8-sig").splitlines()))
            assert (
                rows[0] == data["result"]["columns"]
                and len(rows) == len(data["result"]["rows"]) + 1
            )
            assert float(rows[-1][7]) == data["result"]["rows"][-1][7]
            p.close()
            p = start()
            p.set_input_files("#file", path)
            expect(p.locator("#message")).to_contain_text("复算一致", timeout=30000)
            expect(p.locator("#badge")).to_have_text("越界")
            for width in [1366, 820, 390]:
                p.set_viewport_size(dict(width=width, height=860))
                assert p.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                    width
                )
                if width == 390:
                    save("phone")
            data["result"]["rows"][4][4] += 1
            p.set_input_files(
                "#file",
                dict(
                    name="changed.json",
                    mimeType="application/json",
                    buffer=json.dumps(data).encode(),
                ),
            )
            expect(p.locator("#message")).to_contain_text("未替换", timeout=30000)
            expect(p.locator("#badge")).to_have_text("越界")
            for endpoint in ("/u5", "/bench", "/design", "/studies"):
                assert 'href="/power"' in context.request.get(root + endpoint).text(), (
                    endpoint
                )
            assert not errors, errors
            print(
                "PASS: 6 groups, 78 samples, both sides, 3 windows, 2 plots, CSV, replay, tampering, 3 widths"
            )
        finally:
            if errors:
                print(errors)
            if not p.is_closed():
                print(p.locator("#message").inner_text())
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "work" / "power-acceptance")
    check(parser.parse_args().out.resolve())
