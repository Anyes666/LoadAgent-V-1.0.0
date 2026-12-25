"""Check first launch, sample save and restore in an isolated, built workbench."""
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check_ui(browser, origin):
    page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda res: errors.append((res.status, res.url))
            if "/api/" in res.url and res.status >= 400 else None)
    page.goto(origin + "/", wait_until="networkidle")
    assert page.url == origin + "/#page-1", page.url
    expect(page.get_by_text("恢复数据集后开始回放")).to_have_count(0)
    assert not errors, errors
    print("PASS 空库进入仓储仿真，无失效数据集请求")

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    page.locator("summary", has_text="任务管理").click()
    button("新建任务").click()
    button("使用构造示例").click()
    button("开始配载").click()
    expect(button("保存到作业档案")).to_be_visible(timeout=100000)
    expect(page.locator(".competition-result")).to_contain_text("已发 30 票 · 待发 0 票")
    with page.expect_response(lambda res: res.url == origin + "/api/competition/save") as saved:
        button("保存到作业档案").click()
    assert saved.value.status == 201
    task = saved.value.json()
    page.wait_for_url(re.compile(r"#page-5\?.*key=" + re.escape(task["id"])))
    print("PASS 30 票配载与保存")
    with page.expect_response(lambda res: res.url == origin + "/api/datasets/" + task["dataset_id"]) as restored:
        page.reload(wait_until="networkidle")
    assert restored.value.status == 200
    assert task["id"] in page.url and task["dataset_id"] in page.url
    page.goto(page.url + "&section=run")
    page.reload(wait_until="networkidle")
    expect(page.locator(".archive-selection")).to_contain_text("已发运 30 / 计划 30 票", timeout=15000)
    assert not errors, errors
    print("PASS 显式档案链接刷新及 30 票详情")
    page.close()


def check_preset(browser, origin):
    # Mock only the startup catalogue. No business database is needed.
    dataset = "DS-0898e339edd5"
    run = "RUN-EXP-c92e8a6b00aa4b4ea3ea867d504da98c"
    for owner in (None, "DS-other", dataset):
        page = browser.new_page()
        runs = [{"id": run, "dataset_id": owner}] if owner else []
        page.route("**/api/datasets", lambda route: route.fulfill(
            json=[{"id": dataset, "filename": "模拟演示", "version": 1}]))
        page.route("**/api/runs", lambda route: route.fulfill(json=runs))
        page.route("**/api/datasets/" + dataset, lambda route: route.fulfill(
            json={"dataset_id": dataset, "cargo": [], "vehicles": [], "issues": [], "filename": "模拟演示"}))
        with page.expect_response(origin + "/api/runs"):
            page.goto(origin + "/", wait_until="networkidle")
        if owner == dataset:
            expect(page).to_have_url(origin + "/#page-1?dataset=" + dataset + "&key=" + run)
        else:
            expect(page).to_have_url(origin + "/#page-1")
        page.close()
    print("PASS 预设任务缺失、归属不符及匹配三种目录状态")


def main():
    if not (ROOT / "dist/index.html").exists():
        raise SystemExit("请先运行 npm run build")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    origin = "http://127.0.0.1:" + port
    with tempfile.TemporaryDirectory() as tmp:
        server = subprocess.Popen(
            [sys.executable, "-B", "backend.py", "--port", port, "--ui-port", port,
             "--with-ui", "--competition-only", "--db", str(Path(tmp) / "showcase.sqlite3")],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("隔离后端启动失败")
                try:
                    with urlopen(origin + "/", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.2)
            else:
                raise TimeoutError("后端启动超时")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="chrome", headless=True)
                try:
                    check_ui(browser, origin)
                    check_preset(browser, origin)
                finally:
                    browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
