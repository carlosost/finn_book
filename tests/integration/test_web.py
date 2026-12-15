import re
import uuid
from dataclasses import replace
from datetime import date
from fractions import Fraction

import pytest
from webkit import HOST, ORIGIN, Client, walk

from finn_book.config import Settings
from finn_book.market.base import Quotes
from finn_book.services import backup, demo, entries, trades
from finn_book.services.categories import Kind, list_categories
from finn_book.web import charts
from finn_book.web.app import PAGES, create_app, render_page, shell
from finn_book.web.context import Context
from finn_book.web.pages.investments.overview import chart_series


@pytest.fixture
def settings(db):
    return Settings(data_dir=db.path.parent)


@pytest.fixture
def client(settings, db):
    return Client(create_app(settings, db))


def save_entry(client, db, amount="10,00", **over):
    first = list_categories(db, Kind.EXPENSE)[0]
    values = {
        "entry-save.n_clicks": 1,
        "entry-form.data": {"epoch": db.state().epoch, "request": str(uuid.uuid4())},
        "entry-amount.value": amount,
        "entry-date.value": "2026-03-10",
        "entry-category.value": str(first.id),
        "entry-description.value": "",
        "entry-settled.value": True,
        "entry-fixed.value": False,
    }
    return client.fire("entry-save.n_clicks", "entry-modal.is_open", values | over)


def test_save_round_trip(client, db):
    result = client.updates(save_entry(client, db, "1.500,50"))
    assert result["entry-modal.is_open"] is False
    assert [e.amount_cents for e in entries.list_entries(db)] == [150_050]


def test_c3_reload_shows_what_was_saved_not_boot_state(client, db):
    before = client.stores()["changed"]
    save_entry(client, db)
    assert client.stores()["changed"] != before
    values = {"changed.data": client.stores()["changed"], "entries-period.value": "all", "entries-kind.value": "all"}
    rows = client.updates(client.fire("changed.data", "entries-grid.rowData", values))["entries-grid.rowData"]
    assert len(rows) == 1


def test_c5_rendering_every_page_writes_nothing(client, db):
    before = db.state()
    for path in PAGES:
        assert client.updates(client.fire("url.pathname", "page.children", {"url.pathname": path}))
    client.get("/_dash-layout")
    assert db.state() == before


def test_c7_browser_never_holds_records(client, db):
    demo.load_demo(db)
    stores = client.stores()
    assert all(not isinstance(value, dict | list) for value in stores.values() if value is not None), stores
    for dep in client.deps:
        for state in dep["state"]:
            assert state["property"] not in ("rowData",), dep["output"]


BAD_HEADERS = {
    "no-origin": {"Host": HOST},
    "foreign-origin": {"Host": HOST, "Origin": "https://evil.example"},
    "other-local-port": {"Host": HOST, "Origin": "http://127.0.0.1:3000"},
    "https-origin": {"Host": HOST, "Origin": f"https://{HOST}"},
    "localhost-mismatch": {"Host": HOST, "Origin": "http://localhost:8050"},
    "null-origin": {"Host": HOST, "Origin": "null"},
    "rebinding": {"Host": "evil.example:8050", "Origin": "http://evil.example:8050"},
    "wrong-port": {"Host": "127.0.0.1:9999", "Origin": "http://127.0.0.1:9999"},
    "lan-address": {"Host": "192.168.0.10:8050", "Origin": "http://192.168.0.10:8050"},
}


@pytest.mark.parametrize("name", BAD_HEADERS)
def test_c7_forged_posts_are_refused(client, db, name):
    values = {
        "entry-save.n_clicks": 1,
        "entry-form.data": {"epoch": db.state().epoch, "request": str(uuid.uuid4())},
        "entry-amount.value": "999",
        "entry-date.value": "2026-01-01",
        "entry-category.value": "4",
    }
    response = client.fire("entry-save.n_clicks", "entry-modal.is_open", values, headers=BAD_HEADERS[name])
    assert response.status_code == 403
    assert entries.list_entries(db) == []


@pytest.mark.parametrize("kind", ["text/plain", "multipart/form-data", "application/x-www-form-urlencoded"])
def test_c7_non_json_posts_are_refused(client, kind):
    response = client.fire("url.pathname", "page.children", {}, content_type=kind)
    assert response.status_code == 415


