import asyncio
import csv
import os
import sys
import threading

import pytest
from fake_pluggy import BAD_ITEM, CARD, CHECK, ITEM, ITEM2, make_server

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
    out = pluggy_mcp.caderneta_status()["items"]
    assert out["bb"]["status"] == "UPDATED" and out["bb"]["consent_days_left"] > 30
    assert "reautorize" in out["xp"]["warnings"][0]
    assert "item_id" not in out["bb"] and ITEM not in str(out)


def test_accounts_mask_number_and_hide_tax_id(api):
    accounts = pluggy_mcp.caderneta_accounts(item="bb")["items"]["bb"]
    assert accounts[0]["number"] == "…67-8"
    assert "taxNumber" not in accounts[0]
    assert accounts[1]["credit"]["creditLimit"] == 20000
    assert accounts[0]["bank"] == {"overdraftContractedLimit": 500, "overdraftUsedLimit": 0,
                                   "automaticallyInvestedBalance": 100.0}


def test_accounts_type_filter_and_validation(api):
    cards = pluggy_mcp.caderneta_accounts(item="bb", type="credit")["items"]["bb"]
    assert [a["id"] for a in cards] == [CARD]
    assert "error" in pluggy_mcp.caderneta_accounts(type="X")


def test_transactions_follow_cursor(api):
    out = pluggy_mcp.caderneta_transactions(CARD, date_from="2026-11-01", limit=50)
    assert out["count"] == 4 and not out["truncated"]
    assert out["transactions"][-1]["card"]["totalInstallments"] == 6


def test_transactions_truncate(api):
    out = pluggy_mcp.caderneta_transactions(CHECK, limit=3)
    assert out["count"] == 3 and out["truncated"]


def test_transactions_reject_bad_input(api):
    assert "error" in pluggy_mcp.caderneta_transactions("not-a-uuid")
    assert "error" in pluggy_mcp.caderneta_transactions(CHECK, date_from="06/12/2026")


def test_bills_newest_first(api):
    bills = pluggy_mcp.caderneta_bills(item="bb")["items"]["bb"][0]["bills"]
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
    out = pluggy_mcp.caderneta_loans()
    assert out["items"] == {} and "403" in out["errors"]["bb"]


def test_bad_credentials_do_not_leak_secret(api, monkeypatch):
    monkeypatch.setenv("PLUGGY_CLIENT_SECRET", "wrong-secret")
    monkeypatch.setattr(pluggy_mcp, "_client", None)
    out = pluggy_mcp.caderneta_status()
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
                result = await session.call_tool("caderneta_status", {})
                return names, result.content[0].text

    names, text = asyncio.run(run())
    errlog.close()
    assert ITEM not in (tmp_path / "server.err").read_text(encoding="utf-8")  # logs não vazam ids
    assert "item_id" not in text
    assert names == {"caderneta_status", "caderneta_accounts", "caderneta_transactions", "caderneta_bills",
                     "caderneta_investments", "caderneta_loans", "caderneta_spending", "caderneta_search",
                     "caderneta_installments"}
    assert "UPDATED" in text


@pytest.fixture()
def api2(api, monkeypatch):
    """Segunda conexão (dados de 50 h atrás) com conta e cartão de movimentos variados."""
    monkeypatch.setenv("PLUGGY_ITEMS", f"bb={ITEM},velho={ITEM2}")
    monkeypatch.setattr(pluggy_mcp, "_client", None)
    return api


def test_stale_data_is_flagged_and_fresh_is_not(api2):
    out = pluggy_mcp.caderneta_accounts()
    assert set(out["as_of"]) == {"bb", "velho"}
    assert len(out["warnings"]) == 1 and out["warnings"][0].startswith("velho: dados de 50 h")
    assert "warnings" not in pluggy_mcp.caderneta_accounts(item="bb")


def test_fields_trims_output(api):
    acc = pluggy_mcp.caderneta_accounts(item="bb", fields="name,balance")["items"]["bb"]
    assert acc[0] == {"name": "Conta Corrente", "balance": 1500.5}
    tx = pluggy_mcp.caderneta_transactions(CHECK, fields="date,amount")["transactions"]
    assert set(tx[0]) == {"date", "amount"}


def test_error_messages_do_not_carry_item_ids(api, monkeypatch):
    unknown = "99999999-9999-4999-8999-999999999999"
    monkeypatch.setenv("PLUGGY_ITEMS", f"x={unknown}")
    monkeypatch.setattr(pluggy_mcp, "_client", None)
    out = pluggy_mcp.caderneta_status()
    assert out["errors"]["x"] and unknown not in str(out)


