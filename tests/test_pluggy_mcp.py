import asyncio
import csv
import os
import sys
import threading

import pytest
from fake_pluggy import BAD_ITEM, CARD, CHECK, ITEM, make_server

import pluggy_mcp


@pytest.fixture()
def api(monkeypatch):
    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("PLUGGY_CLIENT_ID", "cid")
    monkeypatch.setenv("PLUGGY_CLIENT_SECRET", "sec")
    monkeypatch.setenv("PLUGGY_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("PLUGGY_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("PLUGGY_ITEMS", f"bb={ITEM},xp={BAD_ITEM}")
    monkeypatch.setattr(pluggy_mcp, "_client", None)
    yield server
    server.shutdown()


def test_status_flags_login_error(api):
    out = pluggy_mcp.pluggy_status()["items"]
    assert out["bb"]["status"] == "UPDATED" and out["bb"]["consent_days_left"] > 30
    assert "reautorize" in out["xp"]["warnings"][0]
    assert "item_id" not in out["bb"] and ITEM not in str(out)


def test_accounts_mask_number_and_hide_tax_id(api):
    accounts = pluggy_mcp.pluggy_accounts(item="bb")["items"]["bb"]
    assert accounts[0]["number"] == "…67-8"
    assert "taxNumber" not in accounts[0]
    assert accounts[1]["credit"]["creditLimit"] == 20000
    assert accounts[0]["bank"] == {"overdraftContractedLimit": 500, "overdraftUsedLimit": 0,
                                   "automaticallyInvestedBalance": 100.0}


def test_accounts_type_filter_and_validation(api):
    cards = pluggy_mcp.pluggy_accounts(item="bb", type="credit")["items"]["bb"]
    assert [a["id"] for a in cards] == [CARD]
    assert "error" in pluggy_mcp.pluggy_accounts(type="X")


def test_transactions_follow_cursor(api):
    out = pluggy_mcp.pluggy_transactions(CARD, date_from="2026-11-01", limit=50)
    assert out["count"] == 4 and not out["truncated"]
    assert out["transactions"][-1]["card"]["totalInstallments"] == 6


def test_transactions_truncate(api):
    out = pluggy_mcp.pluggy_transactions(CHECK, limit=3)
    assert out["count"] == 3 and out["truncated"]


def test_transactions_reject_bad_input(api):
    assert "error" in pluggy_mcp.pluggy_transactions("not-a-uuid")
    assert "error" in pluggy_mcp.pluggy_transactions(CHECK, date_from="06/12/2026")


def test_bills_newest_first(api):
    bills = pluggy_mcp.pluggy_bills(item="bb")["items"]["bb"][0]["bills"]
    assert [b["id"] for b in bills] == ["b-dez", "b-nov"]
    assert bills[0]["paidAmount"] == 750.25 and "paidAmount" not in bills[1]


def test_slim_loan_and_investment_use_real_field_names():
    # formato do /loans e /investments reais, com valores fictícios
    loan = pluggy_mcp.slim_loan({
        "id": "l1", "productName": "Crédito Pessoal", "type": "CREDITO_PESSOAL_SEM_CONSIGNACAO",
        "contractNumber": "0001", "contractAmount": 1000, "date": "2026-01-01", "CET": 30.5,
        "nextInstallmentAmount": 120.5, "totalRemainingAmount": 900,
        "payments": {"contractOutstandingBalance": 880.0, "releases": []},
        "installments": {"totalNumberOfInstallments": 12, "paidInstallments": 2, "dueInstallments": 10,
                         "pastDueInstallments": 0, "contractRemainingNumber": None, "balloonPayments": None}})
    assert loan["installments"]["paidInstallments"] == 2 and "contractRemainingNumber" not in loan["installments"]
    assert loan["contractOutstandingBalance"] == 880.0 and loan["nextInstallmentAmount"] == 120.5
    inv = pluggy_mcp.slim_investment({
        "id": "i1", "name": "Ação Teste", "type": "EQUITY", "subtype": "STOCK", "balance": 100, "amount": 100,
        "quantity": 10, "value": 10.0, "amountOriginal": 90, "lastTwelveMonthsRate": 5.5,
        "annualRate": None, "owner": None})
    assert inv["quantity"] == 10 and inv["amountOriginal"] == 90 and "annualRate" not in inv


def test_one_failing_connection_does_not_hide_others(api):
    out = pluggy_mcp.pluggy_loans()
    assert out["items"] == {} and "403" in out["errors"]["bb"]


def test_bad_credentials_do_not_leak_secret(api, monkeypatch):
    monkeypatch.setenv("PLUGGY_CLIENT_SECRET", "wrong-secret")
    monkeypatch.setattr(pluggy_mcp, "_client", None)
    out = pluggy_mcp.pluggy_status()
    assert "wrong-secret" not in str(out) and out["errors"]


def test_base_url_is_restricted(monkeypatch):
    monkeypatch.setenv("PLUGGY_CLIENT_ID", "a")
    monkeypatch.setenv("PLUGGY_CLIENT_SECRET", "b")
    monkeypatch.setenv("PLUGGY_ITEMS", f"bb={ITEM}")
    monkeypatch.setenv("PLUGGY_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("PLUGGY_BASE_URL", "https://evil.example.com")
    with pytest.raises(pluggy_mcp.PluggyError):
        pluggy_mcp.Config()


def test_export_writes_csvs(api, tmp_path):
    pluggy_mcp.export(str(tmp_path), days=30)
    with open(tmp_path / "transactions.csv", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 8
    with open(tmp_path / "bills.csv", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2


def test_stdio_server_exposes_read_only_tools(api, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    errlog = open(tmp_path / "server.err", "w", encoding="utf-8")

    async def run():
        params = StdioServerParameters(command=sys.executable, args=[pluggy_mcp.__file__, "serve"],
                                       env=dict(os.environ))
        async with stdio_client(params, errlog=errlog) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                result = await session.call_tool("pluggy_status", {})
                return names, result.content[0].text

    names, text = asyncio.run(run())
    errlog.close()
    assert ITEM not in (tmp_path / "server.err").read_text(encoding="utf-8")  # logs não vazam ids
    assert "item_id" not in text
    assert names == {"pluggy_status", "pluggy_accounts", "pluggy_transactions",
                     "pluggy_bills", "pluggy_investments", "pluggy_loans"}
    assert "UPDATED" in text