def test_rebinding_cannot_read_either(client):
    for path in ("/", "/_dash-layout", "/_dash-dependencies", "/healthz"):
        assert client.get(path, host="evil.example").status_code == 403


def test_docker_port_mapping(settings, db):
    mapped = Client.__new__(Client)
    mapped.app = create_app(replace(settings, host="0.0.0.0", port=8050, public_port=18055), db)  # noqa: S104
    mapped.http = mapped.app.server.test_client()
    assert mapped.get("/healthz", host="127.0.0.1:18055").status_code == 200
    assert mapped.get("/healthz", host="localhost:18055").status_code == 200
    assert mapped.get("/healthz", host="127.0.0.1:8050").status_code == 403


def test_c9_loopback_and_no_debug(monkeypatch, client):
    monkeypatch.delenv("FINN_HOST", raising=False)
    assert Settings.from_env().host == "127.0.0.1"
    assert not client.app.server.debug
    assert not client.app._dev_tools.ui


def test_extra_dash_server_features_are_off(settings, db, monkeypatch):
    monkeypatch.setenv("DASH_MCP_ENABLED", "true")
    client = Client(create_app(settings, db))
    assert client.http.post("/_mcp", json={}, headers={"Host": HOST, "Origin": ORIGIN}).status_code in (404, 405)


def test_offline_page_has_no_external_references(client):
    response = client.get("/")
    html = response.get_data(as_text=True)
    assert not re.findall(r'(?:src|href)="(?:https?:)?//', html)
    assert 'lang="pt-BR"' in html
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in policy and "unsafe-eval" not in policy
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]


@pytest.mark.parametrize("amount", ["1000.50", "nan", "inf", "-500", "", "R$ x"])
def test_h1_invalid_amount_is_an_error_in_the_form(client, db, amount):
    result = client.updates(save_entry(client, db, amount))
    assert "entry-error.children" in result
    assert "notices.children" not in result  # H8: no "saved" on failure
    assert entries.list_entries(db) == []


def test_h8_form_defaults_a_category(client):
    data = {"kind": "expense", "row": None, "nonce": "x"}
    result = client.updates(client.fire("entry-open.data", "entry-title.children", {"entry-open.data": data}))
    assert result["entry-category.value"]
    assert result["entry-title.children"] == "Adicionar despesa"


def test_h9_refresh_changes_options_only(client):
    assert "value" not in client.callback("changed.data", "dash-categories.options")["output"]


def test_mounting_a_button_never_acts(client, db):
    demo.load_demo(db)
    before = db.state()
    for trigger, output in (
        ("confirm-ok.n_clicks", "confirm-modal.is_open"),
        ("entries-toggle.n_clicks", "changed.data"),
        ("quotes-refresh.n_clicks", "quotes-result.children"),
        ("restore-run.n_clicks", "restore-result.children"),
        ("entry-save.n_clicks", "entry-modal.is_open"),
    ):
        assert client.fire(trigger, output, {trigger: None}).status_code == 204, trigger
    assert db.state() == before


def test_confirmed_delete(client, db):
    save_entry(client, db)
    ref = entries.list_entries(db)[0].ref
    target = {"epoch": ref.epoch, "id": ref.id, "version": ref.version}
    values = {"confirm-ok.n_clicks": 1, "confirm-request.data": {"action": "entry", "text": "", "target": target}}
    assert client.updates(client.fire("confirm-ok.n_clicks", "confirm-modal.is_open", values))
    assert entries.list_entries(db) == []


