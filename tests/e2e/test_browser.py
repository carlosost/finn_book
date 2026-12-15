"""Real Chromium against a real server, with every non-local request blocked and recorded.

Run with `make e2e`. Needs permission to bind localhost and start a browser.
"""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
pytestmark = pytest.mark.e2e

PAGES = ("/", "/lancamentos", "/categorias", "/investimentos", "/configuracoes")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="session")
def browser():
    with playwright.sync_playwright() as runner:
        chromium = runner.chromium.launch()
        yield chromium
        chromium.close()


@pytest.fixture
def start(tmp_path):
    running = []

    def launch(*, demo=False):
        data = tmp_path / "data"
        base = [sys.executable, "-m", "finn_book", "--data-dir", str(data)]
        env = {k: v for k, v in os.environ.items() if not k.startswith("FINN_")}
        if demo:
            subprocess.run([*base, "demo"], check=True, capture_output=True, env=env)
        port = free_port()
        log = (tmp_path / "server.log").open("w")
        process = subprocess.Popen([*base, "serve", "--port", str(port)], stdout=log, stderr=log, env=env)
        running.append((process, log))
        url = f"http://127.0.0.1:{port}"
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"{url}/healthz", timeout=1):  # noqa: S310
                    return url
            except OSError:
                time.sleep(0.1)
        raise AssertionError("server did not start")

    yield launch
    for process, log in running:
        process.terminate()
        process.wait(timeout=10)
        log.close()
    log_file = tmp_path / "server.log"
    if log_file.exists():
        text = log_file.read_text()
        assert "Traceback" not in text and "callback failed" not in text, text


@pytest.fixture
def context(browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True, locale="pt-BR")
    external, errors = [], []

    def guard(route):
        if route.request.url.startswith(("http://127.0.0.1:", "data:", "blob:")):
            return route.continue_()
        external.append(route.request.url)
        return route.abort()

    ctx.route("**/*", guard)
    ctx.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    ctx.on("weberror", lambda e: errors.append(str(e.error)))
    ctx.set_default_timeout(15_000)
    yield ctx
    ctx.close()
    assert external == [], "external requests"
    assert errors == [], "browser console errors"


def settle(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)


def visit(page, url, path="/"):
    if page.url != "about:blank":
        settle(page)  # leaving with a callback in flight is a console error in WebKit and Firefox
        page.wait_for_timeout(400)
    page.goto(url + path)
    expect(page.locator(".page-title")).to_be_visible()
    settle(page)


def row(page, grid, text):
    return page.locator(f"#{grid} .ag-center-cols-container .ag-row").filter(has_text=text)


def select_row(page, grid, text):
    found = row(page, grid, text).first
    found.locator(".ag-cell").nth(1).click()
    expect(found).to_have_class(re.compile("ag-row-selected"))


def open_entry(page, kind="expense"):
    page.locator(f"#new-{kind}").click()
    expect(page.locator("#entry-modal")).to_be_visible()
    expect(page.locator("#entry-date")).not_to_have_value("")


def add_entry(page, amount, description, kind="expense", day=None):
    open_entry(page, kind)
    page.locator("#entry-amount").fill(amount)
    page.locator("#entry-description").fill(description)
    if day:
        page.locator("#entry-date").fill(day)
    page.locator("#entry-save").click()
    expect(page.locator("#entry-modal")).to_have_count(0)


def confirm(page):
    expect(page.locator("#confirm-modal")).to_be_visible()
    page.locator("#confirm-ok").click()
    expect(page.locator("#confirm-modal")).to_have_count(0)


def test_empty_start_every_page_offline(start, context):
    url = start()
    page = context.new_page()
    for path in PAGES:
        visit(page, url, path)
    visit(page, url, "/")
    expect(page.locator("#dash-position")).to_contain_text("R$ 0,00")