def test_spending_fixes_signs_and_skips_internal_moves(api2):
    out = pluggy_mcp.caderneta_spending(item="velho", date_from="2020-01-01")
    groups = {g["key"]: g["total"] for g in out["groups"]}
    # conta: -200 e -80; cartão: +150 -50 (estorno) +700 (eletrônicos) +450+200+80 (casa)
    assert groups == {"Electronics": 700.0, "Houseware": 730.0, "Groceries": 200.0, "Bookstore": 100.0,
                      "Eating out": 80.0}
    assert out["spending_total"] == 1810.0 and out["income_total"] == 5000.0
    assert out["excluded_internal"]["Credit card payment"] == {"saiu": 1000.0, "entrou": 1000.0, "count": 2}
    assert out["excluded_internal"]["Automatic investment"]["saiu"] == 300.0
    assert out["pending_transactions"] == 1
    assert out["groups"][0]["key"] == "Houseware"  # maior gasto primeiro
    assert "Electronics" in str(out["groups"][1])


def test_spending_by_month_and_bad_group(api2):
    out = pluggy_mcp.caderneta_spending(item="velho", date_from="2020-01-01", group_by="month")
    assert [g["key"] for g in out["groups"]] == sorted(g["key"] for g in out["groups"])
    assert round(sum(g["total"] for g in out["groups"]), 2) == out["spending_total"]
    assert "error" in pluggy_mcp.caderneta_spending(group_by="year")


def test_search_filters_all_accounts_with_direction(api2):
    out = pluggy_mcp.caderneta_search(item="velho", text="notebook", date_from="2020-01-01")
    assert out["matches"] == 2 and out["total_out"] == 600.0 and out["total_in"] == 0.0
    assert {t["account"] for t in out["transactions"]} == {"Cartão Dois"}
    out = pluggy_mcp.caderneta_search(item="velho", category="bookstore", date_from="2020-01-01")
    assert (out["total_out"], out["total_in"]) == (150.0, 50.0)
    assert {t["direction"] for t in out["transactions"]} == {"out", "in"}
    small = pluggy_mcp.caderneta_search(item="velho", max_amount=100, date_from="2020-01-01", fields="description")
    assert small["matches"] == 4 and all(set(t) == {"description"} for t in small["transactions"])


def test_search_limit_truncates_but_totals_cover_all(api2):
    out = pluggy_mcp.caderneta_search(item="velho", date_from="2020-01-01", limit=2)
    assert len(out["transactions"]) == 2 and out["truncated"] and out["matches"] == 14


def test_installments_projects_remaining_from_latest_installment(api2):
    from datetime import date as d, timedelta
    out = pluggy_mcp.caderneta_installments(item="velho")
    assert out["purchases_count"] == 3  # 10/10 terminou; a "Cadeira" parou há 60 dias (fora da janela)
    assert out["total_remaining"] == 300 * 7 + 450 * 2 + 200
    notebook = next(p for p in out["purchases"] if p["description"] == "Notebook Teste")
    assert notebook["installment"] == "3/10" and notebook["remaining"] == 7  # pegou a 3/10, não a 2/10
    last = d.today() - timedelta(days=10)
    assert notebook["last_month"] == pluggy_mcp.add_months(last, 7)
    assert round(sum(m["total"] for m in out["by_month"]), 2) == out["total_remaining"]
    expected: dict = {}  # cada parcela futura cai de 1 a N meses depois da última lançada
    for k in range(1, 8):
        m = pluggy_mcp.add_months(last, k)
        expected[m] = expected.get(m, 0) + 300
    for k in range(1, 3):
        m = pluggy_mcp.add_months(d.today() - timedelta(days=8), k)
        expected[m] = expected.get(m, 0) + 450
    this_month = d.today().strftime("%Y-%m")  # a parcela do Sofá já devia ter caído: vai para o mês atual
    expected[this_month] = expected.get(this_month, 0) + 200
    assert {m["month"]: m["total"] for m in out["by_month"]} == expected
    assert all(p["description"] != "Cadeira Teste" for p in out["purchases"])
    short = pluggy_mcp.caderneta_installments(item="velho", months=1)
    assert round(sum(m["total"] for m in short["by_month"]), 2) == 300 + 450 + 200


def test_add_months_rolls_over_years_and_short_months():
    from datetime import date as d
    assert pluggy_mcp.add_months(d(2026, 12, 6), 1) == "2027-01"
    assert pluggy_mcp.add_months(d(2026, 11, 30), 3) == "2027-02"
    assert pluggy_mcp.add_months(d(2026, 1, 31), 12) == "2027-01"