def test_every_callback_id_exists_in_some_layout(client, settings, db):
    ctx = Context(settings, db)
    trees = [shell(ctx), *(render_page(ctx, path) for path in PAGES)]
    plain = [node.to_plotly_json() for node in trees]

    def expand(node):
        if hasattr(node, "to_plotly_json"):
            node = node.to_plotly_json()
        if isinstance(node, dict):
            return {k: expand(v) for k, v in node.items()}
        if isinstance(node, list | tuple):
            return [expand(v) for v in node]
        return node

    found = [n["props"]["id"] for n in walk(expand(plain)) if isinstance(n.get("props"), dict) and n["props"].get("id")]
    assert len(found) == len(set(found)), "duplicate component id"
    for dep in client.deps:
        out = client._split(dep["output"])
        wanted = [*(out if isinstance(out, list) else [out]), *dep["inputs"], *dep["state"]]
        for item in wanted:
            assert item["id"] in found, item


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("seed", [False, True], ids=["empty", "demo"])
def test_every_view_renders_empty_and_full(client, db, dark, seed):
    if seed:
        demo.load_demo(db)
    common = {"changed.data": db.state().token, "dark.value": dark}
    views = {
        "dash-position.children": {},
        "dash-flow.figure": {"dash-period.value": "all"},
        "entries-grid.rowData": {"entries-period.value": "all", "entries-kind.value": "all"},
        "category-grid.rowData": {},
        "trade-grid.rowData": {},
        "price-grid.rowData": {},
        "portfolio-chart.figure": {"portfolio-period.value": "1y", "portfolio-mode.value": "assets"},
    }
    for output, values in views.items():
        assert output in client.updates(client.fire("changed.data", output, common | values)), output


def test_bad_filter_is_reported(client):
    values = {"dash-period.value": "custom", "dash-start.value": "2026-02-02", "dash-end.value": "2026-01-01"}
    assert client.updates(client.fire("changed.data", "dash-flow.figure", values))["dash-error.children"]


def test_h18_all_positions_are_listed_and_palette_never_overflows(client, db, epoch):
    for number in range(12):
        data = trades.TradeInput(f"TST{chr(65 + number)}3", date(2026, 3, 2), trades.Side.BUY, 1, 10_000_000)
        trades.create_trade(db, epoch, str(uuid.uuid4()), data)
    values = {"portfolio-period.value": "all", "portfolio-mode.value": "assets"}
    result = client.updates(client.fire("changed.data", "portfolio-chart.figure", values))
    assert len(result["portfolio-grid.rowData"]) == 12
    points = [(date(2026, 3, 2), 1.0)]
    figure = charts.returns([(str(i), i, points) for i in range(20)], False)
    assert len(figure.data) == charts.MAX_SERIES


def test_colour_follows_the_asset():
    class Data:
        benchmark = []
        asset_returns = {name: [] for name in ("A", "B", "C")}

    everything = {name: slot for name, slot, _ in chart_series(Data, "assets", None)}
    only_c = {name: slot for name, slot, _ in chart_series(Data, "assets", ["C"])}
    assert only_c["C"] == everything["C"]
    assert len(set(everything.values())) == 4


def test_h18_invalid_trade_keeps_the_dialog_open(client, db):
    values = {
        "trade-save.n_clicks": 1,
        "trade-form.data": {"epoch": db.state().epoch, "request": str(uuid.uuid4())},
        "trade-side.value": "buy",
        "trade-ticker.value": "PETR",
        "trade-date.value": "2026-03-10",
        "trade-quantity.value": "10",
        "trade-price.value": "10",
    }
    result = client.updates(client.fire("trade-save.n_clicks", "trade-modal.is_open", values))
    assert result["trade-error.children"] and "trade-modal.is_open" not in result


def test_refresh_button(settings, db, epoch):
    class Provider:
        name = "fake"

        def fetch(self, ticker, *, is_index, start, end):
            return Quotes([(date(2026, 3, 2), Fraction(12))], [])

    data = trades.TradeInput("PETR4", date(2026, 3, 2), trades.Side.BUY, 1, 10_000_000)
    trades.create_trade(db, epoch, str(uuid.uuid4()), data)
    live = Client(create_app(settings, db, Provider()))
    result = live.updates(
        live.fire("quotes-refresh.n_clicks", "quotes-result.children", {"quotes-refresh.n_clicks": 1})
    )
    assert "preços gravados" in str(result)


def test_restore_through_the_ui(client, db):
    import base64

    content = backup.backup_bytes(db)
    save_entry(client, db)
    values = {
        "restore-run.n_clicks": 1,
        "restore-upload.contents": "data:application/octet-stream;base64," + base64.b64encode(content).decode(),
        "restore-word.value": "RESTAURAR",
        "settings-epoch.data": db.state().epoch,
    }
    assert client.updates(client.fire("restore-run.n_clicks", "restore-result.children", values))
    assert entries.list_entries(db) == []


def test_unknown_route(client):
    result = client.updates(client.fire("url.pathname", "page.children", {"url.pathname": "/nope"}))
    assert "Página não encontrada" in str(result)