def test_entry_crud_survives_reload(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/lancamentos")
    add_entry(page, "1.500,50", "salario", "income")
    add_entry(page, "200", "mercado")
    expect(row(page, "entries-grid", "salario")).to_contain_text("1.500,50")

    settle(page)
    page.wait_for_timeout(600)
    page.reload()
    settle(page)
    expect(row(page, "entries-grid", "salario")).to_have_count(1)
    add_entry(page, "30", "cafe")  # C3: save, reload, save
    settle(page)
    page.wait_for_timeout(600)
    page.reload()
    settle(page)
    for text in ("salario", "mercado", "cafe"):
        expect(row(page, "entries-grid", text)).to_have_count(1)

    select_row(page, "entries-grid", "mercado")
    page.locator("#entries-edit").click()
    expect(page.locator("#entry-amount")).to_have_value("200,00")
    page.locator("#entry-amount").fill("250")
    page.locator("#entry-save").click()
    expect(row(page, "entries-grid", "mercado")).to_contain_text("250,00")

    settle(page)
    select_row(page, "entries-grid", "mercado")
    page.locator("#entries-toggle").click()
    expect(row(page, "entries-grid", "mercado")).to_contain_text("Pendente")

    settle(page)
    select_row(page, "entries-grid", "cafe")
    page.locator("#entries-delete").click()
    confirm(page)
    expect(row(page, "entries-grid", "cafe")).to_have_count(0)

    visit(page, url, "/")
    expect(page.locator("#dash-position")).to_contain_text("1.500,50")
    expect(page.locator("#dash-position")).to_contain_text("1.250,50")


def test_h1_bad_amount_keeps_the_form_open(start, context):
    page = context.new_page()
    visit(page, start())
    open_entry(page)
    page.locator("#entry-amount").fill("1000.50")
    page.locator("#entry-save").click()
    expect(page.locator("#entry-error")).to_contain_text("vírgula")
    expect(page.locator("#entry-modal")).to_be_visible()
    expect(page.locator("#notices")).not_to_contain_text("salvo")


def test_double_click_saves_once(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/lancamentos")
    open_entry(page)
    page.locator("#entry-amount").fill("42")
    page.locator("#entry-description").fill("duplo")
    page.locator("#entry-save").dblclick()
    expect(page.locator("#entry-modal")).to_have_count(0)
    settle(page)
    page.wait_for_timeout(600)
    page.reload()
    settle(page)
    expect(row(page, "entries-grid", "duplo")).to_have_count(1)


def test_c4_two_tabs(start, context):
    url = start()
    first, second = context.new_page(), context.new_page()
    for page in (first, second):
        visit(page, url, "/lancamentos")
        open_entry(page)
    for page, text in ((first, "aba um"), (second, "aba dois")):
        page.bring_to_front()
        page.locator("#entry-amount").fill("10")
        page.locator("#entry-description").fill(text)
        page.locator("#entry-save").click()
        expect(page.locator("#entry-modal")).to_have_count(0)
    settle(first)
    first.wait_for_timeout(600)
    first.reload()
    settle(first)
    expect(row(first, "entries-grid", "aba um")).to_have_count(1)
    expect(row(first, "entries-grid", "aba dois")).to_have_count(1)

    settle(second)
    second.wait_for_timeout(600)
    second.reload()
    settle(second)
    for page in (first, second):
        page.bring_to_front()
        select_row(page, "entries-grid", "aba um")
        page.locator("#entries-edit").click()
        expect(page.locator("#entry-amount")).to_have_value("10,00")
    first.bring_to_front()
    first.locator("#entry-amount").fill("11")
    first.locator("#entry-save").click()
    expect(first.locator("#entry-modal")).to_have_count(0)
    second.bring_to_front()
    second.locator("#entry-amount").fill("99")
    second.locator("#entry-save").click()
    expect(second.locator("#entry-error")).to_contain_text("mudou em outra tela")


def test_categories(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/categorias")
    page.locator("#category-name").fill("Educação")
    page.locator("#category-add").click()
    expect(row(page, "category-grid", "Educação")).to_have_count(1)
    settle(page)
    page.wait_for_timeout(600)
    page.reload()
    settle(page)
    select_row(page, "category-grid", "Educação")
    page.locator("#category-rename").click()
    expect(page.locator("#category-rename-name")).to_have_value("Educação")
    page.locator("#category-rename-name").fill("Estudos")
    page.locator("#category-rename-save").click()
    expect(row(page, "category-grid", "Estudos")).to_have_count(1)
    settle(page)
    select_row(page, "category-grid", "Estudos")
    page.locator("#category-delete").click()
    confirm(page)
    expect(row(page, "category-grid", "Estudos")).to_have_count(0)


def test_new_category_inside_the_entry_form(start, context):
    page = context.new_page()
    visit(page, start(), "/lancamentos")
    open_entry(page)
    page.locator("#entry-new-category").fill("Viagem")
    page.locator("#entry-add-category").click()
    expect(page.locator("#entry-category option:checked")).to_have_text("Viagem")
    page.locator("#entry-amount").fill("75")
    page.locator("#entry-save").click()
    expect(row(page, "entries-grid", "Viagem")).to_have_count(1)


def test_h2_h9_filters_are_inclusive_and_survive_a_save(start, context):
    url = start(demo=True)
    page = context.new_page()
    visit(page, url, "/")
    page.locator("#dash-period").select_option("custom")
    page.locator("#dash-start").fill("2022-03-29")
    page.locator("#dash-end").fill("2022-03-31")
    expect(page.locator("#dash-selected")).to_contain_text("4.750,00")
    add_entry(page, "1", "depois")
    settle(page)
    expect(page.locator("#dash-period")).to_have_value("custom")
    expect(page.locator("#dash-selected")).to_contain_text("4.750,00")


def test_investments_crud(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/investimentos")
    page.get_by_role("tab", name="Operações").click()
    page.locator("#trade-new").click()
    expect(page.locator("#trade-date")).not_to_have_value("")
    for name, value in (("ticker", "petr4"), ("quantity", "100"), ("price", "30,50")):
        page.locator(f"#trade-{name}").fill(value)
    page.locator("#trade-date").fill("2026-03-02")
    page.locator("#trade-save").click()
    expect(row(page, "trade-grid", "PETR4")).to_contain_text("30,50")

    settle(page)
    select_row(page, "trade-grid", "PETR4")
    page.locator("#trade-edit").click()
    expect(page.locator("#trade-quantity")).to_have_value("100")
    page.locator("#trade-quantity").fill("200")
    page.locator("#trade-save").click()
    expect(row(page, "trade-grid", "PETR4")).to_contain_text("200")

    page.get_by_role("tab", name="Preços e eventos").click()
    expect(page.locator("#quotes-refresh")).to_be_disabled()
    page.locator("#price-asset").select_option(label="PETR4")
    page.locator("#price-date").fill("2026-03-05")
    page.locator("#price-value").fill("33")
    page.locator("#price-save").click()
    expect(row(page, "price-grid", "PETR4")).to_contain_text("33,00")

    page.locator("#split-asset").select_option(label="PETR4")
    page.locator("#split-date").fill("2026-03-09")
    page.locator("#split-old").fill("1")
    page.locator("#split-new").fill("2")
    page.locator("#split-save").click()
    expect(row(page, "split-grid", "PETR4")).to_have_count(1)

    page.get_by_role("tab", name="Visão geral").click()
    expect(page.locator("#portfolio-tiles")).to_contain_text("6.600,00")
    expect(page.locator("#portfolio-grid")).to_contain_text("400")

    for tab, grid in (("Preços e eventos", "split"), ("Preços e eventos", "price"), ("Operações", "trade")):
        page.get_by_role("tab", name=tab).click()
        settle(page)
        select_row(page, f"{grid}-grid", "PETR4")
        page.locator(f"#{grid}-delete").click()
        confirm(page)
        expect(row(page, f"{grid}-grid", "PETR4")).to_have_count(0)


def test_backup_then_restore(start, context, tmp_path):
    url = start()
    page = context.new_page()
    visit(page, url, "/lancamentos")
    add_entry(page, "10", "no backup")
    visit(page, url, "/configuracoes")
    with page.expect_download() as download:
        page.locator("#backup-download").click()
    saved = tmp_path / "backup.db"
    download.value.save_as(saved)

    visit(page, url, "/lancamentos")
    add_entry(page, "20", "depois do backup")
    visit(page, url, "/configuracoes")
    page.locator("#restore-upload input[type=file]").set_input_files(saved)
    page.locator("#restore-word").fill("RESTAURAR")
    expect(page.locator("#restore-run")).to_be_enabled()
    page.locator("#restore-run").click()
    expect(page.locator("#restore-result")).to_contain_text("Dados restaurados")

    visit(page, url, "/lancamentos")
    expect(row(page, "entries-grid", "no backup")).to_have_count(1)
    expect(row(page, "entries-grid", "depois do backup")).to_have_count(0)


def test_theme_persists(start, context):
    page = context.new_page()
    visit(page, start())
    page.locator("#dark").check()
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")
    settle(page)
    page.wait_for_timeout(1200)
    settle(page)
    page.wait_for_timeout(600)
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")


@pytest.mark.parametrize("width", [375, 1280])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_layout_and_screenshots(start, context, tmp_path, width, theme):
    url = start(demo=True)
    out = Path(os.environ.get("FINN_SHOTS") or tmp_path)
    out.mkdir(parents=True, exist_ok=True)
    page = context.new_page()
    page.set_viewport_size({"width": width, "height": 900})
    visit(page, url)
    if theme == "dark":
        page.locator("#dark").check()
    for select in ("period", "status", "fixed"):
        assert page.locator(f"#dash-{select} option:checked").inner_text().strip()
    overflowing = []
    for path in PAGES:
        visit(page, url, path)
        if path == "/":
            for amount in ("32.203,00", "10.203,00", "12.000,00", "44.203,00"):
                expect(page.locator("#dash-position")).to_contain_text(amount)
            expect(page.locator(".main-svg").first).to_be_visible()
        page.wait_for_timeout(700)
        page.screenshot(path=out / f"{path.strip('/') or 'painel'}-{width}-{theme}.png", full_page=True)
        if page.evaluate("document.documentElement.scrollWidth > window.innerWidth"):
            overflowing.append(path)
    assert overflowing == []


def test_r01_restore_in_another_tab_blocks_a_stale_form_even_after_the_poll(start, context, tmp_path):
    url = start()
    stale, other = context.new_page(), context.new_page()
    visit(other, url, "/configuracoes")
    with other.expect_download() as download:
        other.locator("#backup-download").click()
    saved = tmp_path / "backup.db"
    download.value.save_as(saved)

    stale.bring_to_front()
    visit(stale, url, "/categorias")
    stale.locator("#category-name").fill("Nao deve gravar")

    other.bring_to_front()
    other.locator("#restore-upload input[type=file]").set_input_files(saved)
    other.locator("#restore-word").fill("RESTAURAR")
    expect(other.locator("#restore-run")).to_be_enabled()
    other.locator("#restore-run").click()
    expect(other.locator("#restore-result")).to_contain_text("Dados restaurados")

    stale.bring_to_front()
    stale.wait_for_timeout(7000)  # longer than the poll
    stale.locator("#category-add").click()
    expect(stale.locator("#category-error")).to_contain_text("restaurados")
    expect(row(stale, "category-grid", "Nao deve gravar")).to_have_count(0)


def test_a1_a2_opening_balance_and_buying_keep_net_worth(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/configuracoes")
    page.locator("#opening-amount").fill("10.000")
    page.locator("#opening-date").fill("2026-03-01")
    page.locator("#opening-save").click()
    expect(page.locator("#notices")).to_contain_text("Saldo inicial salvo")
    expect(page.locator("#opening-clear")).to_be_enabled()

    visit(page, url, "/investimentos")
    page.get_by_role("tab", name="Operações").click()
    page.locator("#trade-new").click()
    expect(page.locator("#trade-date")).not_to_have_value("")
    expect(page.locator("#trade-cash")).to_be_checked()
    for name, value in (("ticker", "PETR4"), ("quantity", "1000"), ("price", "10")):
        page.locator(f"#trade-{name}").fill(value)
    page.locator("#trade-date").fill("2026-03-02")
    page.locator("#trade-save").click()
    expect(row(page, "trade-grid", "PETR4")).to_contain_text("Sim")

    visit(page, url, "/")
    tiles = page.locator("#dash-position .tile")
    expect(tiles.filter(has_text="Saldo em caixa")).to_contain_text("R$ 0,00")
    expect(tiles.filter(has_text="Caixa + carteira")).to_contain_text("R$ 10.000,00")
    expect(page.locator("#dash-selected")).not_to_contain_text("10.000")  # neither income nor expense


def test_a3_future_date_defaults_to_pending(start, context):
    page = context.new_page()
    visit(page, start(), "/lancamentos")
    open_entry(page)
    expect(page.locator("#entry-settled")).to_be_checked()
    today = page.locator("#entry-date").input_value()
    page.locator("#entry-date").fill(f"{int(today[:4]) + 1}-01-15")
    expect(page.locator("#entry-settled")).not_to_be_checked()
    page.locator("#entry-date").fill(today)
    expect(page.locator("#entry-settled")).to_be_checked()
    page.locator("#entry-date").fill(f"{int(today[:4]) + 1}-01-15")
    expect(page.locator("#entry-settled")).not_to_be_checked()
    settle(page)
    page.locator("#entry-amount").fill("200")
    page.locator("#entry-save").click()
    expect(row(page, "entries-grid", "200,00")).to_contain_text("Pendente")


def test_a5_event_cash_can_be_edited_after_selling(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/investimentos")

    def add_trade(side, quantity, day):
        page.get_by_role("tab", name="Operações").click()
        page.locator("#trade-new").click()
        expect(page.locator("#trade-date")).not_to_have_value("")
        page.get_by_label(side, exact=True).check()
        for name, value in (("ticker", "PETR4"), ("quantity", quantity), ("price", "10"), ("date", day)):
            page.locator(f"#trade-{name}").fill(value)
        page.locator("#trade-save").click()
        expect(page.locator("#trade-modal")).to_have_count(0)
        settle(page)

    add_trade("Compra", "105", "2026-03-02")
    page.get_by_role("tab", name="Preços e eventos").click()
    page.locator("#split-asset").select_option(label="PETR4")
    for name, value in (("date", "2026-03-05"), ("old", "20"), ("new", "21")):
        page.locator(f"#split-{name}").fill(value)
    page.locator("#split-save").click()
    expect(row(page, "split-grid", "PETR4")).to_have_count(1)
    add_trade("Venda", "110", "2026-03-06")

    page.get_by_role("tab", name="Preços e eventos").click()
    settle(page)
    select_row(page, "split-grid", "PETR4")
    page.locator("#split-edit").click()
    expect(page.locator("#split-old")).to_have_value("20")
    expect(page.locator("#split-save")).to_have_text("Salvar alterações")
    page.locator("#split-cash").fill("2,50")
    page.locator("#split-paid").fill("2026-03-09")
    page.locator("#split-save").click()
    expect(row(page, "split-grid", "PETR4")).to_contain_text("2,50")
    expect(page.locator("#split-save")).to_have_text("Salvar evento")


def test_m05_date_edits_never_flip_the_users_choice(start, context):
    page = context.new_page()
    visit(page, start(), "/lancamentos")
    open_entry(page)
    today = page.locator("#entry-date").input_value()
    future = f"{int(today[:4]) + 1}-01-15"

    page.locator("#entry-settled").uncheck()
    page.locator("#entry-date").fill(future)
    page.locator("#entry-date").fill(today)
    page.wait_for_timeout(500)
    expect(page.locator("#entry-settled")).not_to_be_checked()
    page.locator("#entry-cancel").click()
    expect(page.locator("#entry-modal")).to_have_count(0)

    add_entry(page, "5000", "paga")
    settle(page)
    select_row(page, "entries-grid", "paga")
    page.locator("#entries-edit").click()
    expect(page.locator("#entry-amount")).to_have_value("5000,00")
    page.locator("#entry-date").fill(future)
    expect(page.locator("#entry-settled")).not_to_be_checked()
    page.locator("#entry-date").fill(today)
    expect(page.locator("#entry-settled")).to_be_checked()


def test_n8_manual_choice_replaces_the_automatic_one(start, context):
    page = context.new_page()
    visit(page, start(), "/lancamentos")
    open_entry(page)
    today = page.locator("#entry-date").input_value()
    page.locator("#entry-date").fill(f"{int(today[:4]) + 1}-01-15")
    expect(page.locator("#entry-settled")).not_to_be_checked()
    page.locator("#entry-settled").check()
    page.wait_for_timeout(300)
    page.locator("#entry-settled").uncheck()
    page.wait_for_timeout(300)
    page.locator("#entry-date").fill(today)
    page.wait_for_timeout(300)
    expect(page.locator("#entry-settled")).not_to_be_checked()


def test_b10_enter_submits(start, context):
    url = start()
    page = context.new_page()
    visit(page, url, "/categorias")
    page.locator("#category-name").fill("Pelo Enter")
    page.locator("#category-name").press("Enter")
    expect(row(page, "category-grid", "Pelo Enter")).to_have_count(1)
    settle(page)
    select_row(page, "category-grid", "Pelo Enter")
    page.locator("#category-rename").click()
    expect(page.locator("#category-rename-name")).to_have_value("Pelo Enter")
    page.locator("#category-rename-name").fill("Renomeada")
    page.locator("#category-rename-name").press("Enter")
    expect(row(page, "category-grid", "Renomeada")).to_have_count(1)

    open_entry(page)
    page.locator("#entry-new-category").fill("Criada na hora")
    page.locator("#entry-new-category").press("Enter")
    expect(page.locator("#entry-category option:checked")).to_have_text("Criada na hora")
    expect(page.locator("#entry-modal")).to_be_visible()
    page.locator("#entry-amount").fill("12")
    page.locator("#entry-amount").press("Enter")
    expect(page.locator("#entry-modal")).to_have_count(0)

    visit(page, url, "/investimentos")
    page.get_by_role("tab", name="Operações").click()
    page.locator("#trade-new").click()
    expect(page.locator("#trade-date")).not_to_have_value("")
    for name, value in (("ticker", "PETR4F"), ("quantity", "7"), ("price", "30")):
        page.locator(f"#trade-{name}").fill(value)
    page.locator("#trade-price").press("Enter")
    expect(row(page, "trade-grid", "PETR4")).to_have_count(1)


def test_b9_keyboard_still_reaches_the_dropdown(start, context):
    page = context.new_page()
    visit(page, start())
    page.locator("#dash-fixed").focus()
    page.keyboard.press("Tab")
    expect(page.locator("#dash-categories")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#dash-categories")).to_have_attribute("aria-expanded", "true")


AXE = Path(__file__).resolve().parents[2] / ".cache" / "axe.min.js"
AXE_RUN = """async () => {
    const rules = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
    const found = await axe.run(document, { runOnly: rules });
    return found.violations.flatMap((v) => v.nodes.map((n) => v.id + ": " + n.html.slice(0, 160)));
}"""


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_b9_accessibility(start, context, theme):
    assert AXE.is_file(), "run make e2e-install"
    url = start(demo=True)
    page = context.new_page()
    visit(page, url)
    page.locator("#dark").set_checked(theme == "dark")
    problems = set()

    def scan(where):
        page.wait_for_timeout(900)  # colours are read after transitions end
        page.evaluate(AXE.read_text())
        problems.update(f"{where}: {problem}" for problem in page.evaluate(AXE_RUN))

    for path in PAGES:
        visit(page, url, path)
        scan(path)
    visit(page, url, "/lancamentos")
    select_row(page, "entries-grid", "Aluguel")
    scan("selected row")
    page.locator("#entries-delete").click()
    expect(page.locator("#confirm-modal")).to_be_visible()
    scan("confirm dialog")
    visit(page, url, "/investimentos")
    page.get_by_role("tab", name="Preços e eventos").click()
    scan("market tab")
    page.get_by_role("tab", name="Operações").click()
    scan("trades tab")
    page.locator("#trade-new").click()
    expect(page.locator("#trade-modal")).to_be_visible()
    scan("trade dialog")
    visit(page, url)
    open_entry(page)
    scan("entry dialog")
    assert sorted(problems) == []
