"""API simulada da Pluggy, só para os testes (nenhuma chamada de rede real)."""
import json
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

KEY = "fake-key-123"
ITEM = "11111111-1111-4111-8111-111111111111"
CHECK = "22222222-2222-4222-8222-222222222222"
CARD = "33333333-3333-4333-8333-333333333333"
BAD_ITEM = "44444444-4444-4444-8444-444444444444"
ITEM2 = "55555555-5555-4555-8555-555555555555"  # dados antigos (50 h) e movimentos variados
BANK2 = "66666666-6666-4666-8666-666666666666"
CARD2 = "77777777-7777-4777-8777-777777777777"


def hours_ago(h):
    return (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(n):
    return (date.today() - timedelta(days=n)).isoformat() + "T00:00:00.000Z"


def mv(i, n, desc, amount, typ, cat, status="POSTED", meta=None):
    t = {"id": f"m{i}", "date": day(n), "description": desc, "amount": amount, "type": typ, "category": cat,
         "status": status, "currencyCode": "BRL"}
    if meta:
        t["creditCardMetadata"] = meta
    return t


def parcela(n, total, bought):
    return {"installmentNumber": n, "totalInstallments": total, "purchaseDate": day(bought)[:10]}


# conta: saída negativa; cartão: compra positiva, pagamento/estorno negativo
BANK2_TX = [
    mv(1, 3, "Mercado Teste", -200.0, "DEBIT", "Groceries"),
    mv(2, 5, "Salário Teste", 5000.0, "CREDIT", "Proprietary income"),
    mv(3, 4, "Pagamento de fatura", -1000.0, "DEBIT", "Credit card payment"),
    mv(4, 6, "Aplicação automática", -300.0, "DEBIT", "Automatic investment"),
    mv(5, 1, "Restaurante Teste", -80.0, "DEBIT", "Eating out", status="PENDING"),
]
CARD2_TX = [
    mv(6, 3, "Livraria Teste", 150.0, "DEBIT", "Bookstore"),
    mv(7, 4, "Pagamento recebido", -1000.0, "CREDIT", "Credit card payment"),
    mv(8, 2, "Estorno Livraria Teste", -50.0, "CREDIT", "Bookstore"),
    mv(9, 10, "Notebook Teste", 300.0, "DEBIT", "Electronics", meta=parcela(3, 10, 70)),
    mv(10, 40, "Notebook Teste", 300.0, "DEBIT", "Electronics", meta=parcela(2, 10, 70)),
    mv(11, 10, "Fone Teste", 100.0, "DEBIT", "Electronics", meta=parcela(10, 10, 300)),
    mv(12, 8, "TV Teste", 450.0, "DEBIT", "Houseware", meta=parcela(1, 3, 8)),
    mv(13, 45, "Sofá Teste", 200.0, "DEBIT", "Houseware", meta=parcela(4, 5, 200)),  # próxima já devia ter caído
    mv(14, 60, "Cadeira Teste", 80.0, "DEBIT", "Houseware", meta=parcela(2, 6, 70)),  # parada há 60 dias: terminou
]


def tx(n, day):
    return {"id": f"t{n}", "date": f"2026-12-{day:02d}T00:00:00.000Z", "description": f"Compra {n}",
            "amount": -10.0 * n, "type": "DEBIT", "category": "Shopping", "status": "POSTED", "currencyCode": "BRL"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(size) or b"{}")
        if self.path == "/auth":
            if body.get("clientId") == "cid" and body.get("clientSecret") == "sec":
                return self.send(200, {"apiKey": KEY})
            return self.send(401, {"code": 401, "message": "CLIENT_KEYS_UNAUTHORIZED"})
        self.send(404, {})

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if self.headers.get("X-API-KEY") != KEY:
            return self.send(401, {"message": "bad key"})
        p = url.path
        if p == f"/items/{ITEM}":
            return self.send(200, {"id": ITEM, "status": "UPDATED", "executionStatus": "SUCCESS",
                                   "lastUpdatedAt": hours_ago(1),
                                   "consentExpiresAt": (datetime.now(timezone.utc) + timedelta(days=364, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "connector": {"name": "MeuPluggy"}})
        if p == f"/items/{ITEM2}":
            return self.send(200, {"id": ITEM2, "status": "UPDATED", "executionStatus": "SUCCESS",
                                   "lastUpdatedAt": hours_ago(50), "connector": {"name": "MeuPluggy"}})
        if p == f"/items/{BAD_ITEM}":
            return self.send(200, {"id": BAD_ITEM, "status": "LOGIN_ERROR", "connector": {"name": "MeuPluggy"}})
        if p == "/accounts":
            rows = []
            if q.get("itemId") == ITEM:
                rows = [
                    {"id": CHECK, "type": "BANK", "subtype": "CHECKING_ACCOUNT", "name": "Conta Corrente",
                     "number": "1234567-8", "balance": 1500.5, "currencyCode": "BRL", "itemId": ITEM,
                     "taxNumber": "000.000.000-00",
                     "bankData": {"overdraftContractedLimit": 500, "overdraftUsedLimit": 0,
                                  "automaticallyInvestedBalance": 100.0, "transferNumber": "0001/1234567-8"}},
                    {"id": CARD, "type": "CREDIT", "subtype": "CREDIT_CARD", "name": "Visa Teste", "number": "4111",
                     "balance": 8898.6, "currencyCode": "BRL", "itemId": ITEM,
                     "creditData": {"brand": "VISA", "creditLimit": 20000, "availableCreditLimit": 11000,
                                    "balanceDueDate": "2026-12-10", "minimumPayment": 800}},
                ]
                if q.get("type"):
                    rows = [r for r in rows if r["type"] == q["type"]]
            if q.get("itemId") == ITEM2:
                rows = [{"id": BANK2, "type": "BANK", "subtype": "CHECKING_ACCOUNT", "name": "Conta Dois",
                         "number": "9999", "balance": 100.0, "currencyCode": "BRL", "itemId": ITEM2},
                        {"id": CARD2, "type": "CREDIT", "subtype": "CREDIT_CARD", "name": "Cartão Dois",
                         "number": "8888", "balance": 0.0, "currencyCode": "BRL", "itemId": ITEM2}]
                if q.get("type"):
                    rows = [r for r in rows if r["type"] == q["type"]]
            return self.send(200, {"page": 1, "total": len(rows), "totalPages": 1, "results": rows})
        if p == "/v2/transactions":
            if q.get("accountId") in (BANK2, CARD2):
                rows = BANK2_TX if q["accountId"] == BANK2 else CARD2_TX
                lo, hi = q.get("dateFrom", "0000-00-00"), q.get("dateTo", "9999-99-99")
                return self.send(200, {"results": [t for t in rows if lo <= t["date"][:10] <= hi], "next": None})
            if q.get("accountId") not in (CHECK, CARD):
                return self.send(404, {"message": "account not found"})
            if not q.get("after"):
                return self.send(200, {"results": [tx(1, 5), tx(2, 4)],
                                       "next": f"?accountId={q['accountId']}&dateFrom={q.get('dateFrom')}&after=CURSOR2"})
            last = {**tx(4, 2), "creditCardMetadata": {"installmentNumber": 2, "totalInstallments": 6, "billId": "b1"}}
            return self.send(200, {"results": [tx(3, 3), last], "next": None})
        if p == "/bills":
            if q.get("accountId") != CARD:
                return self.send(200, {"page": 1, "total": 0, "totalPages": 1, "results": []})
            page = int(q.get("page", 1))
            data = {1: [{"id": "b-nov", "dueDate": "2026-11-10T00:00:00Z", "totalAmount": 5533.91}],
                    2: [{"id": "b-dez", "dueDate": "2026-12-10T00:00:00Z", "billClosingDate": "2026-12-03",
                         "totalAmount": 8898.6, "minimumPaymentAmount": 800, "allowsInstallments": True,
                         "payments": [{"id": "p1", "amount": 500.0, "paymentDate": "2026-12-01"},
                                      {"id": "p2", "amount": 250.25, "paymentDate": "2026-12-02"}]}]}[page]
            return self.send(200, {"page": page, "total": 2, "totalPages": 2, "results": data})
        if p == "/investments":
            return self.send(200, {"page": 1, "total": 2, "totalPages": 1, "results": [
                {"id": "i1", "name": "Fundo Teste", "type": "MUTUAL_FUND", "balance": 1000.25, "currencyCode": "BRL"},
                {"id": "i2", "name": "CDB Teste", "type": "FIXED_INCOME", "balance": 2000.0, "currencyCode": "BRL",
                 "dueDate": "2028-01-01"}]})
        if p == "/loans":
            return self.send(403, {"message": "product not available"})
        self.send(404, {"message": "not found"})


def make_server():
    return HTTPServer(("127.0.0.1", 0), Handler)
