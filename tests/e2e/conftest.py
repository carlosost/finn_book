import pytest


@pytest.fixture(scope="session")
def browser():
    """One browser for every e2e test.

    Session scope matters: it starts before the per-test HOME swap, so Playwright finds its browsers.
    """
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as runner:
        chromium = runner.chromium.launch()
        yield chromium
        chromium.close()
